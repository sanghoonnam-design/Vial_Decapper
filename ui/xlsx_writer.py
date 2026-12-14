"""표준 라이브러리만으로 간단한 .xlsx(Office Open XML) 파일을 쓴다.

openpyxl 같은 외부 패키지 없이 EXE 크기·의존성을 늘리지 않으려고 직접 만든다.
시트마다 1행 제목, 2행 머리글(굵게·배경색·고정), 3행부터 데이터, 열 너비를 지원한다.
숫자(int/float)는 엑셀 숫자 셀로, 나머지는 문자열 셀로 저장한다.
"""
import re
import zipfile
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_BAD_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")

# cellXfs 순서: 0 기본, 1 제목, 2 머리글, 3 본문(테두리)
_TITLE, _HEADER, _BODY = 1, 2, 3
_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="{_MAIN}">
<fonts count="3">
<font><sz val="11"/><name val="맑은 고딕"/><family val="3"/></font>
<font><b/><sz val="11"/><name val="맑은 고딕"/><family val="3"/></font>
<font><b/><sz val="13"/><name val="맑은 고딕"/><family val="3"/></font>
</fonts>
<fills count="3">
<fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFDDEBF7"/><bgColor indexed="64"/></patternFill></fill>
</fills>
<borders count="2">
<border><left/><right/><top/><bottom/><diagonal/></border>
<border><left style="thin"><color rgb="FFBFBFBF"/></left><right style="thin"><color rgb="FFBFBFBF"/></right>\
<top style="thin"><color rgb="FFBFBFBF"/></top><bottom style="thin"><color rgb="FFBFBFBF"/></bottom><diagonal/></border>
</borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="4">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"/>
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"/>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


@dataclass
class Sheet:
    name: str
    title: str
    header: tuple
    rows: list = field(default_factory=list)
    widths: tuple = ()


def column_letter(index):
    """0부터 시작하는 열 번호를 A, B, ..., Z, AA 형식으로 바꾼다."""
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def sheet_name(name, used):
    """엑셀 시트 이름 규칙(31자, 금지 문자, 중복 불가)에 맞춘다."""
    base = _BAD_SHEET_CHARS.sub("_", str(name)).strip("'")[:31] or "Sheet"
    candidate, number = base, 2
    while candidate.lower() in used:
        suffix = f" ({number})"
        candidate, number = base[:31 - len(suffix)] + suffix, number + 1
    used.add(candidate.lower())
    return candidate


def _cell(ref, value, style):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{ref}" s="{style}"><v>{value!r}</v></c>'
    text = escape(_CONTROL.sub("", "" if value is None else str(value)))
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def _row(number, values, style):
    cells = "".join(_cell(f"{column_letter(i)}{number}", value, style) for i, value in enumerate(values))
    return f'<row r="{number}">{cells}</row>'


def _worksheet(sheet):
    columns = max([len(sheet.header), *(len(row) for row in sheet.rows)] or [1])
    widths = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{width}" customWidth="1"/>'
                     for i, width in enumerate(sheet.widths[:columns]))
    rows = [_row(1, (sheet.title,), _TITLE), _row(2, sheet.header, _HEADER)]
    rows += [_row(i + 3, row, _BODY) for i, row in enumerate(sheet.rows)]
    last = f"{column_letter(columns - 1)}{len(sheet.rows) + 2}"
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<worksheet xmlns="{_MAIN}" xmlns:r="{_REL}"><dimension ref="A1:{last}"/>'
            f'<sheetViews><sheetView workbookViewId="0"><pane ySplit="2" topLeftCell="A3" '
            f'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
            f'<sheetFormatPr defaultRowHeight="16.5"/>'
            + (f"<cols>{widths}</cols>" if widths else "")
            + f'<sheetData>{"".join(rows)}</sheetData></worksheet>')


def write_xlsx(path, sheets):
    """sheets(Sheet 목록)를 path에 .xlsx로 저장한다. 쓰기 실패는 OSError로 올린다."""
    if not sheets:
        raise ValueError("저장할 시트가 없습니다.")
    used = set()
    names = [sheet_name(sheet.name, used) for sheet in sheets]
    count = len(sheets)
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
                  'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                  for i in range(count))
        + "</Types>")
    root_rels = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="{_PKG_REL}">'
                 f'<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="xl/workbook.xml"/>'
                 "</Relationships>")
    workbook = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                f'<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets>'
                + "".join(f'<sheet name="{escape(name, {chr(34): "&quot;"})}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
                          for i, name in enumerate(names))
                + "</sheets></workbook>")
    workbook_rels = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="{_PKG_REL}">'
                     + "".join(f'<Relationship Id="rId{i + 1}" Type="{_REL}/worksheet" '
                               f'Target="worksheets/sheet{i + 1}.xml"/>' for i in range(count))
                     + f'<Relationship Id="rId{count + 1}" Type="{_REL}/styles" Target="styles.xml"/>'
                     "</Relationships>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        archive.writestr("xl/styles.xml", _STYLES)
        for i, sheet in enumerate(sheets):
            archive.writestr(f"xl/worksheets/sheet{i + 1}.xml", _worksheet(sheet))
