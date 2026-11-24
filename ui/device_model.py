"""Approximate, unitless geometry traced from the two supplied equipment views.

Y is vertical; the head projects toward negative Z. These are display dimensions,
not manufacturing dimensions or machine travel limits.
하단 홀더·바이알·캡·바디 그리퍼 배치는 Renode 가상 장비(vial-decapper/simulator)의 3D와 같다.

강체 간섭 모델: 모든 부품은 세로축(Y) 기준 상자(Y축 둘레로만 회전) 또는 세로 원기둥이다.
그래서 위아래 겹침 + 바닥 평면(XZ)의 도형 겹침으로 부품끼리 뚫고 지나가는지 정확히 판정할 수 있다.
"""

from dataclasses import dataclass, replace
from math import cos, hypot, radians, sin, tau

HEAD_TRAVEL = 20          # z_position 1(캡 옆 위치)에서 캡 그리퍼가 바이알 위 캡에 닿는 거리
BODY_GRIP_ON_VIAL = 0.76  # 바디 집게 패드 안쪽 면이 바이알 몸통(반지름 10)에 닿는 개폐 위치
CAP_FINGER_OPEN, CAP_FINGER_STROKE = 19, 7   # 캡 그리퍼 손가락 위치 = 19 - 7 × 개폐(0 열림 ~ 1 닫힘)
LIVE_ON, LIVE_OFF = '#58dbc5', '#a07644'
CONTACT_COLOR = '#e0524d'
CONTACT_EPS = 0.25        # 이보다 얕게 닿은 면 접촉은 간섭으로 보지 않는다

# 강체 묶음. 고정부끼리는 움직이지 않으므로 검사하지 않는다.
FIXED_GROUPS = {"base", "z_guide", "body_arm"}
GROUP_NAMES = {
    "base": "고정 프레임", "z_guide": "Z 가이드", "body_arm": "바디 그리퍼 팔",
    "carriage": "Y축 홀더", "vial": "바이알", "vial_neck": "바이알 목", "cap": "바이알 위 캡",
    "held_cap": "잡은 캡", "body_jaw": "바디 집게",
    "head": "Z 헤드", "rotor": "R 스핀들·캡 그리퍼",
}
# 설계상 맞물리는 짝(가이드 위를 타는 블록, 헤드에 끼운 스핀들, 팔 속을 미는 집게, 잡는 면).
ALLOWED_CONTACTS = {
    frozenset(pair) for pair in (
        ("head", "z_guide"), ("head", "rotor"), ("body_jaw", "body_arm"),
        ("carriage", "vial"), ("vial", "cap"), ("cap", "rotor"),
        ("vial", "vial_neck"), ("held_cap", "rotor"),
    )
}
# 잡은 캡과 바이알 목은 중심이 맞을 때만(나사 체결) 겹칠 수 있다. 어긋나면 충돌이다.
THREAD_PAIR = frozenset(("held_cap", "vial_neck"))
THREAD_ALIGN = 1.0


@dataclass(frozen=True)
class Part:
    name: str
    group: str
    kind: str          # "box" | "cyl"
    center: tuple      # (x, y, z)
    size: tuple        # box: (w, h, d) / cyl: (radius, height)
    color: str
    angle: float = 0.0  # Y축 둘레 회전(도)
    segments: int = 20

    def y_range(self):
        half = self.size[1] / 2
        return self.center[1] - half, self.center[1] + half

    def footprint(self):
        """바닥 평면(XZ) 외접 사각형(빠른 제외용)."""
        x, _, z = self.center
        if self.kind == "cyl":
            r = self.size[0]
            return x - r, x + r, z - r, z + r
        corners = self.corners()
        xs = [c[0] for c in corners]
        zs = [c[1] for c in corners]
        return min(xs), max(xs), min(zs), max(zs)

    def corners(self):
        x, _, z = self.center
        w, _, d = self.size
        a = radians(self.angle)
        c, s = cos(a), sin(a)
        return [(x + dx * c - dz * s, z + dx * s + dz * c)
                for dx, dz in ((-w/2, -d/2), (w/2, -d/2), (w/2, d/2), (-w/2, d/2))]


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def _rotate_about(part, pivot_x, pivot_z, degrees):
    a = radians(degrees)
    c, s = cos(a), sin(a)
    x, y, z = part.center
    dx, dz = x - pivot_x, z - pivot_z
    return replace(part, center=(pivot_x + dx * c - dz * s, y, pivot_z + dx * s + dz * c),
                   angle=part.angle + degrees)


