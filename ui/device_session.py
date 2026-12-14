"""Transport-independent device state and command response tracking."""
from collections import deque
from datetime import datetime
import math
import re
import time

from ui.command_wire import command_bytes
from ui.device_telemetry import (DeviceState, LongrunRecord, R_DECAP_STEP_PULSE, R_PULSE_PER_REV,
                                 TMC429_RANGE, Z_PULSE_PER_MM, axis_pulse, axis_text, axis_value_text,
                                 fields, longrun_fields, number_text, parameter_value, sensor_fields,
                                 snapshot, state_fields)

MOTIONS = {"HOME", "ORG", "MOVE", "READY", "DECAP", "CAP", "UDECAP", "UCAP",
           "LR", "CAPDECAPLR", "BGRIP", "CGRIP"}
QUERIES = {"VERSION", "VERS", "VER", "GSTA", "ST", "GSTATE", "GERR", "ERR",
           "GERD", "ERD", "GPOS", "RPOS", "PGET", "PCONFIG", "GSENSOR", "GLR",
           "SL", "CD", "DI", "RTC", "IP", "SYSTEM", "SYS", "PPARAM",
           "GDC", "CTIGN"}   # F/W 2026-12-07: CT 미감지 횟수, LR CT 무시 모드(동작 중에도 받는다)
EXTENDED = {"GPOS", "GSTATE", "GSENSOR", "GLR", "PGET", "TEACH"}
TEACH_OFFSETS = {16, 17, 18, 21}
CAPTURE_OFFSETS = {"Z": 16, "R": 21}
AUTOMATIC = {"CAP", "DECAP"}
PAUSABLE_PHASES = {3, 4, 16}
LONGRUN_COMMANDS = {"LR", "CAPDECAPLR"}
SETTINGS_RESET = {"LOAD", "FACT", "FACTORY"}
FAILURES = {"BUSY", "INVALID", "UNSUPPORTED", "RANGE", "FAIL", "NO_RPOS"}
MOTION_ACK = {"HOME": "HOME", "ORG": "ORIGIN", "DECAP": "DECAP", "CAP": "CAP",
              "UDECAP": "UDECAP", "UCAP": "UCAP", "LR": "LR", "CAPDECAPLR": "LR"}
PARAMETERS = (
    ("Z 전류", "A"), ("R 전류", "A"), ("Z 최대 전류 코드", "0/1"), ("R 최대 전류 코드", "0/1"),
    ("Z 정지 전류", "%"), ("R 정지 전류", "%"), ("분해능 코드", "0~8"),
    ("Z 기본 리미트", "mm"), ("R 기본 리미트", "바퀴"),
    ("Z 음의 리미트", "mm"), ("Z 양의 리미트", "mm"),
    ("R 음의 리미트", "바퀴"), ("R 양의 리미트", "바퀴"), ("소프트 리미트 사용", "0/1"),
    ("Z 가속도", "mm/s^2"), ("Z 속도", "mm/s"), ("Z 캡 위 위치", "mm"),
    ("Z 캡 옆 위치", "mm"), ("Z 원위치", "mm"), ("R 가속도", "바퀴/s^2"),
    ("R 속도", "바퀴/s"), ("R DECAP 설정값", "바퀴"),
    ("CAP R 전류 비율", "%"),
)
# F/W 2026-11-27: base+22(PL 58) = CAP R 회전 구간 전류(PL R 전류 대비 %, 정수 10~100, 기본 50).
# F/W가 PL 전체 조회 응답에는 넣지 않으므로 PL 조회 뒤 PGET으로 따로 읽고, 옛 F/W가 거절하면 미지원으로 둔다.
CAP_R_CURRENT_OFFSET = 22
CAP_R_CURRENT_RANGE = (10, 100)
PL_LIST_COUNT = 22   # PL 전체 조회 응답 항목 수(base+0 ~ base+21)
# F/W 2026-11-26 명령 단위: Z 항목은 mm(·mm/s·mm/s^2, 소수 허용), base+21은 0.1바퀴 단위 회전수,
# R 리미트·R 가속도/속도(base+8, 11, 12, 19, 20)는 바퀴(·바퀴/s·바퀴/s^2, 소수 6자리 응답, F/W 18:48 빌드부터),
# 나머지 코드값은 정수 그대로다. F/W가 ×230400 후 가장 가까운 pulse로 저장한다.
Z_MM_OFFSETS = {7, 9, 10, 14, 15, 16, 17, 18}
R_TURN_OFFSET = 21
R_TURN_WIRE_OFFSETS = {8, 11, 12, 19, 20}
R_TURN_WIRE_PLACES = 6   # 0.000001바퀴 = 0.23 pulse: 읽은 값을 그대로 다시 보내면 같은 pulse가 된다
INTEGER_OFFSETS = {2, 3, 4, 5, 6, 13, CAP_R_CURRENT_OFFSET}
# F/W 18:57 상한(반올림한 pulse 기준): 좌표·소프트 리미트·티칭 위치는 TMC429 ±8388607,
# 기본 리미트(7, 8)·속도·가속도(14, 15, 19, 20)는 32비트 ±2147483647(pulse 정수로 받던 때와 호환).
WIDE_RANGE = 2147483647
WIDE_OFFSETS = {7, 8, 14, 15, 19, 20}

# MOVE R·GPOS R 회전수 한계: TMC429 24비트 좌표(±8388607 pulse) ≈ ±36.4바퀴
R_POSITION_RANGE = TMC429_RANGE / R_PULSE_PER_REV
R_DECAP_MAX_TURNS = 35   # F/W CDecap.h RDECAP_MAX_TURNS(2026-11-26): PL/TEACH 57 한계, CAP은 이보다 1바퀴 더 돈다
Z_POSITION_RANGE = TMC429_RANGE / Z_PULSE_PER_MM   # ≈ ±10485.758 mm


def parameter_text(offset, value):
    """PL 값 표시: Z mm는 소수 3자리, R DECAP은 0.1바퀴, R 리미트·속도·가속도는 바퀴 6자리, 나머지는 지수 표기 없이."""
    places = (3 if offset in Z_MM_OFFSETS else 1 if offset == R_TURN_OFFSET
              else R_TURN_WIRE_PLACES if offset in R_TURN_WIRE_OFFSETS else 6)
    return number_text(value, places)


def same_setting(offset, number, requested):
    """장비가 저장하는 단위로 보면 두 설정값이 같은지(PGET 검증·PL ROAD 변경 판단 공용)."""
    if offset in Z_MM_OFFSETS:
        # Z mm는 F/W가 가장 가까운 pulse로 저장하고 mm 3자리로 응답한다: pulse로 비교
        return axis_pulse("Z", number) == axis_pulse("Z", requested)
    if offset == R_TURN_OFFSET:
        return round(number * 10) == round(requested * 10)   # 0.1바퀴 단위
    if offset in R_TURN_WIRE_OFFSETS:
        # F/W가 가장 가까운 pulse로 저장하고 바퀴 6자리로 응답한다: pulse로 비교
        return axis_pulse("R", number) == axis_pulse("R", requested)
    return math.isclose(number, requested, rel_tol=2e-7 if offset in {0, 1} else 0)


