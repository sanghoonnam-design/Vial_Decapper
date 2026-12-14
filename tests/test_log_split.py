"""자동 조회 로그(왼쪽)와 직접 보낸 명령 로그(오른쪽) 분리 시험."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QPushButton

from tests.device_fixture import ready
from tests.test_longrun_panel import FakeClient
from ui.longrun_panel import LongrunPanel
from ui.main_window import MainWindow


class LogSplitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.w = MainWindow()
        self.w.session_timer.stop()
        self.addCleanup(self.w.close)
        self.w.command_client.socket.write = lambda data: len(data)
        ready(self.w, extended=True)

    def logs(self):
        return self.w.communication_log.toPlainText(), self.w.polling_log.toPlainText()

    def test_handshake_and_periodic_polls_go_to_the_polling_log(self):
        command, polling = self.logs()
        for line in ("TX: VERSION", "RX: VERSION 1.0", "TX: PCONFIG", "RX: PCONFIG 1,35", "RX: GSTATE"):
            self.assertIn(line, polling)
            self.assertNotIn(line, command)
        self.assertIn("[TCP] Connected.", command)
        session = self.w.sessions["TCP"]
        while session.pending or session.queue:       # 준비 단계 조회(GSENSOR 등)의 응답을 마저 처리
            name = session.pending[0].split()[0]
            replies = {"GSENSOR": "GSENSOR 1,1,0,0,1,1,0,1,0", "GSTA": "GSTA 0,1,1,0,E0000,0,1",
                       "GSTATE": "GSTATE 0,1,0,0,0,1,E0000,0,0"}
            self.w._log_received((replies[name] + "\r\n").encode())
        now = session.clock() + 1
        session.clock = lambda: now
        session.tick()
        self.assertIn("TX: GSTATE", self.w.polling_log.toPlainText().splitlines()[-1])

    def test_typed_and_button_commands_stay_in_the_command_log(self):
        self.w.communication_log.clear()
        self.w.polling_log.clear()
        self.w.command_input.setText("SPEED")
        self.w._send_command()
        self.w._log_received(b"SPEED SPEED 100\r\n")
        self.w.findChild(QPushButton, "motion_gsensor").click()
        self.w._log_received(b"GSENSOR 1,1,0,0,1,1,0,1,0\r\n")
        command, polling = self.logs()
        for line in ("TX: SPEED", "RX: SPEED SPEED 100", "TX: GSENSOR", "RX: GSENSOR 1,1,0,0,1,1,0,1,0"):
            self.assertIn(line, command)
        self.assertEqual(polling, "")

    def test_lr_report_goes_to_polling_and_unknown_lines_stay_visible_in_commands(self):
        self.w._log_received(b"LRCOUNT 12\r\nUNEXPECTED 1\r\n")
        command, polling = self.logs()
        self.assertIn("RX: LRCOUNT 12", polling)
        self.assertIn("RX: UNEXPECTED 1", command)

    def test_each_log_saves_and_clears_on_its_own(self):
        self.w._append_log("명령 기록")
        self.w._append_poll_log("조회 기록")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "polling.txt"
            with patch("ui.main_window.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                self.w.findChild(QPushButton, "polling_save_button").click()
            saved = path.read_text(encoding="utf-8")
        self.assertIn("조회 기록", saved)
        self.assertNotIn("명령 기록", saved)
        self.w.findChild(QPushButton, "polling_clear_button").click()
        command, polling = self.logs()
        self.assertEqual(polling, "")
        self.assertIn("명령 기록", command)

    def test_polling_lines_also_go_to_their_command_tab(self):
        self.w._clear_polling_log()
        for message in ("[TCP] TX: GSTA\\r\\n", "[TCP] RX: GSTA 0,1,1,0,E0000,0,0", "[TCP] TX: GPOS Z\\r\\n",
                        "[TCP] RX: GSENSOR 1,0,1,1,0,1,0,1,0", "[LR 192.168.0.10:8000] RX: GLR 1,2,0,0,1",
                        "[TCP] RX: LRCOUNT 3", "[TCP] RX: PGET 57,50", "[TCP] RX: GSTATE 0,1,0,0,0,1,E0000,0,0"):
            self.w._append_poll_log(message)
        logs = {name: log.toPlainText() for name, log in self.w.polling_logs.items()}
        tabs = self.w.polling_tabs
        self.assertEqual([tabs.tabText(i) for i in range(tabs.count())],
                         ["전체", "GSTA", "GPOS", "GSENSOR", "GLR", "기타"])
        self.assertEqual(len(logs["전체"].splitlines()), 8)                  # 전체 탭에는 모두
        self.assertEqual(len(logs["GSTA"].splitlines()), 2)
        self.assertNotIn("GSTATE", logs["GSTA"])                           # GSTATE는 GSTA가 아니다
        self.assertIn("GPOS Z", logs["GPOS"])
        self.assertIn("GSENSOR 1,0", logs["GSENSOR"])
        self.assertIn("GLR 1,2", logs["GLR"])
        self.assertIn("LRCOUNT 3", logs["GLR"])
        self.assertIn("PGET 57", logs["기타"])
        self.assertIn("GSTATE", logs["기타"])
        # Save는 보고 있는 탭만, Clear는 모든 탭
        tabs.setCurrentIndex(2)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "gpos.txt"
            with patch("ui.main_window.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                self.w.findChild(QPushButton, "polling_save_button").click()
            saved = path.read_text(encoding="utf-8")
        self.assertIn("GPOS Z", saved)
        self.assertNotIn("GSTA", saved)
        self.w.findChild(QPushButton, "polling_clear_button").click()
        self.assertFalse(any(log.toPlainText() for log in self.w.polling_logs.values()))

    def test_polling_and_command_areas_are_split_evenly(self):
        self.w.resize(1200, 860)
        self.w.show()
        self.app.processEvents()
        splitter = self.w.log_splitter
        self.assertEqual([splitter.widget(i).objectName() for i in range(2)], ["polling_area", "command_area"])
        self.assertTrue(self.w.findChild(QPlainTextEdit, "polling_log").isReadOnly())
        left, right = splitter.sizes()
        self.assertAlmostEqual(left / right, 1, delta=0.15)   # 2026-12-03: 2:3 → 1:1


class LongrunLogSplitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_module_polls_and_commands_use_separate_logs(self):
        commands, polls = [], []
        panel = LongrunPanel(log=commands.append, poll_log=polls.append, client_factory=FakeClient)
        self.addCleanup(panel.close_connections)
        panel.set_ip(0, "192.168.0.10")
        panel.connect_selected()
        module = panel.modules[0]
        for reply in ("VERSION 1.0", "GSTA 0,1,1,0,E0000", "SPEED 100", "PCONFIG 1,35",
                      "GSTATE 0,1,0,0,0,1,E0000,0,0"):
            module.client.received.emit((reply + "\r\n").encode())
        self.assertTrue(any("TX: VERSION" in line for line in polls))
        self.assertTrue(any("RX: PCONFIG 1,35" in line for line in polls))
        self.assertFalse(any("TX: VERSION" in line for line in commands))
        panel.stop_all()
        self.assertTrue(any("TX: STOP" in line for line in commands))