def _translate(part, dx=0.0, dy=0.0, dz=0.0):
    x, y, z = part.center
    return replace(part, center=(x + dx, y + dy, z + dz))


def build_device_parts(carriage_position=0.0, *, z_position=0.0, rotation_degrees=0.0,
                       cap_gripper_position=0.0, body_gripper_position=0.0,
                       vial_present=False, cap_held=False, vial_sensor=False,
                       z_upper_limit=False, z_lower_limit=False):
    """자세에 맞춘 강체 부품 목록.

    carriage_position: 0 = Y Back(스핀들 아래 작업 위치), 1 = Y Forward(투입 위치)
    z_position: 0 = 원점, 1 = 캡 옆 위치 / 그리퍼 위치: 0 = 열림, 1 = 닫힘
    """
    parts = []

    def box(group, name, center, size, color):
        parts.append(Part(name, group, "box", center, size, color))

    def cylinder(group, name, center, radius, height, color):
        parts.append(Part(name, group, "cyl", center, (radius, height), color))

    silver, dark, steel, gold = '#b8c4ce', '#353e48', '#738592', '#d9ad38'
    # Base, feet, rear upright and paired linear guides.
    box("base", "베이스 판", (0, 8, -25), (150, 16, 230), silver)
    for x in (-58, 58):
        for z in (-68, 68):
            box("base", "받침", (x, -3, z), (24, 8, 24), dark)
    # 바이알 감지 센서(CT, EX-24A): 베이스 맨 앞 끝 기둥에서 투입 위치의 바이알을 뒤쪽으로 본다.
    # 참고 도면처럼 Y Forward에서도 홀더와 간격이 남도록 홀더 이동 경로 밖(앞)에 둔다.
    box("base", "CT 센서 받침", (0, 20, -133), (28, 8, 14), silver)
    box("base", "CT 센서 기둥", (0, 86, -134), (12, 128, 10), dark)
    box("base", "CT 센서", (0, 143, -127), (8, 10, 4), LIVE_ON if vial_sensor else '#e5a343')
    # Fore/aft rails remain fixed to the base.
    for x in (-23, 23):
        box("base", "Y 레일", (x, 20, -35), (7, 8, 174), steel)
    box("base", "세로 기둥", (0, 138, 54), (84, 246, 18), silver)
    box("base", "세로 기둥 판", (0, 125, 40), (44, 214, 14), dark)
    for x in (-30, 30):
        box("z_guide", "Z 레일", (x, 131, 32), (8, 226, 9), steel)
        for y in range(35, 240, 32):
            box("z_guide", "Z 레일 볼트", (x, y, 26), (4, 4, 3), dark)
    cylinder("z_guide", "Z 볼스크루", (0, 133, 26), 4, 224, gold)
    # Z 상한(HOME)·하한 리미트 센서: 헤드(판 뒷면 z 31, 블록 ±41)가 지나가는 길 바깥, 기둥 앞 왼쪽. 감지되면 청록색.
    box("base", "Z 상한 센서", (-46, 224, 37), (6, 10, 8), LIVE_ON if z_upper_limit else LIVE_OFF)
    box("base", "Z 하한 센서", (-46, 162, 37), (6, 10, 8), LIVE_ON if z_lower_limit else LIVE_OFF)

    vial_seat_top = 132
    vial_radius, vial_height = 10, 20
    vial_center = vial_seat_top + vial_height / 2
    vial_top = vial_seat_top + vial_height
    cap_height = 7
    cap_center = vial_top + cap_height / 2

    def screw_cap(group, center):
        x, y, z = center
        cylinder(group, "캡", center, vial_radius + 1.5, cap_height, '#a4e9dc')
        cylinder(group, "캡 윗면", (x, y + cap_height / 2 + 0.5, z), vial_radius - 1, 1, '#7fcfc2')
        # 표시선: 캡을 돌리는 R 회전이 보이게 한다.
        box(group, "캡 표시선", (x, y, z - vial_radius - 1.5), (3, 5, 2), '#2f7f74')

    # The lower holder carries only the seat and vial; Y Back (0) puts it under the spindle.
    carriage = _clamp(carriage_position)
    holder_z = -37 - 65 * carriage
    box("carriage", "홀더 받침", (0, 29, holder_z), (58, 10, 42), silver)
    box("carriage", "홀더 몸통", (0, 76, holder_z), (40, 84, 34), dark)
    box("carriage", "홀더 윗판", (0, 122, holder_z), (48, 8, 42), silver)
    cylinder("carriage", "바이알 자리", (0, vial_seat_top - 3, holder_z), 14, 6, dark)
    if vial_present:
        cylinder("vial", "바이알", (0, vial_center, holder_z), vial_radius, vial_height, '#6fddd1')
        # 라벨은 바디 집게 패드보다 아래(몸통 아랫부분)에 둔다.
        cylinder("vial", "바이알 라벨", (0, vial_center - 6, holder_z), vial_radius + 0.3, 4, '#dbe7e9')
        if not cap_held:
            screw_cap("cap", (0, cap_center, holder_z))
        else:
            # 캡을 연 바이알은 나사산 목이 드러난다.
            cylinder("vial_neck", "바이알 목", (0, vial_top + 2, holder_z), vial_radius - 1.5, 4, '#c8f1ea')

    # Body gripper (Renode 3D 기준): 기둥에 고정된 양쪽 팔이 스핀들 아래 작업 위치(Y Back)까지 뻗어
    # 바이알 몸통을 좌우에서 집는다. 홀더와 함께 움직이지 않는다.
    grip_z = -37
    for side in (-1, 1):
        box("body_arm", "바디 그리퍼 고정대", (side * 46, 130, 54), (8, 20, 18), dark)
        box("body_arm", "바디 그리퍼 팔", (side * 46, 130, 10), (8, 8, 88), silver)
        box("body_arm", "바디 그리퍼 실린더", (side * 33, 136, grip_z), (22, 14, 16), dark)

    def body_jaws(position):
        jaw_width = 8.5
        jaw_center = vial_radius + jaw_width / 2 + 6.25 * (BODY_GRIP_ON_VIAL - position)
        jaws = []
        for side in (-1, 1):
            # 집게 아랫단은 바이알 자리(윗면 132)보다 위.
            jaws.append(Part("바디 집게", "body_jaw", "box", (side * (jaw_center + 3), vial_center - 3, grip_z),
                             (7, 13, 18), steel))
            jaws.append(Part("바디 집게 패드", "body_jaw", "box", (side * jaw_center, vial_center + 1, grip_z),
                             (jaw_width, 7, 13), gold))
        return jaws

    # 공압 집게는 닫히다가 바이알에 처음 닿는 곳에서 멈춘다(바이알이 어디 있든 같은 규칙).
    vial_parts = [part for part in parts if part.group == "vial"]
    parts.extend(body_jaws(_contact_limit(body_jaws, vial_parts, _clamp(body_gripper_position))))

    # Moving carriage and the projecting head support.
    # 헤드 판들은 Z 가이드 블록 뒷면(z 31)까지만 온다. 그 뒤는 Z 레일과 세로 기둥.
    box("head", "Z 헤드 블록", (0, 192, 24), (82, 70, 14), silver)
    box("head", "헤드 받침", (0, 208, -5), (76, 14, 75), silver)
    box("head", "헤드 판", (0, 249, -19), (100, 10, 100), '#396c9e')
    box("head", "헤드 윗판", (0, 257, -19), (100, 9, 100), silver)
    for x in (-41, 41):
        box("head", "헤드 옆판", (x, 283, -16), (10, 48, 94), silver)
    # The motor and mounting plates travel with the head.
    cylinder("head", "R 모터", (0, 275, -37), 35, 26, steel)
    cylinder("head", "R 모터 판", (0, 292, -37), 31, 8, silver)
    cylinder("head", "R 모터 캡", (0, 298, -37), 20, 7, dark)
    for x in (-15, 15):
        box("head", "캡 그리퍼 밸브", (x, 307, -37), (11, 20, 27), silver)
        box("head", "밸브 커넥터", (x, 315, -37), (7, 7, 15), dark)
    # Z 모터는 세로 기둥(z 45부터) 앞에서 함께 오르내린다.
    box("head", "Z 모터", (0, 306, 26), (38, 76, 36), dark)
    box("head", "Z 모터 판", (0, 268, 26), (44, 8, 36), silver)
    for x in (-12, -4, 4, 12):
        box("head", "Z 모터 핀", (x, 309, 8), (2, 63, 2), steel)

    # The spindle turns the chuck and its four cap fingers around the same axis.
    spindle_z = -37
    rotor_start = len(parts)
    cylinder("rotor", "스핀들", (0, 229, spindle_z), 18, 33, steel)
    cylinder("rotor", "척", (0, 207, spindle_z), 15, 12, gold)
    cylinder("rotor", "척 아래", (0, 195, spindle_z), 17, 12, dark)
    # 표시선: 손가락이 겹쳐 보여도 회전이 보이게 한다.
    box("rotor", "스핀들 표시선", (0, 207, spindle_z - 16), (7, 10, 3), '#6edff1')
    def cap_fingers(position):
        """스핀들 기준(회전·Z 이동 전) 좌표의 손가락 4개."""
        finger_x = CAP_FINGER_OPEN - CAP_FINGER_STROKE * position
        fingers = []
        for x_sign in (-1, 1):
            for depth in (-9, 9):
                fingers.append(Part("캡 그리퍼 손가락", "rotor", "box",
                                    (x_sign * finger_x, 184, spindle_z + depth), (5, 18, 6), silver))
                # 패드는 잡은 캡 높이(172~179) 안에 있다. 캡 아래로 내려오면 캡을 놓을 때 바이알을 파고든다.
                fingers.append(Part("캡 그리퍼 패드", "rotor", "box",
                                    (x_sign * (finger_x - 1), 175.5, spindle_z + depth), (7, 7, 9), gold))
        return fingers

    # 캡 그리퍼도 공압: 잡은 캡이나, 내려와서 만난 바이알 위 캡에 처음 닿는 곳에서 멈춘다.
    # 스핀들 기준 좌표로 바꿔 계산한다(Z 이동을 되돌리고 R 회전을 거꾸로).
    lift = HEAD_TRAVEL * _clamp(z_position)
    caps = [_rotate_about(_translate(part, dy=lift), 0, spindle_z, -(rotation_degrees % 360))
            for part in parts if part.group == "cap" and part.kind == "cyl"]
    if cap_held:
        caps.append(Part("캡", "cap", "cyl", (0, cap_center + HEAD_TRAVEL, spindle_z), (vial_radius + 1.5, cap_height), ""))
    parts.extend(cap_fingers(_contact_limit(cap_fingers, caps, _clamp(cap_gripper_position))))
    # 잡은 캡은 헤드와 스핀들의 일부: Z로 오르내리고 R로 돈다.
    if cap_held:
        screw_cap("held_cap", (0, cap_center + HEAD_TRAVEL, spindle_z))
    degrees = rotation_degrees % 360
    if degrees:
        parts[rotor_start:] = [_rotate_about(part, 0, spindle_z, degrees) for part in parts[rotor_start:]]

    # z_position 1(캡 옆 위치)에서 캡 그리퍼가 바이알 위 캡 높이에 온다.
    head_offset = -HEAD_TRAVEL * _clamp(z_position)
    if head_offset:
        start = next(i for i, part in enumerate(parts) if part.group == "head")
        parts[start:] = [_translate(part, dy=head_offset) for part in parts[start:]]

    # 옆의 Z 구동부와 베이스 구동부(측면 참고 도면). Z 헤드 블록(±41)이 지나가는 길 바깥에 둔다.
    box("base", "Z 구동부", (60, 180, 40), (32, 55, 36), dark)
    box("base", "Z 구동부 판", (60, 212, 40), (36, 9, 40), silver)
    cylinder("base", "Z 구동 축", (60, 231, 40), 8, 28, steel)
    box("base", "Y 실린더 구동부", (51, 32, 60), (36, 32, 49), dark)
    box("base", "Y 실린더 판", (51, 32, 32), (40, 36, 7), silver)
    return parts


