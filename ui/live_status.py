"""상태 조회 탭(2026-12-03 사용자 요청): 자동 조회로 받은 최근 값을 뜻과 함께 표 행으로 만든다.

원시 응답(예: GSTA 0,1,1,0,E0000,0,1)은 숫자만 와서 알아보기 어려우므로, 각 필드를
'이름 · 뜻 | 값 · 해석 | 출처 · 몇 초 전' 한 줄로 풀어 쓴다. 표 행 수와 순서는 항상 같다
(값이 없으면 '--'), 그래서 표는 처음 한 번 만들고 글자만 바꾼다.
"""
from ui.device_telemetry import axis_value_text

STALE_SECONDS = 3   # 이보다 오래된 값은 흐리게(갱신 안 됨) 보인다

# GSTA: busy,enable,homed,error,error_code,isGripCap,isGripBody,isVialDetect (F/W 2026-12-03, 8필드)
# 이전 F/W(7필드)는 [07]이 바이알 감지(지금의 isVialDetect)이고 바디 보유 값은 없다.
GSTA_FIELDS = (
    ("Busy", "장비가 동작 중인지", "동작 중", "대기 (완료·정지·오류로 끝남)"),
    ("Enable", "모터 구동 허용", "허용", "꺼짐"),
    ("Homed", "HOME(원점 찾기) 완료 여부", "완료", "HOME 필요"),
    ("Error", "오류 상태", "오류", "정상"),
    ("Error code", "오류 번호 (E0000 = 없음)", None, None),
    ("isGripCap", "캡을 잡고 있는지", "캡 잡음", "캡 없음"),             # 캡 열림·닫힘 센서 둘 다 꺼짐
    ("isGripBody", "바디(바이알)를 잡고 있는지", "바디 잡음", "안 잡음"),   # 바디 열림·닫힘 센서 둘 다 꺼짐
    ("isVialDetect", "바이알 있음 (Forward 마지막 CT)", "있음", "없음"),
)


def _gsta_index(name, count):
    """응답 필드 수에 따라 각 항목이 몇 번째 값인지(없으면 None)."""
    if count == 7:   # 이전 F/W: ...,isGripCap,바이알 감지
        return {"isGripBody": None, "isVialDetect": 6}.get(name, [f[0] for f in GSTA_FIELDS].index(name))
    index = [f[0] for f in GSTA_FIELDS].index(name)
    return index if index < count else None
# GSENSOR: F/W 2026-11-20부터 리밋도 1 = 감지. 그리퍼 열림/닫힘 센서도 1 = 감지.
SENSOR_FIELDS = (
    ("CT", "바이알(CT) 감지 센서", "감지", "없음"),
    ("Z+ (아래)", "Z 아래쪽 끝 리밋", "닿음 (아래 끝)", "안 닿음"),
    ("Z− (HOME)", "Z 위쪽 HOME 리밋", "닿음 (HOME 위치)", "안 닿음"),
    ("Y Forward", "Y 앞쪽 도착 센서", "도착", "아님"),
    ("Y Back", "Y 뒤쪽 도착 센서", "도착", "아님"),
    ("Cap Open", "캡 그리퍼 열림 끝 센서", "감지", "꺼짐"),
    ("Cap Close", "캡 그리퍼 닫힘 끝 센서", "감지", "꺼짐"),
    ("Body Open", "바디 그리퍼 열림 끝 센서", "감지", "꺼짐"),
    ("Body Close", "바디 그리퍼 닫힘 끝 센서", "감지", "꺼짐"),
)
GRIP_STATES = {(1, 0): "열림", (0, 1): "빈 채로 닫힘", (0, 0): "잡고 있음 (열림·닫힘 끝 사이)",
               (1, 1): "센서 이상 (둘 다 감지)"}


def _age(session, at):
    """(출처 옆에 붙일 '0.4초 전', 최근 값인지)."""
    if not session.connected or at is None:
        return "아직 안 읽음", False
    age = max(0.0, session.clock() - at)
    return f"{age:.1f}초 전", age <= STALE_SECONDS


def _bit(value, on, off):
    return f"{value} · {on if str(value) == '1' else off}"


def group(title):
    return ("group", title)


def row(name, meaning, value, source, fresh):
    return ("row", f"{name} · {meaning}", value, source, fresh)


