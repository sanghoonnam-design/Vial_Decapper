"""Timed simulation of the commands used by Vial Decapper Software."""
from dataclasses import dataclass
import math
import re
from time import monotonic


PARAMETER_BASE = 35
# 내부 값은 F/W xPL처럼 pulse다. 명령으로는 Z mm, R DECAP 회전수로 주고받는다(F/W 2026-11-26).
DEFAULT_PARAMETERS = (
    1.2, 1.2, 0, 0, 30, 30, 4, 160000, 100000, -160000, 160000,
    -100000, 100000, 1, 300000, 20000, 10000, 15000, 0, 300000, 20000, 576000,
    50,
)
# F/W 2026-11-27: base+22(PL 58) CAP R 전류 비율(%, 정수 10~100). PL 전체 조회 응답에는 넣지 않는다.
CAP_R_CURRENT_OFFSET = 22
PL_LIST_COUNT = 22
Z_PULSE_PER_MM = 800          # F/W CDecap.h
R_PULSE_PER_REV = 230400      # F/W CDecap.h
TMC429_RANGE = 8388607
WIDE_RANGE = 2147483647            # F/W CMD_WIDE_LIMIT(INT32_MAX): 기본 리미트·속도·가속도
WIDE_OFFSETS = {7, 8, 14, 15, 19, 20}
Z_MM_OFFSETS = {7, 9, 10, 14, 15, 16, 17, 18}
R_DECAP_OFFSET = 21
R_TURN_WIRE_OFFSETS = {8, 11, 12, 19, 20}   # F/W 18:48 빌드: R 리미트·가속도·속도는 바퀴(응답 6자리)
INVALID_ARGUMENT = "E2110"    # F/W ERROR_CODE_INVALID_ARGUMENT(PL 설정 실패 응답)
TEACH_AXES = {16: "Z", 17: "Z", 18: "Z", 21: "R"}
SAVE_OFFSETS = {"Z": 16, "R": 21}
# Representative fault-time inputs and sequence steps from CDecap.
FAULT_CASES = {
    "E2800": ("CAP", 8, "Z/R move exceeded the time limit"),
    "E2810": ("MOVE A Z", 0, "Z position 160001 outside [-160000,160000] pulse"),
    "E2820": ("ABNORMAL", 0, "Abnormal Decapper state"),
    "E2850": ("HOME", 3, "Z home sensor not reached during fast search (H=0 L=0 expected L=1)"),
    "E2851": ("HOME", 6, "Z home sensor did not release (H=0 L=1 expected L=0)"),
    "E2860": ("READY 0", 0, "Y Forward limit not reached (F=0 B=1 expected F=1)"),
    "E2861": ("READY 1", 0, "Y Back limit not reached (F=1 B=0 expected B=1)"),
    "E2870": ("CAP", 9, "Cap release not confirmed (Open=0 Close=0 expected 1/0)"),
    # 그리퍼 Open·Close 동시 감지(1/1) 50 ms: F/W는 대기 중에도 검사한다(대기 중이면 IDLE step=0)
    "E2871": ("IDLE", 0, "Cap grip sensor fault (Open=1 Close=1)"),
    "E2872": ("DECAP", 7, "Cap hold not confirmed (Open=0 Close=1 expected 0/0)"),
    "E2873": ("DECAP", 10, "Cap not held after decap (Open=0 Close=1 expected 0/0)"),
    "E2874": ("CAP", 0, "No cap held at CAP start (Open=1 Close=0 expected 0/0)"),
    "E2880": ("DECAP", 2, "Body hold not confirmed (Open=1 Close=0 expected 0/0)"),
    "E2881": ("IDLE", 0, "Body grip sensor fault (Open=1 Close=1)"),
    "E2882": ("DECAP", 13, "Body release not confirmed (Open=0 Close=0 expected 1/0)"),
    "E2890": ("MOVE A Z", 0, "Z travel blocked by High limit (H=1 L=0)"),
    "E2891": ("MOVE A Z", 0, "Z travel blocked by Low limit (H=0 L=1)"),
    "E2892": ("HOME", 3, "Z High and Low limits both active (H=1 L=1)"),
}
Z_LIMIT_FAULTS = {"E2890", "E2891", "E2892"}
SEQUENCE_STEPS = {
    "E2800": {"CAP": 8, "DECAP": 8, "UCAP": 8, "UDECAP": 8},
    "E2860": {"CAP": 11, "DECAP": 11, "HOME": 13},
    "E2861": {"CAP": 3, "DECAP": 4},
    "E2870": {"CAP": 9, "UCAP": 9},
    "E2872": {"DECAP": 7, "UDECAP": 7},
    "E2873": {"DECAP": 10, "UDECAP": 12},
    "E2874": {"CAP": 0, "UCAP": 0},                       # F/W 2026-12-01: CAP 시작 뚜껑 보유 확인
    "E2880": {"CAP": 2, "DECAP": 2},
    "E2882": {"CAP": 13, "DECAP": 13, "HOME": 15, "ORG": 5},  # F/W 2026-12-01: Y 이동 전 바디 열림 확인
}
ALIASES = {
    "VER": "VERSION", "VERS": "VERSION", "ST": "GSTA", "SPD": "SPEED",
    "ERR": "GERR", "ERD": "GERD", "CLEAR": "CLR", "DRT": "CLR", "CAPDECAPLR": "LR",
}
FIXED_MOTIONS = {
    "HOME": (2, "home"), "DECAP": (3, "Decap"), "CAP": (4, "Cap"),
    "ORG": (7, "origin"), "UDECAP": (14, "udecap"), "UCAP": (15, "ucap"),
}
PHASE_LABELS = {
    2: "HOME", 3: "DECAP", 4: "CAP", 7: "ORG", 8: "R 상대 이동", 9: "R 절대 이동",
    10: "Z 상대 이동", 11: "Z 절대 이동", 12: "Y Forward", 13: "Y Back",
    14: "유닛 DECAP", 15: "유닛 CAP", 17: "바디 그리퍼", 18: "캡 그리퍼",
}


