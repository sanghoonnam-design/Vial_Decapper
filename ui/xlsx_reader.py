"""표준 라이브러리만으로 .xlsx 셀 값을 읽는다(openpyxl 없이).

엑셀에서 다시 저장한 파일(sharedStrings, 병합 셀, 숫자 셀)과 xlsx_writer가 쓴 파일(inlineStr)을 모두 읽는다.
수식 셀은 엑셀이 마지막으로 계산해 저장한 값을 쓴다.
"""
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

_M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_REF = re.compile(r"^([A-Z]+)([0-9]+)$")


class XlsxReadError(Exception):
    pass


@dataclass
class SheetData:
    name: str
    cells: dict = field(default_factory=dict)    # (행, 열) 1부터 → str 또는 float
    merges: list = field(default_factory=list)   # (시작 행, 시작 열, 끝 행, 끝 열)

    def value(self, row, column):
        return self.cells.get((row, column))

    def merged_value(self, row, column):
        """병합 셀 안이면 병합 범위 왼쪽 위 셀 값을 돌려준다."""
        for top, left, bottom, right in self.merges:
            if top <= row <= bottom and left <= column <= right:
                return self.cells.get((top, left))
        return self.cells.get((row, column))


def column_number(letters):
    number = 0
    for letter in letters:
        number = number * 26 + ord(letter) - 64
    return number


def split_ref(ref):
    match = _REF.match(ref.upper())
    if not match:
        raise XlsxReadError(f"셀 주소를 해석할 수 없습니다: {ref}")
    return int(match.group(2)), column_number(match.group(1))


def _string_item(si):
    # 일본어 발음 표기(rPh) 안의 t는 제외하고 본문 텍스트만 모은다.
    parts = []
    for child in si:
        if child.tag == _M + "t":
            parts.append(child.text or "")
        elif child.tag == _M + "r":
            parts.extend(t.text or "" for t in child.iter(_M + "t"))
    return "".join(parts)


def read_xlsx(path):
    """{시트 이름: SheetData} (시트 순서 유지). 파일 문제는 XlsxReadError로 올린다."""
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as error:
        raise XlsxReadError(f"엑셀 파일(.xlsx)을 열 수 없습니다: {error}") from error
    with archive:
        try:
            names = set(archive.namelist())
            shared = []
            if "xl/sharedStrings.xml" in names:
                shared = [_string_item(si) for si in ET.fromstring(archive.read("xl/sharedStrings.xml"))
                          if si.tag == _M + "si"]
            rels = {rel.get("Id"): rel.get("Target")
                    for rel in ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))}
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            sheets = {}
            for sheet in workbook.iter(_M + "sheet"):
                target = rels.get(sheet.get(_R), "")
                part = target.lstrip("/") if target.startswith("/") else posixpath.normpath("xl/" + target)
                if part not in names:
                    continue
                sheets[sheet.get("name")] = _read_sheet(sheet.get("name"), archive.read(part), shared)
        except (KeyError, ET.ParseError, ValueError, IndexError) as error:
            raise XlsxReadError(f"엑셀 파일 구조를 읽을 수 없습니다: {error}") from error
    return sheets


def _read_sheet(name, payload, shared):
    root = ET.fromstring(payload)
    data = SheetData(name)
    for cell in root.iter(_M + "c"):
        ref = cell.get("r")
        if not ref:
            continue
        kind = cell.get("t")
        raw = cell.find(_M + "v")
        if kind == "inlineStr":
            node = cell.find(_M + "is")
            value = _string_item(node) if node is not None else ""
        elif raw is None or raw.text is None:
            continue
        elif kind == "s":
            value = shared[int(raw.text)]
        elif kind in {"str", "e"}:
            value = raw.text
        elif kind == "b":
            value = float(raw.text)
        else:
            value = float(raw.text)
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
        data.cells[split_ref(ref)] = value
    for merge in root.iter(_M + "mergeCell"):
        start, _, end = (merge.get("ref") or "").partition(":")
        if start and end:
            data.merges.append((*split_ref(start), *split_ref(end)))
    return data