def _contact_limit(make_parts, obstacles, requested, steps=12):
    """공압 그리퍼: 열림(0)에서 requested까지 닫다가 obstacles에 처음 닿는 개폐 위치.

    열린 상태에서 이미 겹치면(축 이동으로 생긴 간섭) 그리퍼는 그대로 requested를 쓴다.
    """
    def touches(position):
        return any(parts_intersect(a, b) for a in make_parts(position) for b in obstacles)
    if requested <= 0 or not obstacles or not touches(requested) or touches(0):
        return requested
    # 닿는 위치는 요청값과 무관하게 0~1 구간에서 구한다(같은 물체면 늘 같은 곳에서 멈춘다).
    low, high = 0.0, 1.0
    for _ in range(steps):
        middle = (low + high) / 2
        if touches(middle):
            high = middle
        else:
            low = middle
    return min(low, requested)


# ----- 간섭 판정 -----
def _y_overlap(a, b):
    a0, a1 = a.y_range()
    b0, b1 = b.y_range()
    return min(a1, b1) - max(a0, b0)


def _box_axes(corners):
    (x0, z0), (x1, z1), _, (x3, z3) = corners
    return [(x1 - x0, z1 - z0), (x3 - x0, z3 - z0)]


def _projection_overlap(axis, first, second):
    length = hypot(*axis) or 1.0
    ux, uz = axis[0] / length, axis[1] / length
    a = [x * ux + z * uz for x, z in first]
    b = [x * ux + z * uz for x, z in second]
    return min(max(a), max(b)) - max(min(a), min(b))


