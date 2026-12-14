import os, tempfile, unittest, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton
from ui.main_window import MainWindow
from ui.xlsx_writer import Sheet, column_letter, sheet_name, write_xlsx
from tests.device_fixture import parameter_snapshot, ready

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def read_workbook(path):
    """{시트 이름: [[셀 값...], ...]} 문자열은 str, 숫자는 float."""
    with zipfile.ZipFile(path) as archive:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        sheets = {}
        for number, sheet in enumerate(workbook.find("m:sheets", NS), 1):
            assert sheet.get(REL) == f"rId{number}"
            root = ET.fromstring(archive.read(f"xl/worksheets/sheet{number}.xml"))
            rows = []
            for row in root.find("m:sheetData", NS):
                values = []
                for cell in row:
                    if cell.get("t") == "inlineStr":
                        values.append(cell.find("m:is/m:t", NS).text or "")
                    else:
                        values.append(float(cell.find("m:v", NS).text))
                rows.append(values)
            sheets[sheet.get("name")] = rows
        return sheets


class XlsxWriterTests(unittest.TestCase):
    def test_column_letters_and_sheet_names_follow_excel_rules(self):
        self.assertEqual([column_letter(i) for i in (0, 25, 26, 27, 701, 702)],
                         ["A", "Z", "AA", "AB", "ZZ", "AAA"])
        used = set()
        self.assertEqual(sheet_name("a/b:c", used), "a_b_c")
        self.assertEqual(sheet_name("A_B_C", used), "A_B_C (2)")
        self.assertEqual(len(sheet_name("x" * 40, used)), 31)

    def test_writes_strings_numbers_and_escapes_xml(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "out.xlsx"
            write_xlsx(path, [Sheet("시트", "제목 <&>", ("항목", "값"), [("a\x01b", 1.5), ("정수", 3)], (10, 10))])
            data = read_workbook(path)
            with zipfile.ZipFile(path) as archive:
                self.assertIsNone(archive.testzip())
                self.assertIn('state="frozen"', archive.read("xl/worksheets/sheet1.xml").decode())
        self.assertEqual(data["시트"], [["제목 <&>"], ["항목", "값"], ["ab", 1.5], ["정수", 3.0]])


class StatusExcelSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.w = MainWindow(); self.addCleanup(self.w.close)
        self.w.command_client.is_connected = lambda: True
        self.w.command_client.socket.write = lambda payload: len(payload)
        self.button = self.w.findChild(QPushButton, "status_excel_save")

    def save(self, name="status"):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        target = Path(folder.name) / name
        with patch("ui.device_controls.QFileDialog.getSaveFileName", return_value=(str(target), "")):
            self.button.click()
        return target if target.suffix == ".xlsx" else target.with_name(target.name + ".xlsx")

    def test_button_sits_right_of_pl_and_waits_for_a_query(self):
        pl = self.w.findChild(QPushButton, "motion_pl")
        self.assertEqual(self.button.text(), "EXCEL SAVE")
        row = next(layout for layout in self.w.findChildren(QHBoxLayout) if layout.indexOf(pl) >= 0)
        self.assertEqual(row.indexOf(self.button), row.indexOf(pl) + 1)
        ready(self.w, extended=True)
        pl.click()
        self.w._log_received((parameter_snapshot() + "\r\n").encode())
        self.w._refresh_device_controls()
        self.assertTrue(self.button.isEnabled())
        self.assertIn("PL 마지막 조회 값", self.button.toolTip())

    def test_disabled_before_any_query(self):
        self.w._refresh_device_controls()
        self.assertFalse(self.button.isEnabled())

    def test_saves_info_sl_cd_pl_sheets_with_units(self):
        ready(self.w, extended=True)
        self.w.findChild(QPushButton, "motion_pl").click()
        self.w._log_received((parameter_snapshot() + "\r\n").encode())
        self.w.findChild(QPushButton, "motion_cd").click()
        self.w._log_received(b"CD TARGET_Z=100;TARGET_R=200;SPEED=50;LR=1,10,0,0,1\r\n")
        self.w._refresh_device_controls()
        path = self.save()  # 확장자 없이 입력해도 .xlsx를 붙인다
        data = read_workbook(path)
        self.assertEqual(list(data), ["정보", "SL", "CD", "PL"])
        info = {row[0]: row[1] for row in data["정보"][2:]}
        self.assertEqual(info["연결 경로"], "TCP")
        self.assertEqual(info["F/W 버전"], "1.0")
        self.assertEqual(info["SL 상태 조회 시각"], "조회 안 됨")
        self.assertRegex(info["PL 모션 설정 조회 시각"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.assertIn("조회 안 됨", data["SL"][2][0])
        cd = {row[0]: row[1] for row in data["CD"][2:]}
        self.assertEqual(cd["Z 이동 요청값 (mm)"], "0.125 mm")
        self.assertEqual(data["PL"][1], ["번호", "항목", "값", "단위"])
        pl = {int(row[0]): row[1:] for row in data["PL"][2:]}
        self.assertEqual(pl[43], ["R 기본 리미트", 0.434028, "바퀴"])
        self.assertEqual(pl[42], ["Z 기본 리미트", 200.0, "mm"])
        self.assertIn(f"EXCEL SAVE: {path}", self.w.communication_log.toPlainText())

    def test_cancel_writes_nothing_and_failure_is_logged(self):
        ready(self.w, extended=True)
        self.w.findChild(QPushButton, "motion_sl").click()
        self.w._log_received(b"SL STATE=0,1,0,0,0,1,E0000,0,0;SENSOR=1,0,1,1,0,1,0,1,0\r\n")
        self.w._refresh_device_controls()
        with patch("ui.device_controls.QFileDialog.getSaveFileName", return_value=("", "")), \
             patch("ui.device_controls.write_xlsx") as writer:
            self.button.click()
        writer.assert_not_called()
        with patch("ui.device_controls.QFileDialog.getSaveFileName", return_value=("x.xlsx", "")), \
             patch("ui.device_controls.write_xlsx", side_effect=PermissionError("denied")):
            self.button.click()
        self.assertIn("ERROR: EXCEL SAVE 실패: denied", self.w.communication_log.toPlainText())


if __name__ == "__main__":
    unittest.main()
