"""Decapper wire values and read-only operation summaries."""
from dataclasses import dataclass
from datetime import datetime
import math
import re


SENSOR_NAMES = ("CT", "Z+(아래)", "Z−(HOME)", "Y Forward", "Y Back",
                "Cap Open", "Cap Close", "Body Open", "Body Close")
PHASE_NAMES = ("대기", "정지", "HOME", "DECAP", "CAP", "일시정지", "재개", "ORG",
               "R 상대 이동", "R 절대 이동", "Z 상대 이동", "Z 절대 이동",
               "Y Forward", "Y Back", "유닛 DECAP", "유닛 CAP", "Longrun",
               "Body 그리퍼", "Cap 그리퍼", "이상", "종료")
RESULT_NAMES = ("기록 없음", "접수 / 실행", "완료 응답", "중단", "오류")


@dataclass
class DeviceState:
    busy: bool
    homed: bool
    error: bool
    paused: bool = False
    phase: int = 0
    idle: bool = True
    error_code: str = "E0000"
    operation: int = 0
    result: int = 0
    has_operation: bool = False


@dataclass
class LongrunRecord:
    started: datetime
    limit: int
    count: int | None
    elapsed: float
    result: str
    error_code: str


def fields(text):
    return [value.strip() for value in text.rstrip(",").split(",")]


def state_fields(text):
    values = fields(text)
    if len(values) not in {7, 9} or any(values[i] not in {"0", "1"} for i in (0, 1, 2, 3, 5)):
        raise ValueError
    phase = int(values[4])
    if not re.fullmatch(r"E\d{4,}", values[6]) or not 0 <= phase <= 10000:
        raise ValueError
    operation, result = map(int, values[7:]) if len(values) == 9 else (0, 0)
    if not 0 <= operation <= 0xFFFFFFFF or not 0 <= result <= 4:
        raise ValueError
    return DeviceState(*(values[i] == "1" for i in range(4)), phase=phase,
                       idle=values[5] == "1", error_code=values[6],
                       operation=operation, result=result, has_operation=len(values) == 9)


def sensor_fields(text):
    values = fields(text)
    if len(values) != len(SENSOR_NAMES) or any(value not in {"0", "1"} for value in values):
        raise ValueError
    return tuple(map(int, values))


def longrun_fields(text):
    values = fields(text)
    if len(values) != 5 or any(value not in {"0", "1"} for value in values[2:]):
        raise ValueError
    count, limit, phase, paused, busy = map(int, values)
    if not 0 <= count <= 0xFFFFFFFF or not 0 <= limit <= 1000000 or (limit and count > limit):
        raise ValueError
    return count, limit, phase, paused, busy


def parameter_value(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError
    return value


# F/W 2026-11-26: Z는 mm, R 위치는 회전수(바퀴)로 주고받고 장비 안에서만 pulse로 바꾼다.
Z_PULSE_PER_MM = 800          # F/W CDecap.h Z_PULSE_PER_MM
R_PULSE_PER_REV = 230400      # F/W CDecap.h R_PULSE_PER_REV
R_DECAP_STEP_PULSE = R_PULSE_PER_REV // 10   # PL/TEACH base+21은 0.1바퀴 단위만 허용
TMC429_RANGE = 8388607        # TMC429 24비트 좌표 한계(pulse)
AXIS_DECIMALS = {"Z": 3, "R": 4}   # GPOS/RPOS 응답 소수 자릿수(Z mm, R 바퀴)
AXIS_UNITS = {"Z": "mm", "R": "바퀴"}
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")


def lround(value):
    """C lround와 같이 .5는 0에서 먼 쪽으로 반올림한다(F/W pulse 변환과 같은 규칙)."""
    return int(math.copysign(math.floor(abs(value) + 0.5), value))


def axis_pulse(axis, value):
    """Z mm / R 바퀴 값을 F/W가 쓰는 가장 가까운 pulse로 바꾼다."""
    return lround(value * (Z_PULSE_PER_MM if axis == "Z" else R_PULSE_PER_REV))


def number_text(value, places=6):
    """지수 표기 없이 소수 places 자리까지, 끝의 0은 생략한다. 예) 32.500 → 32.5, -0.0 → 0"""
    text = f"{value:.{places}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"-0", ""} else text


def axis_text(axis, value):
    """Z mm(최대 3자리) / R 바퀴(최대 4자리) 표시 문자열."""
    return number_text(value, AXIS_DECIMALS[axis])


def axis_value_text(axis, value):
    """단위를 붙인 표시: '12.5 mm', '-0.0139바퀴'."""
    unit = AXIS_UNITS[axis]
    return f"{axis_text(axis, value)}{' ' if unit == 'mm' else ''}{unit}"


def pulse_value_text(axis, pulse):
    """F/W가 내부 pulse로 보내는 값(CD TARGET, 폴트 상세)을 Z mm / R 바퀴로 표시한다."""
    return axis_value_text(axis, pulse / (Z_PULSE_PER_MM if axis == "Z" else R_PULSE_PER_REV))


def decimal_input(text):
    """사용자 입력(부호·소수 허용, 지수 표기 불가)을 (float 값, 명령에 넣을 문자열)로 바꾼다. 잘못되면 None."""
    text = text.strip()
    if not _DECIMAL.fullmatch(text):
        return None
    sign = "-" if text.startswith("-") else ""
    digits = text.lstrip("+-")
    whole, _, fraction = digits.partition(".")
    whole = whole.lstrip("0") or "0"
    fraction = fraction.rstrip("0")
    wire = whole + (f".{fraction}" if fraction else "")
    if wire == "0":
        sign = ""
    value = float(sign + wire)
    return (value, sign + wire) if math.isfinite(value) else None


def snapshot(name, text):
    if name == "PL":
        result = {}
        for pair in text.split(";"):
            index, value = fields(pair)
            index = int(index)
            if not 1 <= index <= 4096 or index in result:
                raise ValueError
            result[index] = parameter_value(value)
        return result
    items = [entry.split("=", 1) for entry in text.split(";")]
    if any(len(entry) != 2 for entry in items):
        raise ValueError
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    if name == "SL" and result.keys() == {"STATE", "SENSOR"}:
        return {"STATE": state_fields(result["STATE"]), "SENSOR": sensor_fields(result["SENSOR"])}
    if name == "CD" and result.keys() == {"TARGET_Z", "TARGET_R", "SPEED", "LR"}:
        speed = int(result["SPEED"])
        if not 1 <= speed <= 100:
            raise ValueError
        return {"TARGET_Z": int(result["TARGET_Z"]), "TARGET_R": int(result["TARGET_R"]),
                "SPEED": speed, "LR": longrun_fields(result["LR"])}
    raise ValueError