def _plan_overlap(a, b):
    """바닥 평면에서 두 도형이 겹치는 깊이(양수면 겹침)."""
    if a.kind == "cyl" and b.kind == "cyl":
        return a.size[0] + b.size[0] - hypot(a.center[0] - b.center[0], a.center[2] - b.center[2])
    if a.kind == "cyl":
        a, b = b, a
    if b.kind == "cyl":   # a: 상자, b: 원기둥
        x, _, z = a.center
        angle = radians(-a.angle)
        dx, dz = b.center[0] - x, b.center[2] - z
        lx, lz = dx * cos(angle) - dz * sin(angle), dx * sin(angle) + dz * cos(angle)
        hw, hd = a.size[0] / 2, a.size[2] / 2
        cx, cz = max(-hw, min(hw, lx)), max(-hd, min(hd, lz))
        if (cx, cz) == (lx, lz):   # 원 중심이 상자 안
            return b.size[0] + min(hw - abs(lx), hd - abs(lz))
        return b.size[0] - hypot(lx - cx, lz - cz)
    ca, cb = a.corners(), b.corners()
    return min(_projection_overlap(axis, ca, cb) for axis in _box_axes(ca) + _box_axes(cb))


def parts_intersect(a, b, eps=CONTACT_EPS):
    if _y_overlap(a, b) <= eps:
        return False
    ax0, ax1, az0, az1 = a.footprint()
    bx0, bx1, bz0, bz1 = b.footprint()
    if min(ax1, bx1) - max(ax0, bx0) <= eps or min(az1, bz1) - max(az0, bz0) <= eps:
        return False
    return _plan_overlap(a, b) > eps


