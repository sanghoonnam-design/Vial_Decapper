"""상태 조회 탭(2026-12-03): 자동 조회 값을 뜻과 함께 실시간 표로 보이는지."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from tests.device_fixture import parameter_snapshot, ready
from ui.device_session import DeviceSession
from ui.live_status import live_status_rows
from ui.main_window import MainWindow

REPLIES = {"GSTA": "GSTA 0,1,1,0,E0000,1,1", "GSENSOR": "GSENSOR 1,0,1,1,0,0,0,1,0",
           "GPOS Z": "GPOS Z,12.5", "GPOS R": "GPOS R,0.25", "PGET 57": "PGET 57,50", "PL": parameter_snapshot()}


def cells(rows):
    return {entry[1].split(" · ")[0]: entry[2] for entry in rows if entry[0] == "row"}


class LiveStatusRowsTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.s = DeviceSession(lambda command: True, lambda: self.now, status_poll="GSTA")
        self.s.start()
        for line in ("VERSION 1.0", "GSTA 0,1,1,0,E0000,0,0", "SPEED 100", "PCONFIG 1,35"):
            self.s.receive(line)

    def test_rows_explain_raw_values_and_keep_the_same_shape(self):
        before = live_status_rows(self.s, "TCP/IP")
        self.assertEqual(cells(before)["count"], "--")            # GLR은 아직 안 읽음
        self.s.receive("GSTA 1,1,1,0,E0000,1,0")
        self.s.receive("GSENSOR 1,0,1,1,0,0,0,1,0")
        self.s.receive("GPOS Z,12.5")
        self.s.receive("GPOS R,0.25")
        self.s.receive("GLR 3,10,1,0,1")
        rows = live_status_rows(self.s, "TCP/IP")
        self.assertEqual([entry[0] for entry in rows], [entry[0] for entry in before])   # 행 구성 그대로
        values = cells(rows)
        self.assertEqual(values["Busy"], "1 · 동작 중")
        self.assertEqual(values["Enable"], "1 · 허용")
        self.assertEqual(values["Error code"], "E0000 · 없음")
        self.assertEqual(values["isGripCap"], "1 · 캡 잡음")
        self.assertEqual(values["CT"], "1 · 감지")
        self.assertEqual(values["Z− (HOME)"], "1 · 닿음 (HOME 위치)")
        self.assertEqual(values["캡 그리퍼"], "잡고 있음 (열림·닫힘 끝 사이)")
        self.assertEqual(values["바디 그리퍼"], "열림")
        self.assertEqual(values["Z"], "12.5 mm")
        self.assertIn("90.0°", values["R"])
        self.assertEqual(values["limit"], "10 · 10회")
        self.assertEqual(values["phase"], "1 · CAP")
        self.assertIn("GSTA (GSTATE는 직접 입력)", values["자동 상태 조회"])
        fresh = {entry[1].split(" · ")[0]: entry[4] for entry in rows if entry[0] == "row"}
        self.assertTrue(fresh["Busy"])
        self.now += 5                                              # 3초 넘게 안 읽으면 흐리게
        fresh = {entry[1].split(" · ")[0]: entry[4] for entry in live_status_rows(self.s) if entry[0] == "row"}
        self.assertFalse(fresh["Busy"])

    def test_gsta_eight_fields_split_body_grip_and_vial(self):
        # F/W 2026-12-03: ...,isGripCap,isGripBody(바디 센서 둘 다 꺼짐),isVialDetect(Forward 마지막 CT)
        self.s.receive("GSTA 0,1,1,0,E0000,0,1,0")
        values = cells(live_status_rows(self.s))
        self.assertEqual(values["isGripBody"], "1 · 바디 잡음")
        self.assertEqual(values["isVialDetect"], "0 · 없음")
        self.assertEqual(self.s.grip, (False, False))                  # (캡 보유, 바이알 감지)
        self.assertTrue(self.s.body_grip)
        # 이전 F/W 7필드: 7번째가 바이알 감지, 바디 보유 값은 없다
        self.s.receive("GSTA 0,1,1,0,E0000,1,1")
        values = cells(live_status_rows(self.s))
        self.assertEqual(values["isGripBody"], "-- (이 F/W는 보내지 않음)")
        self.assertEqual(values["isVialDetect"], "1 · 있음 (이전 F/W 7번째 값)")
        self.assertEqual(self.s.grip, (True, True))
        self.assertIsNone(self.s.body_grip)

    def test_error_code_shows_gerd_detail(self):
        self.s.receive("GSTA 0,1,1,1,E2800,0,0")
        self.s.error_detail = "LR/CAP step=8 - Z/R move exceeded the time limit"
        self.assertIn("E2800 · LR/CAP step=8", cells(live_status_rows(self.s))["Error code"])


class LiveStatusTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.w = MainWindow()
        self.w.session_timer.stop()
        self.addCleanup(self.w.close)
        self.w.command_client.socket.write = lambda data: len(data)
        self.w.live_model_check.setChecked(False)            # 3D 따라가기 없이 탭만으로 읽는지 본다
        self.session = ready(self.w, extended=True, status_poll="GSTA")
        self.now = [self.session.clock()]
        self.session.clock = lambda: self.now[0]
        self.sent = []
        send = self.session.send
        self.session.send = lambda command: self.sent.append(command) or send(command)

    def run_ticks(self, seconds):
        for _ in range(int(seconds * 10)):
            while self.session.pending:
                reply = REPLIES[self.session.pending[0]]
                self.w._log_received((reply + "\r\n").encode(), "TCP")
            self.now[0] += 0.1
            self.w._tick_sessions()

    def test_tab_sits_after_longrun_and_reads_sensors_and_positions_while_shown(self):
        tabs = self.w.motion_tabs
        names = [tabs.tabText(i) for i in range(tabs.count())]
        self.assertEqual(names[names.index("Longrun") + 1], "상태 조회")
        tabs.setCurrentWidget(self.w.live_status_page)
        self.run_ticks(3)
        for command in ("GSTA", "GSENSOR", "GPOS Z", "GPOS R"):
            self.assertIn(command, self.sent)
        self.assertNotIn("GSTATE", self.sent)
        table = self.w.live_status_table
        texts = [table.item(row, 1).text() for row in range(table.rowCount()) if table.item(row, 1)]
        self.assertIn("12.5 mm", texts)
        self.assertIn("1 · 감지", texts)
        self.assertIn("1 · 캡 잡음", texts)
        # 다른 탭(Teaching)으로 가면 센서·위치 자동 조회를 멈춘다(GSTA만)
        tabs.setCurrentIndex(names.index("Teaching"))
        self.sent.clear()
        self.run_ticks(3)
        self.assertTrue(self.sent)
        self.assertEqual(set(self.sent), {"GSTA"})


if __name__ == "__main__":
    unittest.main()