def live_status_rows(session, route=""):
    """상태 조회 표의 행 목록. ('group', 제목) 또는 ('row', 항목·뜻, 값, 출처·갱신, 최근 값인지)."""
    rows = []
    # GSTA ------------------------------------------------------------------------------
    raw = session.status_raw
    age, fresh = _age(session, session.status_raw_at)
    rows.append(group("GSTA · 장비 상태 (0.5초마다 자동)"))
    for name, meaning, on, off in GSTA_FIELDS:
        index = None if raw is None else _gsta_index(name, len(raw))
        if raw is None or index is None:
            value = "--" if raw is None else "-- (이 F/W는 보내지 않음)"
        elif name == "Error code":
            code = raw[index]
            value = "E0000 · 없음" if code == "E0000" else code
            if code != "E0000" and session.error_detail:
                value += f" · {session.error_detail}"
        else:
            value = _bit(raw[index], on, off)
            if name == "isVialDetect" and len(raw) == 7:
                value += " (이전 F/W 7번째 값)"
        rows.append(row(name, meaning, value, f"GSTA · {age}", fresh))
    # GPOS ------------------------------------------------------------------------------
    rows.append(group("GPOS · 축 위치 (이 탭을 보는 동안 자동, 동작 중 0.1초)"))
    for axis, meaning in (("Z", "Z축 높이 (HOME 기준)"), ("R", "R축 회전 (바퀴)")):
        value = session.live_positions.get(axis)
        age, fresh = _age(session, session.live_position_at.get(axis))
        text = "--" if value is None else axis_value_text(axis, value)
        if value is not None and axis == "R":
            text += f" ({value * 360:.1f}°)"
        rows.append(row(axis, meaning, text, f"GPOS/RPOS · {age}", fresh))
    # GSENSOR ---------------------------------------------------------------------------
    sensors = session.sensors
    age, fresh = _age(session, session.sensors_at)
    rows.append(group("GSENSOR · 센서 9개 (이 탭을 보는 동안 1초마다 자동)"))
    for index, (name, meaning, on, off) in enumerate(SENSOR_FIELDS):
        value = "--" if sensors is None else _bit(sensors[index], on, off)
        rows.append(row(name, meaning, value, f"GSENSOR · {age}", fresh))
    for name, (open_index, close_index) in (("캡 그리퍼", (5, 6)), ("바디 그리퍼", (7, 8))):
        value = "--" if sensors is None else GRIP_STATES[(sensors[open_index], sensors[close_index])]
        rows.append(row(name, "열림·닫힘 센서로 본 상태", value, f"GSENSOR · {age}", fresh))
    # GLR -------------------------------------------------------------------------------
    progress = session.longrun
    age, fresh = _age(session, session.longrun_at)
    rows.append(group("GLR · Longrun 진행 (Longrun 실행 중 1초마다 자동)"))
    if progress is None:
        values = ("--",) * 5
    else:
        count, limit, phase, paused, busy = progress
        values = (str(count), f"{limit} · {'무제한' if limit == 0 else f'{limit}회'}",
                  f"{phase} · {'CAP' if phase else 'DECAP'}", _bit(paused, "일시정지", "아님"),
                  _bit(busy, "실행 중", "끝남"))
    for (name, meaning), value in zip((("count", "완료한 DECAP+CAP 횟수"), ("limit", "목표 횟수 (0 = 무제한)"),
                                       ("phase", "지금 구간"), ("paused", "일시정지 여부"),
                                       ("busy", "Longrun 실행 중인지")), values):
        rows.append(row(name, meaning, value, f"GLR · {age}", fresh))
    # S/W 판단 ---------------------------------------------------------------------------
    rows.append(group("S/W 판단 · 위 값으로 프로그램이 정리한 것"))
    connected = session.connected
    rows.append(row("연결", "전송 경로 · F/W 버전",
                    f"{route or '--'} · {session.version or '응답 대기'}" if connected else "연결 안 됨",
                    "VERSION", connected))
    poll = ("GSTA (GSTATE는 직접 입력)" if session.gsta_only else
            "GSTATE" if session.extended else "GSTA (기존 F/W)" if session.schema == 0 else "--")
    rows.append(row("자동 상태 조회", "주기적으로 보내는 상태 명령", poll if connected else "--", "S/W", connected))
    rows.append(row("최근 동작", "마지막으로 보낸 동작과 결과", session.operation_text or "--", "S/W", connected))
    rows.append(row("일시정지", "PAUSE/RESUME 응답·GLR로 추적",
                    ("일시정지" if session.state.paused else "아님") if connected and session.state else "--",
                    "S/W", connected))
    return rows