def find_interference(parts):
    """설계상 맞물림이 아닌데 서로 파고든 부품 짝 목록 [(부품 A, 부품 B)]."""
    moving = [part for part in parts if part.group not in FIXED_GROUPS]
    hits = []
    for i, a in enumerate(moving):
        for b in moving[i + 1:] + [part for part in parts if part.group in FIXED_GROUPS]:
            pair = frozenset((a.group, b.group))
            if a.group == b.group or pair in ALLOWED_CONTACTS:
                continue
            if (pair == THREAD_PAIR and a.kind == b.kind == "cyl" and
                    hypot(a.center[0] - b.center[0], a.center[2] - b.center[2]) < THREAD_ALIGN):
                continue
            if parts_intersect(a, b):
                hits.append((a, b))
    return hits


def describe_interference(hits):
    """사람이 읽는 간섭 설명(중복 묶음 제거)."""
    seen = []
    for a, b in hits:
        text = f"{a.name} ↔ {b.name}"
        if text not in seen:
            seen.append(text)
    return " · ".join(seen)


# ----- 화면용 면(mesh) -----
def parts_to_faces(parts, highlight=()):
    faces = []
    highlight = {id(part) for part in highlight}
    for part in parts:
        color = CONTACT_COLOR if id(part) in highlight else part.color
        x, y, z = part.center
        a = radians(part.angle)
        c, s = cos(a), sin(a)
        if part.kind == "box":
            w, h, d = (v / 2 for v in part.size)
            vertices = [(x + dx * c - dz * s, y + b * h, z + dx * s + dz * c)
                        for dx, b, dz in ((-w, -1, -d), (w, -1, -d), (w, 1, -d), (-w, 1, -d),
                                          (-w, -1, d), (w, -1, d), (w, 1, d), (-w, 1, d))]
            for indices in ((0,3,2,1),(4,5,6,7),(0,1,5,4),(3,7,6,2),(0,4,7,3),(1,2,6,5)):
                faces.append((tuple(vertices[i] for i in indices), color))
        else:
            radius, height = part.size
            n = part.segments
            rings = [[(x + radius*cos(tau*i/n + a), y + offset, z + radius*sin(tau*i/n + a))
                      for i in range(n)] for offset in (-height/2, height/2)]
            faces.append((tuple(reversed(rings[0])), color))
            faces.append((tuple(rings[1]), color))
            for i in range(n):
                j = (i+1) % n
                faces.append(((rings[0][i], rings[0][j], rings[1][j], rings[1][i]), color))
    return faces


def build_device_mesh(carriage_position=0.0, **pose):
    """Build the display mesh from the carriage, head, gripper and sensor states."""
    return parts_to_faces(build_device_parts(carriage_position, **pose))
