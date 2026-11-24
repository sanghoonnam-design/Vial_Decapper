"""연결된 장비 한 대의 상태를 3D 화면 자세로 바꾼다(읽기 전용, 명령을 보내지 않는다).

입력은 세션이 이미 받은 값뿐이다.
- Z/R: 자동 조회 GPOS(동작 중에도 읽힘)
- Y·그리퍼·Z 리미트: GSENSOR(F/W 2026-11-20부터 모든 비트 1 = 감지)
- 캡 보유·바이알 유무: GSTA 6·7번째 값(isGripCap, isGripBody = Forward에서 확인한 CT)
"""
from dataclasses import dataclass

R_PULSE_PER_REV = 230400  # F/W CDecap.h R_PULSE_PER_REV
Z_SIDE_OFFSET = 17        # PCONFIG base + 17 = Z 캡 옆 위치(3D에서 캡에 닿는 높이)

# 화면용 그리퍼 개폐 정도(0 = 열림, 1 = 닫힘). 두 센서가 모두 꺼져 있으면 물체를 잡고 있거나 이동 중이다.
GRIP_BETWEEN = 0.7


@dataclass(frozen=True)
class ModelPose:
    carriage: float | None = None     # 0 = Y Back(스핀들 아래), 1 = Y Forward
    z: float | None = None            # 0 = 원점, 1 = 캡 옆 위치
    r_degrees: float | None = None    # 누적 각도(여러 바퀴를 그대로 둔다)
    cap_grip: float | None = None
    body_grip: float | None = None
    vial_present: bool = False
    cap_held: bool = False
    vial_sensor: bool = False
    z_upper_limit: bool = False
    z_lower_limit: bool = False


def _grip(open_bit, close_bit):
    if close_bit and not open_bit:
        return 1.0
    if open_bit and not close_bit:
        return 0.0
    return GRIP_BETWEEN if not (open_bit or close_bit) else None


def z_fraction(pulse, side_pulse):
    """원점(0)~캡 옆 위치(1) 비율. 캡 옆 위치를 모르면 None."""
    if pulse is None or not side_pulse:
        return None
    return pulse / side_pulse


def pose_from_session(session):
    """세션의 최근 값으로 자세를 만든다. 오래됐거나 모르는 값은 None(화면은 직전 값을 유지)."""
    sensors = session.fresh_sensors
    grip = session.fresh_grip
    cap_held = bool(grip and grip[0])
    vial = bool(grip[1]) if grip is not None else bool(sensors and sensors[0])
    carriage = cap_grip = body_grip = None
    upper = lower = ct = False
    if sensors is not None:
        ct, upper, lower, forward, back = (bool(bit) for bit in sensors[:5])
        carriage = 1.0 if forward and not back else 0.0 if back and not forward else 0.5
        cap_grip = _grip(*sensors[5:7])
        body_grip = _grip(*sensors[7:9])
    z_pulse = session.live_position("Z")
    r_pulse = session.live_position("R")
    side = None
    if session.parameter_base is not None:
        side = session.parameters.get(session.parameter_base + Z_SIDE_OFFSET)
    return ModelPose(
        carriage=carriage,
        z=z_fraction(z_pulse, side),
        r_degrees=None if r_pulse is None else r_pulse * 360 / R_PULSE_PER_REV,
        cap_grip=cap_grip, body_grip=body_grip,
        vial_present=vial, cap_held=cap_held, vial_sensor=ct,
        z_upper_limit=upper, z_lower_limit=lower,
    )
