"""Explicit position shortcuts, advanced only by verified device responses."""
from collections import deque
import re

from ui.device_telemetry import axis_text, axis_value_text

# CGRIP은 F/W가 출력만 바꾸고 즉시 완료 처리하므로 공압이 움직일 시간을 PC가 기다린다.
CAPLR_DWELL_SECONDS = 1.5


class PositionActions:
    def __init__(self, session, report=lambda message: None):
        self.session, self.report = session, report
        self.phase = None
        self.moves = deque()
        self.label = ""
        self.read_index = None
        self.response_base = 0
        self.expected_operation = None
        self.grip_next = 1
        self.cycles = 0
        self.next_grip_at = 0
        self.dwell = CAPLR_DWELL_SECONDS
        self.deferred = None   # 자동 조회 응답을 기다리는 동안 누른 경우, 그 응답 직후 보낼 첫 명령

    @property
    def active(self):
        return self.phase is not None

    def ready(self):
        s = self.session
        # 자동 조회(GSTATE·GPOS 등) 응답 대기 중이어도 시작할 수 있다. 첫 명령은 그 응답 직후 보낸다.
        # GSTA 모드(2026-12-03)는 동작 번호가 없어 세션의 완료 판정(motion_result)으로 단계를 넘긴다.
        return (not self.active and s.can_move and s.extended and (s.state.has_operation or s.gsta_only)
                and not s.queue and not (s.pending and s.pending_user))

    def _request(self, command):
        s = self.session
        if s.pending and not s.pending_user and not s.queue:
            self.deferred = command
            return True
        return s.request(command)

    def flush(self):
        """보류한 첫 명령을 자동 조회 응답이 끝난 뒤 보낸다. 완료 판정 기준값은 보내는 순간 다시 잡는다."""
        s = self.session
        if self.deferred is None or not self.active or s.pending or s.queue:
            return
        command, self.deferred = self.deferred, None
        if not s.can_move:
            self.cancel(f"{command} 전송 전 장비 대기 상태를 확인하지 못했습니다.")
            return
        self.response_base = s.response_serial
        self.expected_operation = (s.state.operation + 1) & 0xFFFFFFFF
        if not s.request(command):
            self.cancel(f"{command} 명령을 전송하지 못했습니다.")

    def _begin(self, label):
        if not self.ready():
            self.report("좌표 이동은 확장 F/W의 최신 대기 상태와 완료 확인이 필요합니다.")
            return False
        self.label = label
        self.moves.clear()
        return True

    def origin(self):
        """원점 이동: 현재 좌표계에서 Z축만 0으로 보낸다(R·Y는 그대로, HOME 탐색 없음)."""
        if not self._begin("원점 이동"):
            return False
        issue = self.session.range_issue("Z", 0)
        if issue:
            self.report(f"{self.label} · 실행 안 함: {issue}")
            return False
        self.moves.append(("Z", 0))
        return self._next_move()

    def cap(self, offset):
        if offset not in {16, 17}:
            return False
        if not self._begin("CAP UP" if offset == 16 else "CAP SIDE"):
            return False
        self.phase = "read"
        self.read_index = self.session.parameter_base + offset
        self.response_base = self.session.response_serial
        self.session.operation_text = f"{self.label} · F/W 좌표 읽는 중"
        if not self._request(f"PGET {self.read_index}"):
            self.cancel("좌표 조회를 전송하지 못했습니다.")
            return False
        return True

    @property
    def cap_grip_running(self):
        return self.active and self.label == "CAPLR"

    def cap_grip_cycle(self, dwell=None):
        """캡 그리퍼를 CGRIP 1/0으로 번갈아 반복한다. 다음 명령은 앞 명령의 완료 확인 후 dwell초 뒤에 보낸다."""
        if not self._begin("CAPLR"):
            return False
        if dwell is not None:
            self.dwell = dwell
        self.grip_next = 1
        self.cycles = 0
        return self._send_grip()

    def stop_cycle(self):
        """사용자 중지: 더 이상 CGRIP을 보내지 않는다. 그리퍼는 마지막 명령 상태로 남는다."""
        if not self.cap_grip_running:
            return
        self.phase = None
        self.deferred = None
        message = f"CAPLR · 중지 · {self.cycles}회 완료 (그리퍼는 마지막 명령 상태 유지)"
        self.session.operation_text = message
        self.report(message)

    def _grip_text(self, state):
        return f"CAPLR · 캡 {'ON' if self.grip_next else 'OFF'} {state} · {self.cycles}회 완료"

    def _send_grip(self):
        s = self.session
        if not s.can_move:
            self.cancel("CGRIP 전송 전 장비 대기 상태를 확인하지 못했습니다.")
            return False
        self.phase = "grip"
        self.expected_operation = (s.state.operation + 1) & 0xFFFFFFFF
        if not self._request(f"CGRIP {self.grip_next}"):
            self.cancel("CGRIP 명령을 전송하지 못했습니다.")
            return False
        s.operation_text = self._grip_text("확인 중")
        return True

    def _next_move(self):
        if not self.moves:
            self.phase = None
            self.session.operation_text = f"{self.label} · 이동 완료"
            return True
        s = self.session
        axis, target = self.moves.popleft()
        if not s.can_move:
            self.cancel(f"{axis}={axis_value_text(axis, target)} 이동 전 장비 대기 상태를 확인하지 못했습니다.")
            return False
        issue = s.range_issue(axis, target)
        if issue:
            self.cancel(issue)
            return False
        self.phase = "move"
        self.expected_operation = (s.state.operation + 1) & 0xFFFFFFFF
        # Z mm / R 바퀴(F/W 2026-11-26), 지수 표기 없이 보낸다
        if not self._request(f"MOVE A {axis} {axis_text(axis, target)}"):
            self.cancel("이동 명령을 전송하지 못했습니다.")
            return False
        s.operation_text = f"{self.label} · {axis}={axis_value_text(axis, target)} 이동 확인 중"
        return True

    def cancel(self, reason):
        self.deferred = None
        if self.active:
            self.phase = None
            self.moves.clear()
            if self.label == "CAPLR":
                message = f"CAPLR · 반복 중단 · {self.cycles}회 완료: {reason}"
            else:
                message = f"{self.label} · 후속 이동 취소: {reason}"
            self.session.operation_text = message
            self.report(message)

    def tick(self):
        if not self.active:
            return
        s = self.session
        if (not s.connected or not s.fresh or s.uncertain or s.stop_wait
                or s.state.error or s.completion_unknown or s.disconnected_during_motion):
            self.cancel("연결·상태·이동 결과를 확인할 수 없습니다.")
            return
        if self.deferred is not None:
            self.flush()               # 첫 명령을 아직 보내지 못했다: 완료 판정은 보낸 뒤부터
            return
        if self.phase == "read":
            if s.response_serial == self.response_base:
                if not s.pending:
                    self.cancel("좌표 응답을 확인하지 못했습니다.")
                return
            # Z 캡 위/옆 좌표는 mm(소수 최대 3자리, F/W 2026-11-26)
            match = re.fullmatch(r"PGET\s+([0-9]+),([+-]?[0-9]+(?:\.[0-9]+)?)", s.last_response)
            if not match or int(match[1]) != self.read_index:
                self.cancel(f"유효한 좌표 응답이 아닙니다: {s.last_response or '응답 없음'}")
                return
            value = float(match[2])
            issue = s.range_issue("Z", value)
            if issue:
                self.cancel(f"F/W 설정 좌표 PL {self.read_index} = {axis_value_text('Z', value)} · {issue}")
                return
            self.moves.append(("Z", value))
            self._next_move()
        elif self.phase == "grip_wait":
            if s.clock() >= self.next_grip_at and not s.pending and not s.queue:
                self._send_grip()
        elif not s.pending and not s.queue:
            if s.motion_wait:
                return
            if s.gsta_only:
                done = s.state.idle and not s.state.busy and s.motion_result == "완료"
            else:
                done = (s.state.has_operation and s.state.operation == self.expected_operation
                        and s.state.idle and not s.state.busy and s.state.result == 2)
            if not done:
                self.cancel("동작의 정상 완료를 확인하지 못했습니다.")
                return
            if self.phase == "grip":
                if self.grip_next == 0:
                    self.cycles += 1
                self.grip_next ^= 1
                self.phase = "grip_wait"
                self.next_grip_at = s.clock() + self.dwell
                s.operation_text = self._grip_text("대기")
                return
            self._next_move()
