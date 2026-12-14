"""PL ROAD: 엑셀 PL 시트의 값 열(바이알 종류별)을 읽어 장비 모션 설정(RAM)에 차례로 적용한다.

엑셀 PL 시트 형식(EXCEL SAVE 결과를 고쳐 쓴 파일):
  머리글 행에 '항목'과 '값'(여러 개 가능)이 있고, '값' 바로 오른쪽이 '단위'면 단위로 쓴다.
  머리글 바로 위 행(병합 셀 가능)이 그 값 열의 이름이다(예: '2mL Vial').
  항목은 이름으로 장비 설정과 맞춘다. 이름이 다르면 '번호' - 정보 시트 'PL 시작 번호'로 맞춘다.
적용은 한 항목씩 PL 전송 → OK → PGET 확인 순서로 하고, 실패하면 거기서 멈춘다(RAM만 변경).
"""
import copy
from dataclasses import dataclass, field
from pathlib import Path

from ui.device_session import PARAMETERS, same_setting
from ui.device_telemetry import decimal_input, number_text
from ui.xlsx_reader import XlsxReadError, read_xlsx
from ui.xlsx_writer import column_letter

DEFAULT_PL_FILE = (Path.home() / "Desktop" / "RND필요자료" / "1. Project" / "5. Vial Decapper"
                   / "vial_decapper_PL_xlsx.xlsx")
OFFSET_BY_TITLE = {title: offset for offset, (title, _) in enumerate(PARAMETERS)}
VALUE_PLACES = 6


class PlRoadError(Exception):
    pass


@dataclass
class PlEntry:
    offset: int
    row: int
    value: float = None
    wire: str = ""
    issue: str = ""
    text: str = ""   # 비교 화면에 보여줄 엑셀 값(숫자가 아니면 원문)


@dataclass
class PlPreset:
    title: str
    column: str
    entries: dict = field(default_factory=dict)   # offset → PlEntry

    @property
    def label(self):
        return f"{self.title} ({self.column}열)" if self.title else f"{self.column}열"


@dataclass
class PlWorkbook:
    path: Path
    sheet: str
    presets: list
    base: int = None
    notes: list = field(default_factory=list)


def entry_value(raw):
    """엑셀 셀 값 → (값, 명령 문자열, 문제). 숫자 셀과 '1.25' 같은 문자열 셀을 받는다."""
    if isinstance(raw, float):
        text = number_text(raw, VALUE_PLACES)
    else:
        text = str(raw).strip().replace(",", "").replace("−", "-")
    parsed = decimal_input(text)
    if parsed is None:
        return None, "", f"숫자가 아님('{raw}')"
    return parsed[0], parsed[1], ""


def _header_row(sheet):
    rows = sorted({row for row, _ in sheet.cells})
    for row in rows:
        texts = {column: value for (r, column), value in sheet.cells.items()
                 if r == row and isinstance(value, str)}
        if "항목" in texts.values() and "값" in texts.values():
            return row, texts
    return None, {}


def _info_base(sheets):
    for sheet in sheets.values():
        for (row, column), value in sheet.cells.items():
            if value == "PL 시작 번호":
                number = sheet.value(row, column + 1)
                try:
                    return int(float(number))
                except (TypeError, ValueError):
                    return None
    return None


