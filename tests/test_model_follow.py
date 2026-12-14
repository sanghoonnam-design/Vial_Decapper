"""연결 장비 한 대의 동작을 3D가 따라가는 기능 시험(GPOS 자동 조회, 자세 변환, 버튼 보류 송신)."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QPushButton

from tests.device_fixture import ready
from ui.main_window import MainWindow
from ui.model_pose import pose_from_session

IDLE = "GSTATE 0,1,0,0,0,1,E0000,0,0"
MOVING = "GSTATE 1,1,0,0,11,0,E0000,1,1"


class ModelFollowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.w = MainWindow()
        self.w.session_timer.stop()
        self.addCleanup(self.w.close)
        self.sent = []
        self.w.command_client.socket.write = lambda data: self.sent.append(bytes(data).strip().decode()) or len(data)
        self.s = ready(self.w, extended=True)
        self.state = IDLE
        self.positions = {"Z": 0, "R": 0}
        self.now = [self.s.clock()]
        self.s.clock = lambda: self.now[0]
        self.answer_pending()
        self.sent.clear()

    def reply(self, command):
        name = command.split()[0]
        if name == "GPOS":
            axis = command.split()[1]
            return f"GPOS {axis},{self.positions[axis]}"
        if name == "PGET":   # PL 조회 뒤 자동으로 읽는 PL 58(CAP R 전류 %) 등
            return f"PGET {command.split()[1]},50"
        return {"GSTATE": self.state, "GSENSOR": "GSENSOR 1,1,0,0,1,0,1,0,1",
                "GSTA": "GSTA 0,1,1,0,E0000,1,1", "PL": None}.get(name) or f"{name} OK"

    def answer_pending(self):
        while self.s.pending:
            command = self.s.pending[0]
            if command == "PL":
                from tests.device_fixture import parameter_snapshot
                line = parameter_snapshot()
            else:
                line = self.reply(command)
            self.w._log_received((line + "\r\n").encode())

    def run_for(self, seconds):
        start = len(self.sent)
        for _ in range(int(seconds * 10)):
            self.now[0] += 0.1
            self.w._tick_sessions()
            self.answer_pending()
        return self.sent[start:]

    def test_follow_polls_gpos_slowly_when_idle_and_fast_while_moving(self):
        idle = [c for c in self.run_for(4) if c.startswith("GPOS")]
        self.assertGreaterEqual(len(idle), 3)
        self.assertLessEqual(len(idle), 5)
        self.state = MOVING
        moving = self.run_for(4)
        gpos = [c for c in moving if c.startswith("GPOS")]
        self.assertGreaterEqual(len(gpos), 14)
        self.assertEqual({"GPOS Z", "GPOS R"}, set(gpos))
        self.assertGreater(moving.count("GSENSOR"), 4)        # 동작 중 센서 0.5초 간격
        self.assertGreaterEqual(moving.count("GSTATE"), 6)    # 상태 조회는 계속 0.5초 간격

    def test_auto_gpos_feeds_only_the_display_and_busy_is_silent(self):
        self.run_for(1.5)
        self.s.next_follow_poll = 0
        self.s.next_poll = self.now[0] + 10
        self.s.next_sensor_poll = self.s.next_grip_poll = self.now[0] + 10
        self.w._tick_sessions()
        self.assertTrue(self.s.pending[0].startswith("GPOS"))
        self.w._log_received(b"GPOS BUSY\r\n")
        self.assertIsNone(self.s.pending)
        self.assertNotIn("ERROR", self.w.communication_log.toPlainText())
        self.assertNotIn("GPOS BUSY", self.w.communication_log.toPlainText())
        self.positions = {"Z": 500, "R": 500}
        self.s.next_follow_poll = 0
        self.w._tick_sessions()
        self.answer_pending()
        axis = "R" if self.s.live_position("R") == 500 else "Z"
        self.assertEqual(self.s.live_position(axis), 500)
        self.assertIsNone(self.s.fresh_position(axis))      # Teaching·상대 이동 기준값은 그대로

    def test_pose_maps_sensors_grip_and_positions(self):
        self.positions = {"Z": 9.375, "R": 0.5}               # Z mm, R 바퀴 · 캡 옆 위치(PL 52) = 18.75 mm
        self.run_for(3)
        pose = pose_from_session(self.s)
        self.assertEqual(pose.carriage, 0.0)                   # Y Back 감지
        self.assertAlmostEqual(pose.z, 0.5)
        self.assertAlmostEqual(pose.r_degrees, 180)
        self.assertEqual((pose.cap_grip, pose.body_grip), (1.0, 1.0))
        self.assertTrue(pose.vial_present and pose.cap_held and pose.vial_sensor and pose.z_upper_limit)
        self.assertFalse(pose.z_lower_limit)

    def test_view_follows_device_and_preview_returns_on_longrun_tab(self):
        view = self.w.device_model_view
        self.run_for(2)
        self.assertTrue(view.following)
        self.assertFalse(any(control.isEnabled() for control in self.w.model_preview_controls))
        self.assertIn("(장비)", self.w.z_limit_preview_status.text())
        view.settle()
        before = view.grab().toImage()
        self.positions = {"Z": 18.75, "R": 0.25}
        self.run_for(2.5)
        view.settle()
        self.assertNotEqual(before, view.grab().toImage())
        self.assertIn("Z: 18.75 mm", self.w.live_model_label.text())
        self.assertIn("R: 0.25바퀴 (90°)", self.w.live_model_label.text())
        self.w.motion_tabs.setCurrentWidget(self.w.longrun_panel)
        self.w._refresh_device_controls()
        self.assertFalse(view.following)
        self.assertTrue(all(control.isEnabled() for control in self.w.model_preview_controls))
        self.assertNotIn("(장비)", self.w.z_limit_preview_status.text())
        self.assertFalse([c for c in self.run_for(2) if c.startswith("GPOS")])
        self.w.motion_tabs.setCurrentIndex(0)
        self.w.live_model_check.setChecked(False)
        self.assertFalse(view.following)

    def test_button_pressed_during_an_auto_query_is_sent_right_after_its_reply(self):
        self.s.next_poll = 0
        self.w._tick_sessions()
        self.assertEqual(self.sent[-1], "GSTATE")
        self.w.findChild(QPushButton, "motion_home").click()
        self.assertEqual(self.sent[-1], "GSTATE")
        self.w._log_received((IDLE + "\r\n").encode())
        self.assertEqual(self.sent[-1], "HOME")
        self.assertNotIn("이전 명령의 응답", self.w.communication_log.toPlainText())
        self.assertIn("TX: HOME", self.w.communication_log.toPlainText())

    def test_position_button_stays_usable_during_auto_queries(self):
        origin = self.w.findChild(QPushButton, "axis_origin")
        self.s.next_poll = 0
        self.w._tick_sessions()
        self.assertEqual(self.sent[-1], "GSTATE")            # 자동 조회 응답 대기 중
        self.assertTrue(origin.isEnabled())
        origin.click()
        self.assertEqual(self.sent[-1], "GSTATE")
        self.w._log_received((IDLE + "\r\n").encode())
        self.assertEqual(self.sent[-1], "MOVE A Z 0")


if __name__ == "__main__":
    unittest.main()