def lround_div(value, step):
    """F/W 정수 반올림 나눗셈((v ± step/2) / step, 0 쪽 절삭)과 같은 결과."""
    quotient = (abs(value) + step // 2) // step
    return quotient if value >= 0 else -quotient


def wire_value_issue(axis, value):
    """MOVE 값 자체가 F/W 변환 범위(±8388607 pulse)를 넘으면 사유를 돌려준다."""
    if abs(axis_pulse(axis, value)) > TMC429_RANGE:   # F/W처럼 반올림한 뒤 판정
        limit = Z_POSITION_RANGE if axis == "Z" else R_POSITION_RANGE
        return f"{axis} 값은 ±{axis_value_text(axis, math.trunc(limit * 1000) / 1000)} 이내로 입력하세요."
    return ""


def r_decap_issue(value):
    """base+21(R DECAP 회전수): 0.1바퀴 단위, ±35바퀴 이내만 F/W가 받는다(F/W RDECAP_MAX_TURNS, CAP은 +1바퀴)."""
    tenths = round(value * 10)
    if abs(value * 10 - tenths) > 1e-6:
        return f"R DECAP 목표는 0.1바퀴 단위로 입력하세요(가장 가까운 값 {number_text(tenths / 10, 1)}바퀴)."
    if abs(tenths) > R_DECAP_MAX_TURNS * 10:
        return f"R DECAP 회전수는 -{R_DECAP_MAX_TURNS}~{R_DECAP_MAX_TURNS}바퀴입니다."
    return ""


# 2026-12-03 사용자 요청: 앱의 자동 상태 조회는 GSTA만 쓴다(GSTATE는 사용자가 직접 입력해 확인).
# F/W 2026-12-03부터 동작 접수 즉시 busy=1이므로, 접수 응답 뒤 GSTA busy=0이면 완료·정지·오류로 끝난 것이다.
# GSTATE 기반 판정으로 되돌리려면 이 값을 "GSTATE"로 바꾼다.
AUTO_STATUS_POLL = "GSTA"


class DeviceSession:
    def __init__(self, send, clock=time.monotonic, report=lambda message: None, status_poll="GSTATE"):
        """status_poll: 확장 F/W에서 자동으로 보내는 상태 조회("GSTATE" 또는 "GSTA")."""
        self.send, self.clock, self.report = send, clock, report
        self.status_poll = status_poll
        self.longrun_history = deque(maxlen=100)
        self.lr_started = None
        self.disconnected_during_motion = False
        # Longrun 탭 모듈만 켠다: GDC(CT 미감지 횟수)를 읽고, 장비의 LR CT 무시 모드를
        # ct_ignore_target(체크박스)에 맞춰 CTIGN을 보낸다(F/W 2026-12-07). 연결이 끊겨도 유지한다.
        self.ct_monitor = False
        self.ct_ignore_target = None
        self.stop()

    def stop(self):
        if getattr(self, "connected", False):
            self.disconnected_during_motion |= bool(
                self.stop_wait or self.motion_wait or self.track_longrun
                or (self.state and (self.state.busy or not self.state.idle)))
            if self.lr_started is not None:
                self._finish_longrun("연결 끊김 · 결과 미확인")
        self.connected = False
        self.version = ""
        self.state = None
        self.state_at = None
        self.schema = None
        self.retry_schema_at = None
        self.parameter_base = None
        self.parameters = {}
        self.unsupported_parameters = set()   # PGET이 거절된 선택 항목 인덱스(옛 F/W의 PL 58 등)
        self.optional_probe = None            # PL 조회 뒤 자동으로 읽는 중인 선택 항목 인덱스
        self.optional_probe_needed = False    # PL 조회 뒤 아직 읽지 않은 선택 항목이 있는지
        self.settings_reload_pending = False
        self.positions = {}
        self.position_at = {}
        self.live_positions = {}     # 3D 화면용 최근 좌표(동작 중 값 포함, Teaching 판단에는 쓰지 않음)
        self.live_position_at = {}
        self.follow_axis = "Z"
        self.next_follow_poll = 0
        self.follow_fast_until = 0   # 동작이 끝난 뒤에도 잠시 빠르게 읽어 최종 좌표를 바로 반영한다
        self.sensor_interval = 1
        self.captured_targets = {}
        self.accept_rpos_capture = False
        self.paired_rpos = None
        self.axis_save_readback = None
        self.speed = None
        self.sensors = None
        self.sensors_at = None
        self.sensor_idle = False
        self.grip = None
        self.body_grip = None       # GSTA [07] 바디 보유(F/W 2026-12-03 이후, 이전 F/W는 None)
        self.grip_at = None
        self.status_raw = None      # 마지막 GSTA 원시 필드(상태 조회 탭 표시용, Enable 포함)
        self.status_raw_at = None
        self.longrun = None
        self.longrun_at = None
        self.lr_started = None
        self.lr_started_wall = None
        self.lr_limit = 0
        self.lr_terminal = None
        self.lr_operation = None
        self.lr_acknowledged = False   # GSTA 모드: LR 접수 응답을 받았는지(GSTATE 동작 번호 대신)
        self.lr_entered = False
        self.lr_final_count = None
        self.lr_deadline = None
        self.error_detail = ""
        self.error_queried = None
        self.diagnostics = {}
        self.diagnostic_name = None
        self.diagnostic_at = {}
        self.verified_settings = {}
        self.setting_verify = None
        self.setting_text = ""
        self.setting_unverified = {}
        self.operation_text = ""
        self.active_motion = None
        self.motion_id = None
        self.motion_correlate = False
        self.stop_wait = False
        self.stop_acknowledged = False
        self.pause_target = None
        self.pause_acknowledged = False
        self.pause_deadline = None
        self.paused_flag = False    # GSTA 모드: GSTA에 일시정지 필드가 없어 PAUSE/RESUME 응답·GLR로 추적한다
        self.motion_result = None   # 마지막 동작 결과("완료"·"오류"·"STOP"), 동작 요청 때 None
        self.motion_started = None
        self.last_response = ""
        self.response_serial = 0
        self.pending = None
        self.pending_user = False   # 대기 중인 명령이 사용자(입력·버튼) 요청인지
        self.sending_auto = False   # 지금 전송 중인 명령이 자동 조회인지(로그 창 구분용)
        self._user_next = None
        self.queue = deque()
        self.uncertain = False
        self.motion_wait = False
        self.observed_motion = False
        self.motion_base = 0
        self.motion_acknowledged = False
        self.completion_unknown = False
        self.next_poll = 0
        self.next_discovery = 0
        self.next_sensor_poll = 0
        self.next_grip_poll = 0
        self.track_longrun = False
        self.next_longrun_poll = 0
        self.ct_counts = None            # GDC (미감지, 확인) 횟수
        self.ct_counts_at = None
        self.ct_ignore = None            # 장비가 알려 준 LR CT 무시 모드(GDC 셋째 값·CTIGN 응답)
        self.ct_supported = None         # GDC: None 미확인 · True 응답 · False 옛 F/W(거절)
        self.ct_ignore_supported = None  # CTIGN: None 미확인 · False 옛 F/W(거절)
        self.next_ct_poll = 0
        self.next_ct_sync = 0
        self.lr_ct_start = None          # 마지막 LR 시작 때의 GDC (미감지, 확인)
        self.ct_reset_pending = False    # 'CT 초기화' 버튼: 다음 빈 차례에 GDC 0을 보낸다

    @property
    def extended(self):
        return self.schema == 1 and self.parameter_base is not None

    @property
    def gsta_only(self):
        """확장 F/W인데 자동 상태 조회를 GSTA로만 하는 모드(동작 번호·결과·단계 없이 busy로 판정)."""
        return self.extended and self.status_poll == "GSTA"

    def _status_query(self):
        return "GSTATE" if self.extended and not self.gsta_only else "GSTA"

    def _lr_known(self):
        """이번 LR이 장비에서 시작됐다고 볼 수 있는지: GSTATE는 동작 번호, GSTA 모드는 LR 접수 응답."""
        return self.lr_operation is not None or (self.gsta_only and self.lr_acknowledged)

    @property
    def fresh(self):
        return self.connected and self.state_at is not None and self.clock()-self.state_at <= 3

    @property
    def can_move(self):
        return (self.responding and self.schema is not None and not self.uncertain and not self.motion_wait and
                not self.stop_wait and not self.disconnected_during_motion and
                not self.track_longrun and self.state.idle and not self.state.busy and not self.state.error)

    @property
    def responding(self):
        return bool(self.version and self.fresh)

    def _fresh_at(self, timestamp, max_age=3):
        return self.connected and timestamp is not None and self.clock() - timestamp <= max_age

    def _invalidate_positions(self):
        self.positions.clear()
        self.position_at.clear()
        self.clear_teaching_capture()

    def clear_teaching_capture(self):
        self.captured_targets.clear()
        self.accept_rpos_capture = False

    @property
    def can_capture_teaching(self):
        return self.extended and self.can_move and self.state.homed

    @property
    def teaching_read_captures(self):
        return self.can_capture_teaching and self.paired_rpos is not False

    def _position_read_while_idle(self):
        return (self.fresh and self.state.idle and not self.state.busy and not self.uncertain
                and not self.motion_wait and not self.stop_wait and not self.disconnected_during_motion)

    def fresh_position(self, axis):
        if self._position_read_while_idle() and self._fresh_at(self.position_at.get(axis)):
            return self.positions.get(axis)
        return None

    def _record_position(self, axis, value):
        self.positions[axis] = value
        if self._position_read_while_idle():
            self.position_at[axis] = self.clock()
        else:
            self.position_at.pop(axis, None)

    def live_position(self, axis, max_age=3):
        """3D 화면용 최근 좌표. 동작 중에 읽은 값도 포함하며 오래되면 None."""
        if self._fresh_at(self.live_position_at.get(axis), max_age):
            return self.live_positions.get(axis)
        return None

    def _record_live_position(self, axis, value):
        self.live_positions[axis] = value
        self.live_position_at[axis] = self.clock()

    @property
    def fresh_sensors(self):
        return self.sensors if self._fresh_at(self.sensors_at) else None

    @property
    def fresh_grip(self):
        return self.grip if self._fresh_at(self.grip_at, 4) else None

    @property
    def y_position(self):
        sensors = self.fresh_sensors
        if sensors is None:
            return None
        # F/W 2026-11-20부터 GSENSOR 리밋은 1 = 감지
        return {(1, 0): "Forward", (0, 1): "Back",
                (0, 0): "양쪽 미감지", (1, 1): "센서 조합 확인"}[sensors[3:5]]

    def automatic_block(self):
        if not self.fresh:
            return "장비 상태 확인 필요"
        if not self.state.homed:
            return "HOME 필요"
        if not self.extended:
            return "CT 확인 가능한 F/W 필요"
        sensors = self.fresh_sensors
        if sensors is None or not self.sensor_idle:
            return "CT 센서 확인 중"
        if not sensors[0]:
            return "CT 바이알 미감지"
        return ""

    def can_pause(self, resume=False):
        if self.gsta_only:
            # GSTA에는 단계가 없다: S/W가 보낸 DECAP·CAP·LR 동작 중일 때만(F/W도 이 단계에서만 받는다)
            pausable = self.active_motion in (AUTOMATIC | LONGRUN_COMMANDS)
        else:
            pausable = self.state is not None and self.state.phase in PAUSABLE_PHASES
        return (self.extended and self.fresh and self.state.busy and not self.state.error
                and not self.stop_wait and not self.uncertain and self.pause_target is None
                and (self.state.paused if resume else not self.state.paused and pausable))

    def _ct_sync_due(self, now):
        """체크박스(ct_ignore_target)와 장비의 LR CT 무시 모드가 다르면 CTIGN을 보낼 때다."""
        return bool(self.ct_monitor and self.extended and self.ct_supported
                    and self.ct_ignore_supported is not False and self.ct_ignore_target is not None
                    and self.ct_ignore is not None and self.ct_ignore != self.ct_ignore_target
                    and now >= self.next_ct_sync)

    def ct_ignore_issue(self, wanted):
        """LR 시작 전 CT 무시 모드 확인: 체크 상태가 장비에 적용됐으면 빈 문자열, 아니면 이유."""
        if wanted:
            if self.ct_supported is False or self.ct_ignore_supported is False:
                return "이 F/W는 CT 무시 모드를 지원하지 않습니다(F/W 2026-12-07 이후 필요)"
            if self.ct_ignore is not True:
                return "CT 무시 모드 적용 확인 중입니다. 잠시 뒤 다시 시작하세요"
        elif self.ct_ignore is True:
            return "CT 무시 해제 적용 확인 중입니다. 잠시 뒤 다시 시작하세요"
        return ""

    @property
    def longrun_elapsed(self):
        if self.lr_started is not None:
            return max(0, (self.lr_terminal[2] if self.lr_terminal else self.clock()) - self.lr_started)
        return self.longrun_history[-1].elapsed if self.longrun_history else 0

    def start(self):
        self.stop()
        self.connected = True
        self.queue.extend(("VERSION", "GSTA", "SPEED", "PCONFIG"))
        self._pump()

    def _pump(self):
        if self.connected and self.pending is None and self.queue:
            command = self.queue.popleft()
            user = self._user_next is not None and command == self._user_next
            self._user_next = None
            self.pending = (command, self.clock()+3)
            self.pending_user = user
            self.sending_auto = not user
            try:
                sent = self.send(command)
            finally:
                self.sending_auto = False
            if not sent:
                self.pending = None
                self.queue.clear()
                self.uncertain = True
                self._request_unknown(command)

    def request(self, command):
        if not self.connected:
            return False
        try:
            command = command_bytes(command).decode("ascii").upper()
        except ValueError as error:
            self.report(str(error))
            return False
        name, _, arguments = command.partition(" ")
        args = arguments.replace(",", " ").split()
        if name == "STOP":
            if command != "STOP":
                self.report("STOP에는 인자를 넣을 수 없습니다.")
                return False
            if self.pending:
                self._request_unknown(self.pending[0])
            self.queue.clear()
            self.pending = None
            self.completion_unknown = False
            self.stop_wait = True
            self.stop_acknowledged = False
            self.pause_target = None
            self.paused_flag = False
            self._invalidate_positions()
            self.operation_text = "STOP · 요청 전송 / 정지 확인 대기"
            self._user_next = command
            self.queue.append(command)
            self._pump()
            return self.pending is not None
        if self.pending or self.queue:
            self.report("이전 명령의 응답을 기다리는 중입니다.")
            return False
        if name in {"RPOS", "SAVE"}:
            valid = {"Z", "R", "1"} if name == "SAVE" else CAPTURE_OFFSETS
            if args and (len(args) != 1 or args[0] not in valid):
                self.report(f"{name} · 인자를 확인하세요.")
                return False
            command = " ".join((name, *args))
        elif name in {"PL", "TEACH"} and len(args) == 2:
            command = f"{name} {args[0]},{args[1]}"
        elif name in (LONGRUN_COMMANDS | {"GPOS", "PGET", "PL"}):
            command = " ".join((name, *args))
        save_axis = command[5:].strip() if name == "SAVE" else ""
        longrun_limit = 0
        if name in LONGRUN_COMMANDS:
            if len(args) > 1 or (args and
                    (not re.fullmatch(r"[0-9]{1,7}", args[0]) or not 1 <= int(args[0]) <= 1000000)):
                self.report("Longrun · 반복 횟수는 1~1000000")
                return False
            if args:
                longrun_limit = int(args[0])
        if (name in EXTENDED or save_axis in {"1", "Z", "R"} or longrun_limit) and not self.extended:
            self.report("현재 F/W에서 확인되지 않은 기능입니다.")
            return False
        if name in MOTIONS and not self.can_move:
            self.report("장비 상태 확인·대기·오류 해제가 필요합니다.")
            return False
        if name in AUTOMATIC:
            reason = self.automatic_block()
            if reason:
                self.operation_text = f"{name} · 실행 안 함: {reason}"
                self.report(self.operation_text)
                return False
        if name in {"PAUSE", "RESUME"}:
            if not self.can_pause(resume=name == "RESUME"):
                return False
            self.pause_target = name == "PAUSE"
            self.pause_acknowledged = False
            self.pause_deadline = self.clock() + 3
            self.operation_text = f"{name} · 적용 확인 대기"
        query = name in QUERIES or command in {"SPEED","SPD","PL"}
        if not query and name not in MOTIONS and name not in {"PAUSE","RESUME"}:
            if (not self.fresh or not self.state.idle or self.state.busy or self.motion_wait
                    or self.stop_wait or self.uncertain or self.disconnected_during_motion):
                self.report("설정 변경은 장비 대기 상태에서만 가능합니다.")
                return False
        if name in MOTIONS:
            self._invalidate_positions()
            self.sensor_idle = False
            self.motion_wait = True
            self.motion_acknowledged = False
            self.completion_unknown = False
            self.observed_motion = False
            self.motion_base = self.state.operation
            self.motion_correlate = self.state.has_operation
            self.motion_id = None
            self.motion_result = None
            self.motion_started = self.clock()
            self.active_motion = name
            self.operation_text = f"{name} · 접수 확인 대기"
            if name in LONGRUN_COMMANDS:
                self.track_longrun = True
                self.longrun = None
                self.longrun_at = None
                self.lr_started = self.clock()
                self.lr_started_wall = datetime.now().astimezone()
                self.lr_limit = longrun_limit
                self.lr_operation = None
                self.lr_acknowledged = False
                self.lr_entered = False
                self.lr_final_count = None
                self.lr_terminal = None
                self.lr_deadline = None
                self.next_longrun_poll = 0
                # 이번 LR의 CT 미감지 횟수는 시작 때 GDC 값과의 차이다(대기 중 2초마다 읽은 값, 2026-12-10)
                self.lr_ct_start = self.ct_counts
        elif name in {"PL", "TEACH"} and "," in command:
            try:
                index, value = command.split(maxsplit=1)[1].split(",")
                index = int(index)
                value = parameter_value(value)
            except (ValueError, IndexError):
                self.report("파라미터 인덱스와 값이 올바르지 않습니다.")
                return False
            if self.extended and 0 <= index - self.parameter_base < len(PARAMETERS):
                self.setting_verify = (index, self.parameters.get(index), value)
            else:
                self.setting_verify = None
            self.setting_text = "설정 응답 대기"
        elif name == "RPOS":
            axis = command[5:].strip()
            if axis in CAPTURE_OFFSETS:
                if not self.can_capture_teaching:
                    self.report("축별 캡처는 HOME 완료 후 대기 상태에서 실행하세요.")
                    return False
                self.captured_targets.pop(axis, None)
            elif command == "RPOS":
                self.captured_targets.clear()
            self.accept_rpos_capture = self.can_capture_teaching
        elif name == "SAVE":
            if save_axis in CAPTURE_OFFSETS:
                captured = self.captured_targets.get(save_axis)
                if not self.can_capture_teaching or captured is None:
                    self.report(f"SAVE {save_axis} · HOME 완료 후 해당 축을 다시 캡처하세요.")
                    return False
                index = self.parameter_base + CAPTURE_OFFSETS[save_axis]
                self.axis_save_readback = (save_axis, index, captured)
            if save_axis not in CAPTURE_OFFSETS and self.setting_unverified:
                indexes = ", ".join(str(index) for index in sorted(self.setting_unverified))
                self.report(f"요청값과 일치하는지 확인하지 못한 설정: {indexes}. 값을 확인하거나 다시 적용하세요.")
                return False
            self.setting_text = "EEPROM 저장 확인 대기"
        elif command in {"SL", "CD", "PL"}:
            self.diagnostic_name = command
        self._user_next = command
        self.queue.append(command)
        self._pump()
        return self.pending is not None

    def reply_is_auto(self, line):
        """응답 줄이 자동 조회(주기 조회·연결 확인·후속 확인)의 응답이면 True.

        사용자 명령의 응답이나 출처를 알 수 없는 줄은 False로 두어 명령 로그에 남긴다.
        장비가 먼저 보내는 LR 완료 알림(LRCOUNT)은 자동 조회 로그로 보낸다."""
        name = line.strip().split(" ", 1)[0].upper()
        if name == "LRCOUNT":
            return True
        return bool(self.pending and not self.pending_user
                    and name == self.pending[0].split()[0].upper())

    def enqueue_queries(self, commands):
        """Queue read-only synchronization; never queue motion retries."""
        for command in commands:
            if command.split()[0] not in QUERIES and command not in {"SPEED","PL"}:
                raise ValueError("Only queries may be queued")
        self.queue.extend(commands)
        self._pump()

    def receive(self, line):
        match = re.match(r"^([A-Za-z?]+)(?:\s+(.*))?$", line.strip())
        if not match:
            return
        name, body = match.group(1).upper(), (match.group(2) or "").strip()
        expected = self.pending[0] if self.pending and name == self.pending[0].split()[0] else None
        failed = body in FAILURES or re.fullmatch(r"E\d+", body)
        if failed and expected and name == "GPOS" and not self.pending_user:
            # 3D 따라가기용 자동 조회: 제어 주기와 겹친 BUSY는 다음 조회에서 다시 읽는다.
            self.pending = None
            self._pump()
            return
        if (failed and expected and self.optional_probe is not None
                and self.pending[0] == f"PGET {self.optional_probe}"):
            # PL 58 등 선택 항목을 옛 F/W가 거절: 미지원으로 표시하고 설정 상태 문구는 바꾸지 않는다.
            self.unsupported_parameters.add(self.optional_probe)
            self.optional_probe = None
            self.pending = None
            self._pump()
            return
        if failed and expected and name in {"GDC", "CTIGN"} and not self.pending_user:
            # CT 미감지 횟수(GDC)·LR CT 무시 모드(CTIGN)를 모르는 옛 F/W: 미지원으로 두고 다시 묻지 않는다.
            if name == "GDC":
                self.ct_supported = False
            else:
                self.ct_ignore_supported = False
            self.pending = None
            self._pump()
            return
        if failed and name!="PCONFIG":
            if expected:
                self.last_response = line
                self.response_serial += 1
                self.pending=None
                self.queue.clear()
                self._request_rejected(expected, body)
                self.report(line)
            return
        values = fields(body)
        position_read = None
        try:
            if name in {"VERSION","VERS","VER"}:
                if not body or re.fullmatch(r"E\d+", body): return
                self.version = body
            elif name in {"GSTA","ST"}:
                if len(values) not in {5,7,8} or any(v not in {"0","1"} for v in values[:4]+values[5:]):
                    return
                if not re.fullmatch(r"E\d{4,}",values[4]):return
                # grip = (캡 보유, 바이알 감지). F/W 2026-12-03부터 8필드: [07] 바디 보유(isGripBody),
                # [08] 바이알 감지(isVialDetect). 7필드인 이전 F/W는 [07]이 바이알 감지다.
                flags = [v == "1" for v in values[5:]]
                self.grip = (flags[0], flags[-1]) if flags else None
                self.body_grip = flags[1] if len(flags) == 3 else None
                self.grip_at = self.clock()
                self.status_raw = tuple(values)
                self.status_raw_at = self.clock()
                self.next_grip_poll = self.clock() + 2
                if not self.extended or self.gsta_only:
                    busy = values[0] == "1"
                    if not busy:
                        self.paused_flag = False   # 끝났으면 일시정지도 아니다
                    self._update_state(DeviceState(busy,values[2]=="1",values[3]=="1",
                                                   paused=self.paused_flag and busy,
                                                   idle=not busy,error_code=values[4]), expected)
            elif name=="GSTATE":
                state = state_fields(body)
                # GSTA 모드에서 사용자가 직접 친 GSTATE는 로그로만 보여 주고, 판정 상태는 GSTA로만 갱신한다.
                if not self.gsta_only:
                    if self.state and self.state.has_operation and not state.has_operation:
                        return
                    if (self.state and self.state.has_operation and state.has_operation
                            and ((state.operation - self.state.operation) & 0xFFFFFFFF) >= 0x80000000):
                        return
                    self._update_state(state, expected)
            elif name in {"SPEED","SPD"}:
                speed=int(body.split()[-1])
                if not 1<=speed<=100: return
                self.speed=speed
            elif name=="PCONFIG":
                if not expected:
                    return
                self.retry_schema_at = None
                if len(values)==2 and values[0]=="1" and 1<=int(values[1])<=1000:
                    self.schema=1;self.parameter_base=int(values[1])
                else:
                    self.schema=0;self.parameter_base=None
            elif name=="GPOS":
                if len(values)!=2 or values[0] not in {"Z","R"}: return
                if expected and expected.split()[1:] != values[:1]:
                    return
                axis, value = values[0], parameter_value(values[1])   # Z mm / R 바퀴(F/W 2026-11-26)
                self._record_live_position(axis, value)
                if expected and not self.pending_user:
                    # 3D 따라가기 자동 조회는 화면용 값만 갱신한다(Teaching·상대 이동 기준값 아님).
                    self.pending = None
                    self._pump()
                    return
                self._record_position(axis, value)
                position_read = {axis: value}
            elif name=="RPOS":
                if not expected:
                    if len(values) == 1 and not self.extended and not self.paired_rpos:
                        self._record_position("Z", parameter_value(values[0]))
                    return
                axis = expected[5:].strip()
                if expected == "RPOS" and len(values) == 2:
                    z, r = map(parameter_value, values)   # Z mm, R 바퀴
                    readings = {"Z": z, "R": r}
                    self.paired_rpos = True
                elif len(values) == 1 and (expected == "RPOS" or axis in CAPTURE_OFFSETS):
                    readings = {axis or "Z": parameter_value(values[0])}
                else:
                    return
                for position_axis, value in readings.items():
                    self._record_position(position_axis, value)
                    self._record_live_position(position_axis, value)
                position_read = readings
                if (self.accept_rpos_capture and self.can_capture_teaching
                        and (len(readings) == 2 or axis in CAPTURE_OFFSETS)):
                    self.captured_targets.update(readings)
                elif self.accept_rpos_capture and expected == "RPOS" and len(readings) == 1:
                    self.paired_rpos = False
                    self.report("이 F/W는 Z/R 캡처를 지원하지 않습니다. GPOS와 기존 Teaching을 사용하세요.")
                self.accept_rpos_capture = False
            elif name=="PGET":
                if len(values)!=2: return
                index, number = int(values[0]), parameter_value(values[1])
                if expected and int(expected.split()[1]) != index:
                    return
                self.parameters[index] = number
                if index == self.optional_probe:
                    self.optional_probe = None
                    if "PL" in self.diagnostics:   # Status PL 표·EXCEL SAVE에도 같이 보인다
                        self.diagnostics["PL"][index] = number
                if expected:
                    if self.axis_save_readback and index == self.axis_save_readback[1]:
                        axis, _, captured = self.axis_save_readback
                        self.axis_save_readback = None
                        # F/W는 RPOS 때의 pulse를 그대로 저장한다. Z는 같은 pulse의 mm(3자리)로,
                        # R(base+21)은 0.1바퀴로 반올림해 응답하므로 캡처값도 같은 규칙으로 맞춰 비교한다.
                        shown = (axis_text("Z", number) if axis == "Z"
                                 else parameter_text(R_TURN_OFFSET, number))
                        unit = "mm" if axis == "Z" else "바퀴"
                        if not self._same_capture(axis, captured, number):
                            self.setting_text = (f"SAVE {axis} · 저장 후 조회 불일치: 캡처 {axis_text(axis, captured)}"
                                                 f" / 읽음 {shown} {unit}")
                            self.report(self.setting_text)
                        else:
                            self.setting_unverified.pop(index, None)
                            self.setting_text = f"SAVE {axis} · 저장 확인 / 조회 {shown} {unit}"
                            if axis == "R" and abs(captured * 10 - round(captured * 10)) > 1e-6:
                                self.setting_text += f" (캡처 {axis_text('R', captured)}바퀴, 조회는 0.1바퀴 반올림)"
                    else:
                        self._settings_readback(index, number)
            elif name=="GSENSOR":
                self.sensors = sensor_fields(body)
                self.sensors_at = self.clock()
                self.sensor_idle = bool(self.fresh and self.state.idle and not self.state.busy
                                        and not self.motion_wait and not self.stop_wait)
                self.next_sensor_poll = self.clock() + self.sensor_interval
            elif name=="GLR":
                progress = longrun_fields(body)
                if not self.track_longrun or (self._lr_known() and progress[1] == self.lr_limit):
                    self.longrun = progress
                    self.longrun_at = self.clock()
                    if self.gsta_only and self.track_longrun and progress[4]:
                        self.lr_entered = True                  # LR 접수 뒤 진행 중인 GLR
                        self.paused_flag = bool(progress[3])    # GSTA에 없는 일시정지 여부는 GLR로 맞춘다
                if expected and self.lr_terminal and not progress[4] and progress[1] == self.lr_limit:
                    self.lr_final_count = progress[0]
            elif name == "GDC":
                # F/W 2026-12-07: 미감지,확인,LR CT 무시 모드(0/1)
                if len(values) != 3 or values[2] not in {"0", "1"}:
                    return
                self.ct_counts = (int(values[0]), int(values[1]))
                self.ct_counts_at = self.clock()
                start = self.lr_ct_start
                if start and (self.ct_counts[0] < start[0] or self.ct_counts[1] < start[1]):
                    self.lr_ct_start = (0, 0)   # LR 뒤 GDC 0(초기화)으로 줄었으면 초기화 이후 횟수로 센다
                self.ct_ignore = values[2] == "1"
                self.ct_supported = True
            elif name == "CTIGN":
                if body not in {"0", "1"}:
                    return
                self.ct_ignore = body == "1"
            elif name in {"GERD","ERD"}:
                if expected:
                    self.error_detail=body
            elif expected in {"SL", "CD", "PL"}:
                data = snapshot(name, body)
                if name == "PL" and self.extended:
                    base = self.parameter_base
                    if not (set(range(base, base + PL_LIST_COUNT)) <= data.keys()
                            <= set(range(base, base + len(PARAMETERS)))):
                        return
                    self.parameters.update(data)
                    optional = base + CAP_R_CURRENT_OFFSET
                    # 바로 큐에 넣지 않고 tick()이 할 일이 없을 때 한 번 읽는다(사용자 요청을 막지 않게).
                    self.optional_probe_needed = (optional not in data
                                                  and optional not in self.unsupported_parameters)
                    if self.settings_reload_pending:
                        self.setting_text = "장비 설정 재조회 완료"
                    self.settings_reload_pending = False
                self.diagnostics[name] = data
                self.diagnostic_at[name] = self.clock()
            elif name in MOTIONS and body.upper() != MOTION_ACK.get(name, "OK"):
                return
            elif expected and name == "STOP" and body.upper() != "STOP":
                return
            elif expected and name in {"SAVE", "PL", "TEACH"} and body != "OK":
                return
        except (ValueError, IndexError, OverflowError):
            return
        if expected:
            command=expected
            self.last_response=line
            self.response_serial += 1
            self.pending=None
            if name=="PCONFIG" and self.extended:
                self.queue.appendleft(self._status_query())
            elif name in MOTIONS or name in {"STOP","CLR","CLEAR","DRT","PAUSE","RESUME"}:
                if name in MOTIONS:
                    self.motion_acknowledged = True
                    self.lr_acknowledged = name in LONGRUN_COMMANDS
                    self.operation_text = f"{name} · 접수됨 / 실행 확인 대기"
                elif name == "STOP":
                    self.stop_acknowledged = True
                elif name in {"PAUSE", "RESUME"}:
                    self.pause_acknowledged = body.upper() == name
                    if not self.pause_acknowledged:
                        self.pause_target = None
                        self.operation_text = f"{name} · 요청 거절"
                    elif self.gsta_only:
                        self.paused_flag = name == "PAUSE"   # GSTA에는 일시정지 필드가 없다
                self.queue.appendleft(self._status_query())
            elif name in {"TEACH","PL"} and "," in command:
                self.captured_targets.clear()
                if self.setting_verify:
                    index = self._track_setting_write()
                    self.setting_text = "RAM 값 확인 중"
                    self.queue.appendleft(f"PGET {index}")
                else:
                    self.setting_text = "RAM 변경 응답 · 이 항목의 읽기 검증 미지원"
            elif name == "SAVE":
                if self.axis_save_readback:
                    axis, index, captured = self.axis_save_readback
                    self.captured_targets.pop(axis, None)
                    before = self.parameters.pop(index, None)
                    self.verified_settings.pop(index, None)
                    self.setting_unverified[index] = (before, captured)
                    self.setting_text = f"SAVE {axis} · EEPROM 응답 확인 / 설정값 조회 중"
                    self.queue.appendleft(f"PGET {index}")
                else:
                    self.captured_targets.clear()
                    self.verified_settings.clear()
                    self.setting_text = "EEPROM 저장 확인"
            elif name in SETTINGS_RESET:
                self._invalidate_settings()
                self.queue.appendleft(self._status_query())
            elif name == "GLR" and self.lr_final_count is not None:
                self.queue.appendleft(self._status_query())
            self._pump()
            return position_read

    def _track_setting_write(self):
        index, before, requested = self.setting_verify
        self.setting_verify = None
        before = self.setting_unverified.get(index, (before, requested))[0]
        self.setting_unverified[index] = (before, requested)
        return index

    def _invalidate_settings(self):
        self.parameters.clear()
        self._invalidate_positions()
        self.verified_settings.clear()
        self.setting_unverified.clear()
        self.setting_text = "장비 설정 재조회 필요"
        self.settings_reload_pending = self.extended
        self.sensor_idle = False
        self.state_at = None

    def _settings_readback(self, index, number):
        if index not in self.setting_unverified:
            return
        before, requested = self.setting_unverified[index]
        offset = index - (self.parameter_base or 0)
        if not same_setting(offset, number, requested):
            self.setting_text = (f"RAM 검증 불일치 [{index}]: 요청 {parameter_text(offset, requested)}"
                                 f" / 읽음 {parameter_text(offset, number)}")
            self.report(self.setting_text)
            return
        del self.setting_unverified[index]
        original = self.verified_settings.get(index, (before, number))[0]
        self.verified_settings[index] = (original, number)
        self.setting_text = (f"RAM 확인: {parameter_text(offset, before) if before is not None else '미조회'}"
                             f" → {parameter_text(offset, number)}")

    @staticmethod
    def _same_capture(axis, captured, number):
        """SAVE Z/R 후 PGET 값이 캡처값과 같은지: Z는 pulse, R은 0.1바퀴 반올림으로 비교한다."""
        if axis == "Z":
            return axis_pulse("Z", captured) == axis_pulse("Z", number)
        tenth = R_DECAP_STEP_PULSE
        pulse = axis_pulse("R", captured)
        return lround_div(pulse, tenth) == round(number * 10)

    def _request_rejected(self, command, reason):
        name = command.split()[0]
        if name in MOTIONS:
            self.motion_wait = False
            self.active_motion = None
            self.operation_text = f"{name} · 접수 거절: {reason}"
            if name in LONGRUN_COMMANDS:
                self._finish_longrun("접수 거절", error=reason)
        elif name == "STOP":
            self.operation_text = f"STOP · 정지 여부 미확인: {reason}"
        elif name in {"PAUSE", "RESUME"}:
            self.pause_target = None
            self.operation_text = f"{name} · 요청 거절: {reason}"
        elif command == "PL" and self.settings_reload_pending:
            self.settings_reload_pending = False
            self.setting_text = f"장비 설정 재조회 실패: {reason}"
        elif name == "SAVE" or command.startswith(("PL ", "TEACH ", "PGET ")):
            if name == "SAVE" and reason == "NO_RPOS":
                self.captured_targets.pop(command[5:].strip(), None)
            if name in {"SAVE", "PGET"}:
                self.axis_save_readback = None
            self.setting_verify = None
            self.setting_text = f"{name} · 확인 실패: {reason}"

    def _request_unknown(self, command):
        name = command.split()[0]
        if name == "SAVE":
            self.axis_save_readback = None
            axis = command[5:].strip()
            if axis in CAPTURE_OFFSETS:
                self.captured_targets.pop(axis, None)
            else:
                self.captured_targets.clear()
        elif name in SETTINGS_RESET:
            self._invalidate_settings()
        elif command == "PL" and self.settings_reload_pending:
            self.settings_reload_pending = False
            self.setting_text = "장비 설정 재조회 결과 미확인"
        elif command.startswith(("PL ", "TEACH ")):
            self.captured_targets.clear()
        elif name == "PGET" and self.axis_save_readback:
            self.axis_save_readback = None
            self.setting_text = "EEPROM 응답 확인 · 저장 후 설정값 조회 미확인"
            return
        if name in MOTIONS or name == "STOP":
            self.operation_text = f"{name} · 결과 미확인"
        elif name in {"PAUSE", "RESUME"}:
            self.pause_target = None
            self.operation_text = f"{name} · 적용 미확인"
        elif (name == "SAVE" or (self.setting_verify and name in {"PL", "TEACH"})
              or (name == "PGET" and self.setting_unverified)):
            if self.setting_verify and name in {"PL", "TEACH"}:
                self._track_setting_write()
            self.setting_text = f"{name} · 결과 미확인, 장비 값 재조회 필요"

    def _finish_longrun(self, result, count=None, error=None):
        if self.lr_started is not None:
            self.longrun_history.append(LongrunRecord(
                self.lr_started_wall, self.lr_limit, count, self.longrun_elapsed, result,
                error or (self.state.error_code if self.state else "")))
        self.lr_started = None
        self.lr_terminal = None
        self.lr_deadline = None
        self.lr_final_count = None
        self.track_longrun = False
        if self.ct_monitor and self.ct_supported:
            self.next_ct_poll = 0   # 이번 LR의 마지막 CT 확인까지 담기도록 GDC를 바로 다시 읽는다

    def request_ct_reset(self):
        """'CT 초기화' 버튼: GDC 0을 다음 빈 차례에 보내도록 예약한다(자동 조회 사이에 끼워 넣는다)."""
        if not (self.connected and self.extended and self.ct_supported):
            return False
        self.ct_reset_pending = True
        return True

    def ct_run(self):
        """마지막 LR 시작(또는 그 뒤 초기화) 이후 (CT 미감지, 확인) 횟수. 모르면 None."""
        if self.lr_ct_start is None or self.ct_counts is None:
            return None
        return tuple(now - start for now, start in zip(self.ct_counts, self.lr_ct_start))

    def _terminal_longrun(self, result):
        if self.lr_started is None or self.lr_terminal:
            return
        if self.extended and self._lr_known() and self.lr_entered:
            now = self.clock()
            self.lr_terminal = (result, self.state.error_code, now)
            self.lr_deadline = now + 5
            self.next_longrun_poll = now
        else:
            self._finish_longrun(result + " · 최종 횟수 미확인")

    def _update_state(self, state, expected):
        previous_code = self.state.error_code if self.state and self.state.error else None
        was_moving = bool(self.state and (self.state.busy or not self.state.idle))
        home_changed = bool(self.state and self.state.homed != state.homed)
        new_operation = bool(state.has_operation and self.state and self.state.has_operation
                             and state.operation != self.state.operation)
        self.state = state
        if not state.error or state.error_code != previous_code:
            self.error_detail = ""
            self.error_queried = None
        self.state_at=self.clock()
        self.uncertain=False
        self.next_poll = self.clock() + 0.5
        idle = state.idle and not state.busy
        if not idle or new_operation:
            self.sensor_idle = False
        if not idle or new_operation or was_moving or home_changed or state.error:
            self._invalidate_positions()
        if self.lr_terminal and self.lr_final_count is not None and expected == self._status_query():
            result, error, _ = self.lr_terminal
            # GSTA 모드는 동작 번호가 없으므로 최종 GLR 뒤 GSTA가 대기(busy=0)인지만 본다.
            if not idle or (not self.gsta_only and
                            (state.operation != self.lr_operation or not state.has_operation)):
                self._finish_longrun(result + " · 최종 횟수 미확인", error=error)
            else:
                if result == "목표 달성" and self.lr_final_count != self.lr_limit:
                    result = "종료 · 목표 미달"
                self._finish_longrun(result, self.lr_final_count, error)
        if (self.motion_wait and self.motion_acknowledged and state.has_operation
                and state.operation == ((self.motion_base + 1) & 0xFFFFFFFF)):
            self.motion_id = state.operation
            if self.active_motion in LONGRUN_COMMANDS:
                self.lr_operation = state.operation
                self.lr_entered |= (state.result == 2 or
                                    (state.result == 1 and state.phase == 16 and state.busy))
        if (self.gsta_only and self.motion_wait and self.motion_acknowledged
                and self.active_motion in LONGRUN_COMMANDS and (state.busy or state.error)):
            # LR 접수 뒤 busy=1: F/W는 LR 전체 동안 busy를 유지한다. 접수 뒤 첫 GSTA가 이미 오류여도
            # (GSTA 한 번 사이에 난 오류, 2026-12-07 점검) LR은 시작된 것이므로 최종 횟수를 GLR로 읽는다.
            self.lr_entered = True
        if self.stop_wait:
            if self.stop_acknowledged and idle:
                self.stop_wait = False
                self.motion_wait = False
                self.active_motion = None
                self.disconnected_during_motion = False
                self.motion_result = "STOP"
                self.operation_text = "STOP · 정지 확인" if self.extended else "STOP · Busy 해제 (기존 F/W)"
                if self.gsta_only and self._lr_known():
                    outcome = "오류" if state.error else "STOP"
                elif self.lr_operation is not None and self.lr_operation == state.operation:
                    outcome = "오류" if state.result == 4 else "목표 달성" if state.result == 2 and self.lr_limit else "STOP"
                else:
                    outcome = "STOP · 실행 여부 미확인"
                self._terminal_longrun(outcome)
            return
        if self.pause_target is not None:
            if self.pause_acknowledged and state.paused == self.pause_target and state.busy:
                self.operation_text = "일시정지 확인" if self.pause_target else "재개 확인"
                self.pause_target = None
            elif idle or self.clock() >= self.pause_deadline:
                self.operation_text = "일시정지/재개 적용 미확인"
                self.pause_target = None
        if not self.motion_wait:
            return
        if self.motion_correlate:
            running = state.has_operation and self.motion_id == state.operation and state.result == 1
            finished = state.has_operation and self.motion_id == state.operation and state.result in {2, 3, 4}
        else:
            running = state.busy or not state.idle
            finished = self.motion_acknowledged and (self.observed_motion or state.error)
            if self.gsta_only and self.motion_acknowledged and expected == "GSTA":
                # F/W 2026-12-03: 접수 즉시 busy=1. 접수 응답 뒤 보낸 GSTA가 busy=0이면 이미 끝난 것이다
                # (CGRIP·짧은 MOVE처럼 GSTA 한 번 사이에 끝나는 동작 포함).
                finished = True
        if running and not idle:
            self.observed_motion = True
            self.completion_unknown = False
            if self.pause_target is None and self.operation_text not in {"일시정지 확인", "재개 확인"}:
                self.operation_text = f"{self.active_motion} · {'일시정지' if state.paused else '동작 중'}"
        if finished and idle:
            result = "오류" if state.error or state.result == 4 else "STOP" if state.result == 3 else "완료"
            display = "F/W 완료 응답" if result == "완료" and self.active_motion in AUTOMATIC else result
            self.operation_text = f"{self.active_motion} · {display}"
            self.motion_result = result
            self.motion_wait = False
            self.completion_unknown = False
            self._terminal_longrun("목표 달성" if result == "완료" and self.lr_limit else result)
            self.active_motion = None
        elif idle and ((self.motion_acknowledged and not self.motion_correlate) or
                       (self.motion_started is not None and self.clock() - self.motion_started >= 3)):
            if not self.completion_unknown:
                self.report("완료를 확인하지 못했습니다. STOP 후 상태를 다시 확인하세요.")
            self.completion_unknown = True

    def tick(self, poll=True, sensors=False, follow=False):
        """follow=True면 3D 따라가기용으로 GPOS Z/R를 번갈아 읽고, 동작 중에는 센서도 더 자주 읽는다."""
        if self.pending and self.clock()>=self.pending[1]:
            command=self.pending[0]
            if self.optional_probe is not None and command == f"PGET {self.optional_probe}":
                # 선택 항목 자동 조회 무응답: 동작 상태와 무관하므로 조용히 접고 다음 PL 조회 때 다시 읽는다.
                self.optional_probe = None
                self.pending = None
                self.next_poll = self.clock() + 0.5
                return
            if command=="PCONFIG":
                self.schema=0;self.parameter_base=None
                self.retry_schema_at = self.clock() + 10
            self.pending=None;self.queue.clear();self.uncertain=True
            self._request_unknown(command)
            if command == "GLR" and self.lr_terminal:
                self._finish_longrun(self.lr_terminal[0] + " · 최종 횟수 미확인")
            self.report(f"응답 시간 초과: {command}. 동작 결과를 확인하세요.")
            self.next_poll=self.clock()+0.5
            return
        if not poll or not self.connected or self.pending or self.queue:
            return
        now = self.clock()
        moving = bool(self.motion_wait or self.stop_wait or
                      (self.state and (self.state.busy or not self.state.idle)))
        follow = follow and self.extended and not self.track_longrun
        if moving:
            self.follow_fast_until = now + 1
        fast = follow and now < self.follow_fast_until
        self.sensor_interval = 0.5 if fast else 1
        self.next_sensor_poll = min(self.next_sensor_poll, now + self.sensor_interval)
        if fast:
            self.next_follow_poll = min(self.next_follow_poll, now + 0.1)  # 동작 시작 즉시 빠른 조회로
        if self.lr_terminal and now >= self.lr_deadline:
            self._finish_longrun(self.lr_terminal[0] + " · 최종 횟수 미확인")
        if self.lr_terminal and now >= self.next_longrun_poll:
            command = "GLR"
            self.next_longrun_poll = now + 0.5
        elif now >= self.next_poll:
            command = self._status_query()
            self.next_poll = now + 0.5
        elif self.settings_reload_pending and self.fresh and self.state.idle and not self.state.busy:
            command = "PL"
        elif self.optional_probe_needed and self.extended:
            # PL 58(CAP R 전류 비율)은 PL 전체 조회에 없으므로 따로 한 번 읽는다. 다음 PL 조회 전까지 다시 시도하지 않는다.
            self.optional_probe_needed = False
            self.optional_probe = self.parameter_base + CAP_R_CURRENT_OFFSET
            command = f"PGET {self.optional_probe}"
        elif now >= self.next_discovery and (not self.version or self.schema is None or
                                             (self.retry_schema_at is not None and now >= self.retry_schema_at)):
            command = "VERSION" if not self.version else "PCONFIG"
            self.next_discovery = now + 2
        elif self.state and self.state.error and self.error_queried != self.state.error_code:
            command = "GERD"
            self.error_queried = self.state.error_code
        elif self._ct_sync_due(now):
            command = f"CTIGN {int(self.ct_ignore_target)}"
            self.next_ct_sync = now + 2
        elif self.ct_reset_pending and self.extended and self.ct_supported:
            command = "GDC 0"   # 두 횟수를 지우고 지운 값(0,0,모드)으로 답한다
            self.ct_reset_pending = False
            self.next_ct_poll = now + 2
        elif self.extended and self.track_longrun and self._lr_known() and now >= self.next_longrun_poll:
            command = "GLR"
            self.next_longrun_poll = now + 1
        elif self.extended and sensors and now >= self.next_sensor_poll:
            command = "GSENSOR"
            self.next_sensor_poll = now + 1
        elif self.ct_monitor and self.extended and self.ct_supported is not False and now >= self.next_ct_poll:
            # Longrun 탭: CT 미감지 횟수와 장비의 CT 무시 모드. LR 진행(GLR)·센서 기록보다 뒤에 둔다
            # (응답이 늦어 조회 기회가 적을 때 GDC가 GLR 자리를 빼앗지 않게, 2026-12-07 점검).
            command = "GDC"
            self.next_ct_poll = now + 2
        elif self.extended and sensors and now >= self.next_grip_poll:
            command = "GSTA"
            self.next_grip_poll = now + 2
        elif follow and now >= self.next_follow_poll:
            command = f"GPOS {self.follow_axis}"
            self.follow_axis = "R" if self.follow_axis == "Z" else "Z"
            # 동작 중(과 끝난 뒤 1초)에는 다른 조회가 없는 tick(100 ms)마다, 대기 중에는 1초마다 읽는다.
            self.next_follow_poll = now + (0.1 if fast else 1) - 0.01
        else:
            return
        self.queue.append(command)
        self._pump()

    def axis_limits(self, axis):
        """Return ((low, high), "") from verified RAM limits, or (None, reason).

        단위는 명령과 같다: Z mm(PL 7/9/10), R 바퀴(TMC429 좌표 한계)."""
        if not self.extended:
            return None, f"{axis} 리미트를 확인할 수 있는 확장 F/W가 아닙니다."
        if axis == "R":
            # F/W CDecap_GetLimits(): 회전축은 PL 8/11/12와 무관하게 TMC429 좌표 범위만 허용한다.
            return (-R_POSITION_RANGE, R_POSITION_RANGE), ""
        b=self.parameter_base
        offsets=(7,9,10)
        indexes = [b + offset for offset in (*offsets, 13)]
        missing = [index for index in indexes if index not in self.parameters]
        if missing:
            return None, (f"{axis} 리미트를 아직 읽지 못했습니다(PL {', '.join(map(str, missing))}). "
                          "Status 탭에서 PL을 조회하세요.")
        unverified = [index for index in indexes if index in self.setting_unverified]
        if unverified:
            return None, (f"{axis} 리미트 변경값이 검증되지 않았습니다"
                          f"(PL {', '.join(map(str, unverified))}). 값을 다시 읽으세요.")
        limit=self.parameters[b+offsets[0]]
        low,high=-limit,limit
        soft = bool(self.parameters[b+13])
        if soft:
            low=max(low,self.parameters[b+offsets[1]])
            high=min(high,self.parameters[b+offsets[2]])
        if not (0<axis_pulse("Z", limit)<=TMC429_RANGE and axis_pulse("Z", low)<axis_pulse("Z", high)):
            detail = f"기본 ±{axis_text('Z', limit)}"
            if soft:
                detail += (f", 소프트 {axis_text('Z', self.parameters[b+offsets[1]])}"
                           f"~{axis_text('Z', self.parameters[b+offsets[2]])}")
            return None, f"{axis} 리미트 설정이 유효하지 않습니다({detail} mm)."
        return (low, high), ""

    def range_issue(self, axis, target):
        """Explain why a target cannot pass the PC-side limit check; empty when allowed.

        target은 명령 단위(Z mm, R 바퀴). F/W처럼 pulse로 바꿔 비교한다."""
        limits, reason = self.axis_limits(axis)
        if limits is None:
            return reason
        low, high = limits
        if axis == "Z":
            inside = axis_pulse("Z", low) <= axis_pulse("Z", target) <= axis_pulse("Z", high)
        else:
            inside = abs(axis_pulse("R", target)) <= TMC429_RANGE   # F/W처럼 반올림한 뒤 판정
        if not inside:
            unit = " mm" if axis == "Z" else "바퀴"
            return (f"{axis} 목표 {axis_text(axis, target)}{unit}가 "
                    f"리미트 범위 {axis_text(axis, low)}~{axis_text(axis, high)}{unit} 밖입니다.")
        return ""

    def target_in_range(self, axis, target):
        return not self.range_issue(axis, target)

    def parameter_supported(self, offset):
        """F/W가 거절한 선택 항목(옛 F/W의 PL 58 등)이 아니면 True."""
        return self.parameter_base is None or self.parameter_base + offset not in self.unsupported_parameters

    def missing_parameters(self):
        """아직 읽지 못한 PL 항목 offset 목록(미지원 항목은 빼고)."""
        if self.parameter_base is None:
            return list(range(len(PARAMETERS)))
        return [offset for offset in range(len(PARAMETERS))
                if self.parameter_base + offset not in self.parameters and self.parameter_supported(offset)]

    def parameter_issue(self, offset, value):
        """value는 명령 단위(Z 항목 mm·mm/s·mm/s^2, base+21 바퀴, 나머지는 F/W 정수/실수 그대로)."""
        if offset in INTEGER_OFFSETS and (not float(value).is_integer()
                                          or not -2147483648 <= value <= 2147483647):
            return "이 설정은 32비트 정수 범위로 입력하세요."
        limit = WIDE_RANGE if offset in WIDE_OFFSETS else TMC429_RANGE
        if offset in Z_MM_OFFSETS and abs(axis_pulse("Z", value)) > limit:
            return f"Z 설정값은 ±{number_text(limit / Z_PULSE_PER_MM, 3)} mm 이내입니다({limit} pulse)."
        if offset in R_TURN_WIRE_OFFSETS and abs(axis_pulse("R", value)) > limit:
            return (f"R 설정값은 ±{number_text(limit / R_PULSE_PER_REV, 6)}바퀴 이내입니다"
                    f"({limit} pulse, 1바퀴 = {R_PULSE_PER_REV} pulse).")
        if offset in {2, 3, 13} and value not in {0, 1}:
            return "전류 선택과 소프트 리미트 사용은 0 또는 1입니다."
        if offset == 6 and not 0 <= value <= 8:
            return "분해능 코드는 0~8입니다."
        if offset in {4, 5} and not 0 <= value <= 100:
            return "정지 전류 비율은 0~100%입니다."
        if offset == CAP_R_CURRENT_OFFSET:
            if self.parameter_base is not None and self.parameter_base + offset in self.unsupported_parameters:
                return "이 장비 F/W는 CAP R 전류 비율(PL 58)을 지원하지 않습니다."
            low, high = CAP_R_CURRENT_RANGE
            if not low <= value <= high:
                return f"CAP R 전류 비율은 {low}~{high}% 정수입니다(R 전류 대비)."
        if offset == 7 and not 1 <= axis_pulse("Z", value) <= TMC429_RANGE:
            return "Z 기본 리미트는 0 초과 10485.758 mm 이하입니다(1 pulse = 0.00125 mm)."
        if offset == 8 and axis_pulse("R", value) < 0:
            return "R 기본 리미트는 0바퀴 이상입니다."
        if offset in {14, 15} and axis_pulse("Z", value) <= 0:
            return "Z 속도와 가속도는 0보다 커야 합니다(최소 0.00125)."
        if offset in {19, 20} and axis_pulse("R", value) <= 0:
            return "R 속도와 가속도는 0보다 커야 합니다(최소 1 pulse = 0.000004바퀴)."
        if offset == R_TURN_OFFSET:
            issue = r_decap_issue(value)
            if issue:
                return issue
        if offset in {16, 17, 18, 21}:
            issue = self.range_issue("R" if offset == 21 else "Z", value)
            if issue:
                return issue
        if offset in {0, 1, 2, 3}:
            current = self.parameters.get(self.parameter_base + offset % 2)
            code = self.parameters.get(self.parameter_base + offset % 2 + 2)
            if offset in {0, 1}:
                current = value
            else:
                code = value
            max_current = 1.7 if code == 1 else 3.1
            if current is not None and not 0 < current <= max_current:
                return f"실행 전류는 선택한 범위에서 0 초과 {max_current:g} A 이하여야 합니다."
        if offset in {7, 8, 9, 10, 11, 12, 13}:
            values = {i: self.parameters.get(self.parameter_base + i) for i in range(7, 22)}
            values[offset] = value
            if offset in {11, 12}:
                # R 소프트 리미트는 이동 범위에 쓰이지 않지만 F/W는 음 < 양 순서를 검사한다.
                low, high = values[11], values[12]
                if low is None or high is None:
                    return "먼저 현재 장비 리미트를 읽어주세요."
                if low >= high:
                    return "음의 리미트가 양의 리미트보다 작아야 합니다."
            for basic, neg, pos, targets in ((7, 9, 10, (16, 17, 18)),):
                if offset not in {basic, neg, pos, 13}:
                    continue
                limit, low, high = (values[i] for i in (basic, neg, pos))
                if None in (limit, low, high):
                    return "먼저 현재 장비 리미트를 읽어주세요."
                if low >= high:
                    return "음의 리미트가 양의 리미트보다 작아야 합니다."
                lower, upper = (-limit, limit)
                if values[13]:
                    lower, upper = max(lower, low), min(upper, high)
                if lower >= upper:
                    return "기본 리미트와 소프트 리미트의 공통 이동 범위가 없습니다."
                if any(values[i] is not None and not lower <= values[i] <= upper for i in targets):
                    return "새 리미트에 이미 읽은 티칭 값이 포함되지 않습니다."
        return ""