def csv(*values):
    return ",".join(str(int(value)) if isinstance(value, bool) else str(value) for value in values)


def parameter_text(value):
    return format(value, ".9g") if isinstance(value, float) else str(value)


def _lround(value):
    """C lround: .5는 0에서 먼 쪽."""
    return int(math.copysign(math.floor(abs(value) + 0.5), value))


def _scaled_text(pulse, per_unit, places):
    """F/W ZMm_AddValue/RTurn_AddValue: 소수 places 자리 반올림(정수 연산), 끝의 0 생략."""
    scale = 10 ** places
    scaled = pulse * scale
    fixed = (abs(scaled) + per_unit // 2) // per_unit
    sign = "-" if scaled < 0 and fixed else ""
    whole, frac = divmod(fixed, scale)
    text = f"{sign}{whole}"
    if frac:
        text += f".{frac:0{places}d}".rstrip("0")
    return text


def z_text(pulse):
    return _scaled_text(int(pulse), Z_PULSE_PER_MM, 3)


def r_turn_text(pulse):
    return _scaled_text(int(pulse), R_PULSE_PER_REV, 4)


def r_decap_text(pulse):
    """F/W RDecap_AddTurns: 가장 가까운 0.1바퀴, 항상 소수 한 자리(예: 2.5, -0.5, 3.0)."""
    tenth = R_PULSE_PER_REV // 10
    tenths = (abs(int(pulse)) + tenth // 2) // tenth
    sign = "-" if pulse < 0 and tenths else ""
    return f"{sign}{tenths // 10}.{tenths % 10}"


def unit_to_pulse(text, per_unit, limit=TMC429_RANGE):
    """F/W ZMm_ParamToPulse/RTurn_ParamToPulse: 숫자×단위 → 가장 가까운 pulse, ±8388607 밖이면 None."""
    value = float(text) * per_unit
    # F/W 18:57: 반올림한 pulse가 ±limit 이내면 통과(value가 ±(limit+0.5) 미만). NaN도 여기서 걸러진다.
    if not -(limit + 0.5) < value < limit + 0.5:
        return None
    return _lround(value)


def r_decap_to_pulse(text):
    """F/W RDecap_TurnsToPulse: 0.1바퀴 단위만, ±35바퀴 이내(F/W RDECAP_MAX_TURNS, CAP은 +1바퀴)."""
    tenths = float(text) * 10
    if not -1000 <= tenths <= 1000:
        return None
    rounded = _lround(tenths)
    if abs(tenths - rounded) > 0.01:
        return None
    if abs(rounded) > 350:
        return None
    return rounded * (R_PULSE_PER_REV // 10)


def offset_text(offset, value):
    """PGET/PL 응답 형식: Z 항목 mm, base+21 회전수(0.1), R 리미트·속도·가속도 바퀴(6자리), 나머지는 기존 값."""
    if offset in Z_MM_OFFSETS:
        return z_text(value)
    if offset == R_DECAP_OFFSET:
        return r_decap_text(value)
    if offset in R_TURN_WIRE_OFFSETS:
        return _scaled_text(int(value), R_PULSE_PER_REV, 6)
    return parameter_text(value)


@dataclass
class Motion:
    command: str
    phase: int
    deadline: float
    duration: float
    axis: str = ""
    target: int = 0
    paused_at: float | None = None


class SimulatedDevice:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.parameters = list(DEFAULT_PARAMETERS)
        self.saved = self.parameters.copy()
        self.position = {"Z": 0, "R": 0}
        self.targets = self.position.copy()
        self.capture = {}
        self.homed = False
        self.vial_present = True
        self.y_forward = True
        self.body_vial_detected = True
        self.body_closed = False
        self.cap_closed = False
        self.cap_held = False
        self.speed = 100
        self.error = "E0000"
        self.fault_detail = ""
        self.operation = 0
        self.result = 0
        self.motion = None
        self.lr_count = 0
        self.lr_limit = 0
        self.lr_phase = 0
        # F/W 2026-12-07: LR CT 무시 모드(CTIGN, 전원 켜면 꺼짐)와 CT 확인·미감지 횟수(GDC)
        self.ct_ignore = False
        self.ct_check = 0
        self.ct_miss = 0

    @property
    def busy(self):
        return self.motion is not None

    @property
    def paused(self):
        return self.busy and self.motion.paused_at is not None

    def inject_fault(self, code):
        if code not in FAULT_CASES:
            raise ValueError(code)
        if self.error != "E0000":
            return
        operation, step, condition = FAULT_CASES[code]
        steps = SEQUENCE_STEPS.get(code, {})
        motion = self.motion
        if motion and motion.command == "LR":
            half = "CAP" if self.lr_phase else "DECAP"
            unit_operation = f"U{half}"
            if unit_operation in steps:
                operation, step = f"LR/{half}", steps[unit_operation]
        elif motion:
            if motion.command in steps:
                operation, step = motion.command, steps[motion.command]
            elif motion.command == "MOVE" and (code == "E2800" or
                                               (code in Z_LIMIT_FAULTS and motion.axis == "Z")):
                mode = "R" if motion.phase in {8, 10} else "A"
                operation, step = f"MOVE {mode} {motion.axis}", 0
                if code == "E2800":
                    condition = f"{motion.axis} stop or target not confirmed"
        count = f" completed={self.lr_count}" if operation.startswith("LR/") else ""
        self.fault_detail = f"{operation} step={step}{count} - {condition}"
        self.error = code
        self._finish(4)
        self.lr_phase = 0
        self.capture.clear()

    def clear_fault(self):
        self.error = "E0000"
        self.fault_detail = ""

    def set_vial(self, present):
        self.vial_present = present
        if self.y_forward:
            self.body_vial_detected = present

    def _finish(self, result):
        self.motion = None
        self.result = result

    def _lr_ct_check(self):
        """F/W LR 절반 시작 CT 확인: 미감지면 무시 모드에서는 세고 진행, 아니면 E2820으로 정지."""
        self.ct_check += 1
        if self.vial_present:
            return True
        self.ct_miss += 1
        if self.ct_ignore:
            return True
        half = "CAP" if self.lr_phase else "DECAP"
        self.fault_detail = f"LR/{half} step=0 completed={self.lr_count} - CT vial not detected"
        self.error = "E2820"
        self._finish(4)
        self.lr_phase = 0
        return False

    def _start(self, command, phase, duration, axis="", target=0):
        self.operation = (self.operation + 1) & 0xFFFFFFFF
        self.result = 1
        self.motion = Motion(command, phase, self.clock() + duration, duration, axis, target)
        self.motion_from = dict(self.position)

    def _motion_end(self, motion):
        """이동이 끝났을 때의 Z/R 좌표(시험용 모델). 좌표가 바뀌지 않는 동작이면 None."""
        command, p = motion.command, self.parameters
        if command == "MOVE":
            return {**self.position, motion.axis: motion.target}
        if command == "HOME":
            return {"Z": 0, "R": 0}
        if command == "ORG":   # F/W ORG: HOME 상태에서만 Z=0 · R=0
            return {"Z": 0, "R": 0} if self.homed else None
        if command == "LR" or (command in {"CAP", "DECAP", "UCAP", "UDECAP"} and
                               (command.startswith("U") or (self.homed and self.vial_present))):
            decap = self.lr_phase == 0 if command == "LR" else command.endswith("DECAP")
            return {"Z": p[18], "R": p[21] if decap else 0}
        return None

    def _live_position(self, axis):
        """GPOS: 이동 중에는 시작~도착 좌표를 시간 비율로 이은 중간값을 돌려준다(3D 따라가기 확인용)."""
        motion = self.motion
        end = self._motion_end(motion) if motion else None
        if end is None:
            return self.position[axis]
        now = motion.paused_at if motion.paused_at is not None else self.clock()
        fraction = max(0.0, min(1.0, 1 - (motion.deadline - now) / motion.duration))
        start = self.motion_from[axis]
        return round(start + (end[axis] - start) * fraction)

    def _cap_action(self, decap):
        self.position.update(Z=self.parameters[18], R=self.parameters[21] if decap else 0)
        self.cap_held = decap
        self.cap_closed = decap

    def tick(self):
        motion = self.motion
        if not motion or self.paused or self.clock() < motion.deadline:
            return
        command = motion.command
        if command == "LR":
            self._cap_action(self.lr_phase == 0)
            self.motion_from = dict(self.position)
            if self.lr_phase == 1:
                self.lr_count += 1
                if self.lr_limit and self.lr_count >= self.lr_limit:
                    self._finish(2)
                    return
            self.lr_phase = 1 - self.lr_phase
            if not self._lr_ct_check():
                return
            motion.deadline = self.clock() + motion.duration
            return
        if command == "HOME":
            self.homed = True
            self.position.update(Z=0, R=0)
            self.y_forward = True
            self.body_vial_detected = self.vial_present
        elif command == "ORG" and self.homed:
            # F/W ORG: Z=0 · R=0 → Body 해제 → Y Forward (R=0은 F/W에 추가 예정, 2026-11-26)
            self.position.update(Z=0, R=0)
            self.body_closed = False
            self.y_forward = True
            self.body_vial_detected = self.vial_present
        elif command == "MOVE":
            self.position[motion.axis] = motion.target
        elif command == "READY":
            self.y_forward = motion.target == 0
            if self.y_forward:
                self.body_vial_detected = self.vial_present
        elif command == "BGRIP":
            self.body_closed = bool(motion.target)
        elif command == "CGRIP":
            self.cap_closed = bool(motion.target)
            if not self.cap_closed:
                self.cap_held = False
        elif command in {"CAP", "DECAP", "UCAP", "UDECAP"}:
            if command.startswith("U") or (self.homed and self.vial_present):
                self._cap_action(command.endswith("DECAP"))
        self._finish(2)

    def _state(self):
        phase = self.motion.phase if self.busy else 0
        return csv(self.busy, self.homed, self.error != "E0000", self.paused, phase,
                   not self.busy, self.error, self.operation, self.result)

    def _body_switches(self):
        """바디 그리퍼 Open/Close 센서. 바이알이 있는 채로 닫으면 끝까지 닫히지 않아 둘 다 꺼진다(잡음)."""
        if self.body_closed and self.vial_present:
            return 0, 0
        return int(not self.body_closed), int(self.body_closed)

    def _sensors(self):
        cap_switches = (0, 0) if self.cap_held else (int(not self.cap_closed), int(self.cap_closed))
        # 리밋은 1 = 감지(F/W 2026-11-20). Z=0은 High 아래라 평소 High/Low 모두 미감지.
        return csv(self.vial_present and self.y_forward, False, False,
                   self.y_forward, not self.y_forward, *cap_switches, *self._body_switches())

    def _progress(self):
        return csv(self.lr_count, self.lr_limit, self.lr_phase, self.paused, self.busy)

    def _in_range(self, axis, target):
        if axis == "R":
            # F/W와 같이 R축은 PL 리미트 없이 TMC429 좌표 범위만 허용한다.
            return -8388607 <= target <= 8388607
        limit, lower, upper = 7, 9, 10
        high = self.parameters[limit]
        low = -high
        if self.parameters[13]:
            low, high = max(low, self.parameters[lower]), min(high, self.parameters[upper])
        return low <= target <= high

    def _set_parameter(self, name, args):
        if len(args) != 2:
            return "INVALID"
        offset = int(args[0]) - PARAMETER_BASE
        if not 0 <= offset < len(self.parameters) or (name == "TEACH" and offset not in TEACH_AXES):
            return "INVALID"
        # F/W 2026-11-26: Z 항목은 mm(가장 가까운 pulse), base+21은 0.1바퀴 단위 회전수로 받는다.
        if offset in Z_MM_OFFSETS:
            value = unit_to_pulse(args[1], Z_PULSE_PER_MM, WIDE_RANGE if offset in WIDE_OFFSETS else TMC429_RANGE)
        elif offset == R_DECAP_OFFSET:
            value = r_decap_to_pulse(args[1])
        elif offset in R_TURN_WIRE_OFFSETS:
            value = unit_to_pulse(args[1], R_PULSE_PER_REV, WIDE_RANGE if offset in WIDE_OFFSETS else TMC429_RANGE)
            # F/W RPL_SetParameter와 같은 검사: 기본 리미트 0 이상, 가속도 0 초과, 음 < 양
            if value is not None and ((offset == 8 and value < 0) or (offset == 19 and value <= 0)
                                      or (offset == 11 and value >= self.parameters[12])
                                      or (offset == 12 and value <= self.parameters[11])):
                value = None
        elif offset == CAP_R_CURRENT_OFFSET:
            value = int(args[1]) if re.fullmatch(r"[+-]?\d+", args[1].strip()) else None
            if value is not None and not 10 <= value <= 100:
                value = None
        else:
            value = float(args[1]) if offset < 2 else int(args[1])
        if value is None or not math.isfinite(value):
            return "INVALID" if name == "TEACH" else INVALID_ARGUMENT
        axis = TEACH_AXES.get(offset)
        if axis and not self._in_range(axis, value):
            return "RANGE"
        self.parameters[offset] = value
        self.capture.clear()
        return "OK"

    def _query(self, name, args):
        # GPOS/RPOS 응답은 Z mm(3자리), R 바퀴(4자리). SAVE용 캡처는 pulse 그대로(F/W 2026-11-26).
        if name == "GPOS":
            if len(args) != 1 or args[0] not in self.position:
                return "INVALID"
            return csv(args[0], self._axis_text(args[0], self._live_position(args[0])))
        if name == "RPOS":
            axes = args or ["Z", "R"]
            if args and (len(args) != 1 or args[0] not in self.position):
                return "INVALID"
            self.capture.update((axis, self.position[axis]) for axis in axes)
            return csv(*(self._axis_text(axis, self.position[axis]) for axis in axes))
        if name == "PGET":
            if len(args) != 1:
                return "INVALID"
            index = int(args[0])
            offset = index - PARAMETER_BASE
            if not 0 <= offset < len(self.parameters):
                return "INVALID"
            return csv(index, offset_text(offset, self.parameters[offset]))
        if args:
            return "INVALID"
        if name == "VERSION":
            return "SIM 1.0"
        if name == "PCONFIG":
            return f"1,{PARAMETER_BASE}"
        if name == "GSTATE":
            return self._state()
        if name == "GSTA":
            # F/W 2026-12-03: [07] isGripBody = 바디 Open/Close 둘 다 꺼짐, [08] isVialDetect = Forward에서 마지막 CT
            return csv(self.busy, 1, self.homed, self.error != "E0000", self.error,
                       self.cap_held, self._body_switches() == (0, 0), self.body_vial_detected)
        if name == "GSENSOR":
            return self._sensors()
        if name == "GLR":
            return self._progress()
        if name == "GERR":
            return self.error
        if name == "GERD":
            return self.fault_detail or "No Error."
        if name == "SL":
            return f"STATE={self._state()};SENSOR={self._sensors()}"
        if name == "CD":
            return f"TARGET_Z={self.targets['Z']};TARGET_R={self.targets['R']};SPEED={self.speed};LR={self._progress()}"
        if name == "PL":
            return ";".join(csv(index, offset_text(index - PARAMETER_BASE, value))
                            for index, value in enumerate(self.parameters[:PL_LIST_COUNT], PARAMETER_BASE))
        return "UNSUPPORTED"

    @staticmethod
    def _axis_text(axis, pulse):
        return z_text(pulse) if axis == "Z" else r_turn_text(pulse)

    def _save(self, args):
        if args in ([], ["1"]):   # F/W 2026-12-01: 인자 없는 SAVE도 SAVE 1과 같은 전체 저장
            self.saved = self.parameters.copy()
            self.capture.clear()
            return "OK"
        if len(args) != 1 or args[0] not in SAVE_OFFSETS:
            return "INVALID"
        axis = args[0]
        if axis not in self.capture:
            return "NO_RPOS"
        target = self.capture[axis]
        if not self._in_range(axis, target):
            return "RANGE"
        offset = SAVE_OFFSETS[axis]
        self.parameters[offset] = self.saved[offset] = target
        del self.capture[axis]
        return "OK"

    def _move(self, args):
        if len(args) != 3 or args[0] not in {"A", "R"} or args[1] not in self.position:
            return "INVALID"
        mode, axis, value = args
        # F/W 2026-11-26: Z mm(×800), R 회전수(×230400) → 가장 가까운 pulse
        pulse = unit_to_pulse(value, Z_PULSE_PER_MM if axis == "Z" else R_PULSE_PER_REV)
        if pulse is None:
            return INVALID_ARGUMENT
        target = pulse + self.position[axis] if mode == "R" else pulse
        if not self._in_range(axis, target):
            return "RANGE"
        self.targets[axis] = pulse
        phase = (8 if axis == "R" else 10) + (mode == "A")
        self._start("MOVE", phase, 0.6, axis, target)
        return "OK"

    def _execute(self, name, args):
        if name == "STOP":
            if args:
                return "INVALID"
            if self.busy:
                self._finish(3)
            return "stop"
        if name in {"PAUSE", "RESUME"}:
            if args or not self.busy or self.motion.phase not in {3, 4, 16}:
                return "INVALID"
            if name == "PAUSE" and not self.paused:
                self.motion.paused_at = self.clock()
                return "pause"
            if name == "RESUME" and self.paused:
                self.motion.deadline += self.clock() - self.motion.paused_at
                self.motion.paused_at = None
                return "resume"
            return "INVALID"
        if name == "SPEED":
            if args:
                if len(args) != 1 or not 1 <= int(args[0]) <= 100:
                    return "INVALID"
                self.speed = int(args[0])
            return f"SPEED {self.speed}"
        if name in FIXED_MOTIONS or name in {"MOVE", "READY", "BGRIP", "CGRIP", "LR"}:
            if self.error != "E0000":
                return self.error
            if self.busy:
                return "BUSY"
            return self._motion_command(name, args)
        if name in {"CLR", "LOAD", "SAVE", "TEACH"} or (name == "PL" and args):
            if self.busy:
                return "BUSY"
            if name == "CLR" and not args:
                self.clear_fault()
                return ""
            if name == "LOAD" and not args:
                self.parameters = self.saved.copy()
                self.homed = False
                self.position.update(Z=0, R=0)
                self.capture.clear()
                return "OK HOME_REQUIRED"
            if name == "SAVE":
                return self._save(args)
            if name in {"TEACH", "PL"}:
                return self._set_parameter(name, args)
            return "INVALID"
        if name == "GDC":
            if args == ["0"]:
                self.ct_miss = self.ct_check = 0
            elif args:
                return "INVALID"
            return csv(self.ct_miss, self.ct_check, self.ct_ignore)
        if name == "CTIGN":
            if args:
                if args not in (["0"], ["1"]):
                    return "INVALID"
                self.ct_ignore = args == ["1"]
            return csv(self.ct_ignore)
        return self._query(name, args)

    def _motion_command(self, name, args):
        if name in FIXED_MOTIONS:
            if args:
                return "INVALID"
            phase, reply = FIXED_MOTIONS[name]
            if name == "HOME":
                self.capture.clear()
            self._start(name, phase, 1.3 if name in {"CAP", "DECAP"} else 0.7)
            return reply
        if name == "MOVE":
            return self._move(args)
        if name == "LR":
            limit = int(args[0]) if len(args) == 1 else 0
            if args and (len(args) != 1 or not 1 <= limit <= 1000000):
                return "INVALID"
            self.lr_count, self.lr_limit, self.lr_phase = 0, limit, 0
            self._start(name, 16, 0.65)
            self._lr_ct_check()
            return "LR"
        if len(args) != 1 or args[0] not in {"0", "1"}:
            return "INVALID"
        target = int(args[0])
        phase = {"READY": 12 + target, "BGRIP": 17, "CGRIP": 18}[name]
        self._start(name, phase, 0.5, target=target)
        return "OK"

    def command(self, line):
        self.tick()
        words = re.split(r"[ ,]+", line.strip().upper())
        name, *args = words
        if not re.fullmatch(r"[A-Z]+", name):
            return None
        try:
            reply = self._execute(ALIASES.get(name, name), args)
        except (ValueError, OverflowError):
            reply = "INVALID"
        return f"{name} {reply}".rstrip()