def read_pl_workbook(path):
    try:
        sheets = read_xlsx(path)
    except XlsxReadError as error:
        raise PlRoadError(str(error)) from error
    ordered = sorted(sheets.values(), key=lambda s: s.name.strip().upper() != "PL")   # PL 시트 먼저
    for sheet in ordered:
        header, texts = _header_row(sheet)
        if header is not None:
            break
    else:
        raise PlRoadError("'항목'과 '값' 머리글이 있는 PL 시트를 찾지 못했습니다.")
    item_column = next(c for c, text in texts.items() if text == "항목")
    number_column = next((c for c, text in texts.items() if text == "번호"), None)
    value_columns = sorted(c for c, text in texts.items() if text == "값")
    base = _info_base(sheets)
    book = PlWorkbook(Path(path), sheet.name, [], base)

    rows = {}   # 행 → offset
    unknown = []
    for row in sorted({r for r, _ in sheet.cells if r > header}):
        name = sheet.value(row, item_column)
        if name is None:
            continue
        offset = OFFSET_BY_TITLE.get(str(name).strip())
        if offset is None and number_column is not None and base is not None:
            try:
                candidate = int(float(sheet.value(row, number_column))) - base
            except (TypeError, ValueError):
                candidate = -1
            offset = candidate if 0 <= candidate < len(PARAMETERS) else None
        if offset is None:
            unknown.append(f"{row}행 '{name}'")
        elif offset in rows.values():
            book.notes.append(f"{row}행 '{name}'은 이미 앞 행에 있어 무시합니다.")
        else:
            rows[row] = offset
    if unknown:
        book.notes.append("장비 설정과 맞지 않아 무시한 항목: " + ", ".join(unknown))
    if not rows:
        raise PlRoadError(f"'{sheet.name}' 시트에서 장비 설정 항목 이름을 찾지 못했습니다.")

    for column in value_columns:
        title = None
        if header > 1:
            title = sheet.merged_value(header - 1, column)
            left = column - 1
            while title is None and left >= 1 and texts.get(left) != "값":
                title = sheet.merged_value(header - 1, left)   # 제목이 왼쪽 셀에만 있는 경우
                left -= 1
        unit_column = column + 1 if texts.get(column + 1) == "단위" else None
        preset = PlPreset(str(title).strip() if title is not None else "", column_letter(column - 1))
        for row, offset in rows.items():
            raw = sheet.value(row, column)
            if raw is None:
                continue
            value, wire, issue = entry_value(raw)
            unit = sheet.value(row, unit_column) if unit_column else None
            expected = PARAMETERS[offset][1]
            if not issue and unit is not None and str(unit).strip() != expected:
                issue = f"단위 불일치(엑셀 {unit}, 장비 {expected})"
            preset.entries[offset] = PlEntry(offset, row, value, wire, issue, wire or str(raw))
        book.presets.append(preset)
    return book


def plan_order(session, changes):
    """changes [(offset, value, wire)]를 현재 장비 값에서 하나씩 적용할 때 매 단계 입력 검사를 통과하는 순서.

    리미트를 넓히고 티칭 위치를 옮기는 경우처럼 순서가 중요한 항목을 위해 통과하는 항목부터 고른다.
    (순서 목록, {offset: 통과 못 한 사유})를 돌려준다."""
    probe = copy.copy(session)
    probe.parameters = dict(session.parameters)
    remaining, order = list(changes), []
    while remaining:
        for item in remaining:
            if not probe.parameter_issue(item[0], item[1]):
                order.append(item)
                remaining.remove(item)
                probe.parameters[session.parameter_base + item[0]] = item[1]
                break
        else:
            return order, {item[0]: probe.parameter_issue(item[0], item[1]) for item in remaining}
    return order, {}


class PlRoadRun:
    """정해진 순서로 PL 한 항목씩 보내고 PGET 확인이 끝나면 다음 항목을 보낸다."""

    def __init__(self, session, label, items):
        self.session, self.label = session, label
        self.items = list(items)            # [(offset, value, wire)]
        self.total = len(self.items)
        self.applied = []                   # [(index, offset, 이전 값, 새 값)]
        self.current = None                 # (index, offset, value, command, before)
        self.error = ""
        self.finished = False

    @property
    def active(self):
        return not self.finished

    def cancel(self, reason):
        if not self.finished:
            self._fail(reason)

    def _fail(self, reason):
        self.error, self.finished = reason, True

    def _busy_with(self, commands):
        s = self.session
        return bool((s.pending and s.pending[0] in commands) or any(c in s.queue for c in commands))

    def step(self):
        """세션 tick 전에 부른다. 진행 중이면 결과를 확인하고, 비어 있으면 다음 항목을 보낸다."""
        if self.finished:
            return
        s = self.session
        if not s.connected:
            self._fail("연결이 끊어졌습니다.")
            return
        if self.current:
            index, offset, value, command, before = self.current
            if self._busy_with((command, f"PGET {index}")):
                return
            verified = s.verified_settings.get(index)
            if index in s.setting_unverified or verified is None or not same_setting(offset, verified[1], value):
                self._fail(f"[{index}] {PARAMETERS[offset][0]} · {s.setting_text or '적용 확인 실패'}")
                return
            self.applied.append((index, offset, before, verified[1]))
            self.current = None
        if not self.items:
            self.finished = True
            return
        if s.pending or s.queue:
            return   # 자동 조회 응답을 기다린 뒤 보낸다
        if s.state is None or s.state.error:
            self._fail("장비 오류 상태라 중지했습니다.")
            return
        offset, value, wire = self.items[0]
        issue = s.parameter_issue(offset, value)
        if issue:
            self._fail(f"{PARAMETERS[offset][0]} · {issue}")
            return
        index = s.parameter_base + offset
        command = f"PL {index},{wire}"
        before = s.parameters.get(index)
        if not s.request(command):
            self._fail(f"{command} · 장비가 대기 상태가 아니어서 보내지 못했습니다.")
            return
        self.items.pop(0)
        self.current = (index, offset, value, command, before)
