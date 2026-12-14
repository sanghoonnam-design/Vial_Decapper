import os, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QMessageBox, QPushButton
from ui.device_session import PARAMETERS
from ui.main_window import MainWindow
from ui.pl_road import plan_order, read_pl_workbook
from ui.pl_road_dialog import CHECK, EXCEL, STATE, PlRoadDialog
from ui.xlsx_writer import column_letter
from tests.device_fixture import parameter_snapshot, ready

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
# 테스트 장비(device_fixture)의 PL 값: offset 순서
DEVICE = [value.split(",")[1] for value in parameter_snapshot()[3:].split(";")]
CAP_R_CURRENT = "50"   # PL 58(base 35에서는 57): PL 전체 조회에는 없고 PGET으로만 읽힌다(F/W 2026-11-27)


def excel_like(path, blocks, base=36, extra_rows=()):
    """엑셀에서 다시 저장한 것처럼 sharedStrings·병합 셀·숫자 셀로 PL 시트를 만든다.

    blocks: [(제목, {offset: 값})] → 첫 블록은 A~D(번호·항목·값·단위), 나머지는 2열씩(값·단위) 한 칸 띄워 배치."""
    strings = []

    def s(text):
        if text not in strings:
            strings.append(text)
        return strings.index(text)

    def cell(row, column, value):
        ref = f"{column_letter(column - 1)}{row}"
        if isinstance(value, str):
            return f'<c r="{ref}" t="s"><v>{s(value)}</v></c>'
        return f'<c r="{ref}"><v>{value}</v></c>'

    rows = {1: [], 2: []}
    merges = []
    columns = [(3, 4)] + [(6 + 3 * i, 7 + 3 * i) for i in range(len(blocks) - 1)]
    for (title, values), (value_col, unit_col) in zip(blocks, columns):
        first = 1 if value_col == 3 else value_col
        rows[1].append(cell(1, first, title))
        merges.append(f"{column_letter(first - 1)}1:{column_letter(unit_col - 1)}1")
        if value_col == 3:
            rows[2] += [cell(2, 1, "번호"), cell(2, 2, "항목")]
        rows[2] += [cell(2, value_col, "값"), cell(2, unit_col, "단위")]
        for offset, (name, unit) in enumerate(PARAMETERS):
            row = rows.setdefault(offset + 3, [])
            if value_col == 3:
                row += [cell(offset + 3, 1, base + offset), cell(offset + 3, 2, name)]
            if offset in values:
                row.append(cell(offset + 3, value_col, values[offset]))
            row.append(cell(offset + 3, unit_col, unit))
    for row_number, cells in extra_rows:
        rows.setdefault(row_number, []).extend(cells(cell))
    sheet = "".join(f'<row r="{n}">{"".join(c)}</row>' for n, c in sorted(rows.items()))
    merge_xml = "".join('<mergeCell ref="%s"/>' % m for m in merges)
    pl = (f'<worksheet xmlns="{MAIN}"><sheetData>{sheet}</sheetData>'
          f'<mergeCells count="{len(merges)}">{merge_xml}</mergeCells></worksheet>')
    info = (f'<worksheet xmlns="{MAIN}"><sheetData><row r="7">{cell(7, 1, "PL 시작 번호")}{cell(7, 2, base)}</row>'
            "</sheetData></worksheet>")
    shared = (f'<sst xmlns="{MAIN}" count="{len(strings)}" uniqueCount="{len(strings)}">'
              + "".join(f"<si><t>{escape(text)}</t></si>" for text in strings) + "</sst>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets>'
                   '<sheet name="정보" sheetId="1" r:id="rId1"/><sheet name="PL" sheetId="4" r:id="rId4"/>'
                   "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
                   '<Relationship Id="rId4" Target="/xl/worksheets/sheet4.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", info)
        z.writestr("xl/worksheets/sheet4.xml", pl)
        z.writestr("xl/sharedStrings.xml", shared)
    return path


SAME = {offset: float(value) for offset, value in enumerate(DEVICE + [CAP_R_CURRENT])}
TWO_ML = {15: 37.5, 20: 0.65, 21: 1.7}   # Z 속도, R 속도, R DECAP


class PlRoadFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_reads_excel_saved_blocks_by_title_and_column(self):
        path = excel_like(self.folder / "pl.xlsx", [("25mL Vial", SAME), ("25mL Vial", SAME),
                                                     ("2mL Vial", TWO_ML), ("2mL Vial", {})])
        book = read_pl_workbook(path)
        self.assertEqual(book.base, 36)
        self.assertEqual([p.label for p in book.presets],
                         ["25mL Vial (C열)", "25mL Vial (F열)", "2mL Vial (I열)", "2mL Vial (L열)"])
        self.assertEqual([len(p.entries) for p in book.presets], [23, 23, 3, 0])
        two = book.presets[2].entries
        self.assertEqual((two[15].wire, two[21].wire, two[20].value), ("37.5", "1.7", 0.65))
        self.assertEqual(two[15].row, 18)

    def test_bad_value_and_unit_are_marked_not_applied(self):
        path = excel_like(self.folder / "pl.xlsx", [("2mL Vial", {15: "빠르게", 16: 12})],
                          extra_rows=[(19, lambda cell: [cell(19, 4, "pulse")])])  # 16 Z 캡 위 위치 단위
        entries = read_pl_workbook(path).presets[0].entries
        self.assertIn("숫자가 아님", entries[15].issue)
        self.assertEqual(entries[15].text, "빠르게")
        self.assertIn("단위 불일치(엑셀 pulse, 장비 mm)", entries[16].issue)

    def test_reads_excel_save_output_as_one_block(self):
        w = MainWindow(); self.addCleanup(w.close)
        w.command_client.is_connected = lambda: True
        w.command_client.socket.write = lambda payload: len(payload)
        ready(w, extended=True)
        w.findChild(QPushButton, "motion_pl").click()
        w._log_received((parameter_snapshot() + "\r\n").encode())
        w._refresh_device_controls()
        target = self.folder / "status.xlsx"
        with patch("ui.device_controls.QFileDialog.getSaveFileName", return_value=(str(target), "")):
            w.findChild(QPushButton, "status_excel_save").click()
        book = read_pl_workbook(target)
        self.assertEqual(book.base, 35)
        self.assertEqual(len(book.presets), 1)
        self.assertTrue(book.presets[0].title.startswith("PL 모션 설정"))
        self.assertEqual(book.presets[0].entries[8].wire, "0.434028")

    def test_not_a_pl_file_raises_readable_error(self):
        from ui.pl_road import PlRoadError
        (self.folder / "x.xlsx").write_text("not zip")
        with self.assertRaisesRegex(PlRoadError, "열 수 없습니다"):
            read_pl_workbook(self.folder / "x.xlsx")


class Responder:
    """F/W처럼 응답: PL 값 설정/PGET/SAVE/GSTATE/GSENSOR/PL 조회."""

    def __init__(self, window, fail=None):
        self.w, self.sent, self.log, self.fail = window, [], [], fail or {}
        self.store = {35 + i: value for i, value in enumerate(DEVICE + [CAP_R_CURRENT])}
        window.command_client.is_connected = lambda: True
        window.command_client.socket.write = lambda payload: self.sent.append(bytes(payload)) or len(payload)

    def reply(self, line):
        name = line.split()[0]
        if name == "PL" and "," in line:
            index, value = line[3:].split(",")
            if int(index) in self.fail:
                return self.fail[int(index)]
            self.store[int(index)] = value
            return "PL OK"
        if name == "PGET":
            index = int(line.split()[1])
            return f"PGET {index},{self.store[index]}"
        if name == "GPOS":
            return f"GPOS {line.split()[1]},0"
        if name == "PL":
            return "PL " + ";".join(f"{i},{v}" for i, v in sorted(self.store.items()) if i < 35 + len(DEVICE))
        return {"SAVE": "SAVE OK", "GSTATE": "GSTATE 0,1,0,0,0,1,E0000,0,0",
                "GSENSOR": "GSENSOR 1,0,1,1,0,1,0,1,0", "STOP": "STOP stop"}.get(name)

    def run(self, ticks=20):
        for _ in range(ticks):
            self.w._tick_sessions()
            self.answer()

    def answer(self):
        while self.sent:
            line = self.sent.pop(0).decode().strip()
            self.log.append(line)
            reply = self.reply(line)
            if reply:
                self.w._log_received((reply + "\r\n").encode())

    def settings(self):
        return [line for line in self.log if line.split()[0] in {"PL", "PGET", "SAVE"} and line != "PL"]


class PlRoadWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.path = excel_like(Path(folder.name) / "pl.xlsx", [("25mL Vial", SAME), ("2mL Vial", TWO_ML)])
        self.w = MainWindow(); self.addCleanup(self.w.close)
        self.device = Responder(self.w)
        self.session = ready(self.w, extended=True)
        self.device.answer()
        self.device.run(2)          # PL 조회 뒤 자동 PGET 57(CAP R 전류 %)
        self.device.log.clear()
        self.w._refresh_device_controls()
        self.button = self.w.findChild(QPushButton, "pl_road")

    def open(self, preset=1, question=QMessageBox.StandardButton.No, edit=None):
        def accept(dialog):
            dialog.preset_combo.setCurrentIndex(preset)
            if edit:
                edit(dialog)
            self.dialog_state = [dialog.table.item(r, STATE).text() for r in range(len(PARAMETERS))]
            return QDialog.DialogCode.Accepted
        with patch("ui.device_controls.QFileDialog.getOpenFileName", return_value=(str(self.path), "")), \
             patch.object(PlRoadDialog, "exec", accept), \
             patch("ui.device_controls.QMessageBox.question", return_value=question) as asked, \
             patch("ui.device_controls.QMessageBox.warning") as warned:
            self.button.click()
            self.device.answer()
            self.device.run()
        return asked, warned

    def test_button_is_right_of_excel_save_and_needs_idle_device(self):
        excel = self.w.findChild(QPushButton, "status_excel_save")
        self.assertEqual(self.button.text(), "PL ROAD")
        row = next(layout for layout in self.w.findChildren(QHBoxLayout) if layout.indexOf(excel) >= 0)
        self.assertEqual(row.indexOf(self.button), row.indexOf(excel) + 1)
        self.assertTrue(self.button.isEnabled())
        self.w._log_received(b"GSTATE 1,1,0,0,11,0,E0000,1,1\r\n")   # 동작 중
        self.w._refresh_device_controls()
        self.assertFalse(self.button.isEnabled())

    def test_applies_changed_2ml_values_one_by_one_and_asks_eeprom(self):
        asked, warned = self.open(question=QMessageBox.StandardButton.Yes)
        # 엑셀 번호(36부터)가 아니라 항목 이름으로 이 장비(35부터) 번호에 맞춘다
        self.assertEqual(self.device.settings(), ["PL 50,37.5", "PGET 50", "PL 55,0.65", "PGET 55",
                                                  "PL 56,1.7", "PGET 56", "SAVE 1"])
        warned.assert_not_called()
        asked.assert_called_once()
        self.assertEqual(self.session.parameters[50], 37.5)
        log = self.w.communication_log.toPlainText()
        self.assertIn("PL ROAD 완료 · 2mL Vial (F열) · 3개 RAM 적용 확인", log)
        self.assertIn("50 Z 속도 25→37.5", log)
        self.assertEqual(self.session.setting_text, "EEPROM 저장 확인")
        self.assertNotIn("TCP", self.w.pl_road_runs)

    def test_same_and_blank_rows_are_not_checked(self):
        self.open(question=QMessageBox.StandardButton.No)
        self.assertTrue(self.dialog_state[0].startswith("빈 칸"))
        self.assertIn("변경 25 → 37.5 · 순서 1", self.dialog_state[15])
        self.assertFalse(any(line.startswith("SAVE") for line in self.device.settings()))

    def test_25ml_block_equal_to_device_sends_nothing(self):
        def check(dialog):
            self.assertFalse(dialog.apply_button.isEnabled())
            self.assertIn("장비와 다른 값이 없습니다", dialog.summary_label.text())
        self.open(preset=0, edit=check)
        self.assertEqual(self.device.settings(), [])
        self.assertTrue(all(state == "같음" for state in self.dialog_state))

    def test_edit_in_dialog_and_invalid_value_blocks_apply(self):
        def edit(dialog):
            dialog.table.item(21, EXCEL).setText("1.75")   # R DECAP은 0.1바퀴 단위
            self.assertIn("적용 불가", dialog.table.item(21, STATE).text())
            self.assertFalse(dialog.apply_button.isEnabled())
            dialog.table.item(21, CHECK).setCheckState(Qt.CheckState.Unchecked)
            self.assertEqual(dialog.apply_button.text(), "RAM 적용 (2개)")
            dialog.table.item(16, EXCEL).setText("13")      # 빈 칸에 직접 입력
            self.assertEqual(dialog.table.item(16, CHECK).checkState(), Qt.CheckState.Checked)
        self.open(edit=edit)
        self.assertEqual([line for line in self.device.settings() if line.startswith("PL")],
                         ["PL 50,37.5", "PL 51,13", "PL 55,0.65"])

    def test_rejected_item_stops_remaining_items(self):
        self.device.fail = {55: "PL RANGE"}
        asked, warned = self.open()
        self.assertEqual(self.device.settings(), ["PL 50,37.5", "PGET 50", "PL 55,0.65"])
        warned.assert_called_once()
        asked.assert_not_called()
        log = self.w.communication_log.toPlainText()
        self.assertIn("ERROR: PL ROAD 중지 · 2mL Vial (F열) · 1/3 적용 후 실패: [55] R 속도", log)
        self.assertTrue(self.button.isEnabled())

    def test_stop_cancels_run(self):
        with patch("ui.device_controls.QFileDialog.getOpenFileName", return_value=(str(self.path), "")), \
             patch.object(PlRoadDialog, "exec", lambda d: (d.preset_combo.setCurrentIndex(1),
                                                           QDialog.DialogCode.Accepted)[1]), \
             patch("ui.device_controls.QMessageBox.warning") as warned:
            self.button.click()                         # PL 50 전송
            self.assertTrue(self.w.pl_road_runs["TCP"].active)
            self.assertFalse(self.w.findChild(QPushButton, "parameter_apply").isEnabled())
            self.w.findChild(QPushButton, "motion_stop").click()
            self.device.answer()
            self.device.run()
        self.assertNotIn("PL 55,0.65", self.device.settings())
        warned.assert_called_once()
        self.assertIn("STOP 요청으로 중지", self.w.communication_log.toPlainText())


class PlanOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_limits_are_widened_before_teaching_moves_outside(self):
        w = MainWindow(); self.addCleanup(w.close)
        w.command_client.is_connected = lambda: True
        w.command_client.socket.write = lambda payload: len(payload)
        session = ready(w, extended=True)
        # 표 순서는 캡 위 위치(16) 먼저지만 Z 기본 리미트(7)·Z 양의 리미트(10)를 넓힌 뒤라야 250 mm가 들어간다.
        order, blocked = plan_order(session, [(16, 250.0, "250"), (10, 300.0, "300"), (7, 300.0, "300")])
        self.assertEqual(blocked, {})
        self.assertEqual([item[0] for item in order], [10, 7, 16])
        self.assertEqual(session.parameters[session.parameter_base + 7], 200)   # 원본 세션 값은 그대로
        order, blocked = plan_order(session, [(16, 250.0, "250")])
        self.assertEqual(order, [])
        self.assertIn(16, blocked)


if __name__ == "__main__":
    unittest.main()
