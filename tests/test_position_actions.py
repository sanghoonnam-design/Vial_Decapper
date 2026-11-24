import unittest
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ui.device_session import DeviceSession
from ui.position_actions import PositionActions


class PositionActionsTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.sent = []
        self.s = DeviceSession(lambda command: self.sent.append(command) or True, lambda: self.now)
        self.s.start()
        for line in ("VERSION 1.0", "GSTA 0,1,1,0,E0000", "SPEED 100",
                     "PCONFIG 1,35", "GSTATE 0,1,0,0,0,1,E0000,7,2"):
            self.s.receive(line)
        for offset, value in ((7, 160000), (8, 100000), (9, -160000), (10, 160000),
                              (11, -100000), (12, 100000), (13, 1)):
            self.s.receive(f"PGET {35+offset},{value}")
        self.sent.clear()
        self.actions = PositionActions(self.s)

    def receive(self, line):
        self.s.receive(line)
        self.actions.tick()

    def test_origin_moves_z_then_r_only_after_confirmed_completion(self):
        self.assertTrue(self.actions.origin())
        self.assertEqual(self.sent, ["MOVE A Z 0"])
        self.receive("MOVE OK")
        self.receive("GSTATE 1,1,0,0,11,0,E0000,8,1")
        self.assertNotIn("MOVE A R 0", self.sent)
        self.receive("GSTATE 0,1,0,0,0,1,E0000,8,2")
        self.assertEqual(self.sent[-1], "MOVE A R 0")
        self.receive("MOVE OK")
        self.receive("GSTATE 0,1,0,0,0,1,E0000,9,2")
        self.assertFalse(self.actions.active)
        self.assertNotIn("HOME", self.sent)
        self.assertNotIn("ORG", self.sent)

    def test_cap_moves_use_fresh_firmware_parameter_not_old_cached_value(self):
        for offset in (16, 17):
            with self.subTest(offset=offset):
                self.setUp()
                self.s.parameters[35+offset] = 999
                self.assertTrue(self.actions.cap(offset))
                self.assertEqual(self.sent, [f"PGET {35+offset}"])
                self.receive(f"PGET {35+offset},12345")
                self.assertEqual(self.sent[-1], "MOVE A Z 12345")

    def test_out_of_range_or_failed_query_cannot_move(self):
        self.actions.cap(16)
        self.receive("PGET 51,200000")
        self.assertFalse(self.actions.active)
        self.assertFalse(any(command.startswith("MOVE") for command in self.sent))
        self.actions.cap(17)
        self.receive("PGET FAIL")
        self.assertFalse(self.actions.active)
        self.assertFalse(any(command.startswith("MOVE") for command in self.sent))

    def test_range_issue_names_the_target_range_or_missing_limits(self):
        s = self.s
        self.assertEqual(s.range_issue("Z", -24000), "")
        self.assertEqual(s.range_issue("Z", 1000000),
                         "Z 목표 1000000 pulse가 리미트 범위 -160000~160000 pulse 밖입니다.")
        s.parameters[35+10] = -200000
        self.assertEqual(s.range_issue("Z", 0),
                         "Z 리미트 설정이 유효하지 않습니다(기본 ±160000, 소프트 -160000~-200000 pulse).")
        del s.parameters[35+7]
        self.assertIn("Z 리미트를 아직 읽지 못했습니다(PL 42)", s.range_issue("Z", 0))
        self.assertEqual(s.range_issue("R", 0), "")

    def test_r_axis_ignores_stored_r_limits_like_firmware(self):
        s = self.s
        # 저장된 R 리미트는 ±100000이지만 F/W는 회전축에 TMC429 좌표 범위만 적용한다.
        for index in (35+8, 35+11, 35+12):
            del s.parameters[index]
        self.assertEqual(s.range_issue("R", 500000), "")
        self.assertEqual(s.range_issue("R", -8388607), "")
        self.assertEqual(s.range_issue("R", 8388608),
                         "R 목표 8388608 pulse가 리미트 범위 -8388607~8388607 pulse 밖입니다.")
        self.assertTrue(self.actions.origin())
        s.parameters.update({35+8: 100000, 35+11: -100000, 35+12: 100000, 35+21: 500000,
                             35+16: 10000})
        self.assertEqual(s.parameter_issue(21, 500000), "")
        self.assertEqual(s.parameter_issue(8, 1000), "")
        self.assertEqual(s.parameter_issue(12, 2000), "")
        self.assertEqual(s.parameter_issue(12, -200000), "음의 리미트가 양의 리미트보다 작아야 합니다.")
        self.assertEqual(s.parameter_issue(10, 1000), "새 리미트에 이미 읽은 티칭 값이 포함되지 않습니다.")

    def test_cancel_reason_reports_read_coordinate_and_allowed_range(self):
        reports = []
        self.actions.report = reports.append
        self.actions.cap(17)
        self.receive("PGET 52,200000")
        self.assertEqual(reports[-1],
                         "CAP SIDE · 후속 이동 취소: F/W 설정 좌표 PL 52 = 200000 pulse · "
                         "Z 목표 200000 pulse가 리미트 범위 -160000~160000 pulse 밖입니다.")
        del self.s.parameters[35+9]
        self.actions.cap(17)
        self.receive("PGET 52,1000")
        self.assertIn("F/W 설정 좌표 PL 52 = 1000 pulse · Z 리미트를 아직 읽지 못했습니다(PL 44)",
                      reports[-1])
        self.assertFalse(any(command.startswith("MOVE") for command in self.sent))
        self.assertFalse(self.actions.origin())
        self.assertIn("원점 이동 · 실행 안 함: Z 리미트를 아직 읽지 못했습니다", reports[-1])

    def state(self, operation, result=2, error="E0000"):
        if result == 1:   # 실행 중: Busy=1, idle=0, 단계 18(캡 그리퍼)
            self.receive(f"GSTATE 1,1,0,0,18,0,{error},{operation},1")
        else:
            self.receive(f"GSTATE 0,1,{int(error != 'E0000')},0,0,1,{error},{operation},{result}")

    def test_caplr_alternates_cap_grip_every_one_and_half_seconds_after_completion(self):
        self.assertTrue(self.actions.cap_grip_cycle())
        self.assertEqual(self.sent, ["CGRIP 1"])
        self.receive("CGRIP OK")
        self.assertEqual(self.sent[-1], "GSTATE")      # 접수 뒤 완료 확인 조회
        self.state(8)                                   # CGRIP 1 완료 확인
        self.assertEqual(self.sent.count("CGRIP 0"), 0)
        for self.now in (1.0, 1.49):
            self.state(8)
            self.assertEqual(self.sent.count("CGRIP 0"), 0)
        self.now = 1.5
        self.state(8)
        self.assertEqual(self.sent[-1], "CGRIP 0")
        self.receive("CGRIP OK")
        self.state(9)
        self.assertEqual(self.actions.cycles, 1)
        self.assertIn("1회 완료", self.s.operation_text)
        self.now = 3.0
        self.state(9)
        self.assertEqual(self.sent[-1], "CGRIP 1")
        self.assertTrue(self.actions.cap_grip_running)

    def test_caplr_waits_for_completion_and_stops_on_request_or_fault(self):
        self.actions.cap_grip_cycle()
        self.receive("CGRIP OK")
        self.state(8, result=1)                         # 아직 실행 중이면 다음 명령 없음
        self.now = 10.0
        self.state(8, result=1)
        self.assertNotIn("CGRIP 0", self.sent)
        self.state(8)
        self.actions.stop_cycle()
        self.assertFalse(self.actions.active)
        self.assertIn("CAPLR · 중지 · 0회 완료", self.s.operation_text)
        self.now = 20.0
        self.state(8)
        self.assertNotIn("CGRIP 0", self.sent)

        self.setUp()
        self.actions.cap_grip_cycle()
        self.receive("CGRIP OK")
        self.state(8, result=4, error="E2870")
        self.assertFalse(self.actions.active)
        self.assertIn("CAPLR · 반복 중단 · 0회 완료", self.s.operation_text)
        self.now = 10.0
        self.state(8, result=4, error="E2870")
        self.assertNotIn("CGRIP 0", self.sent)

    def test_error_stop_or_timeout_does_not_run_next_axis(self):
        for outcome in ("fault", "stop", "timeout"):
            with self.subTest(outcome=outcome):
                self.setUp()
                self.actions.origin()
                if outcome == "stop":
                    self.actions.cancel("STOP")
                    self.s.request("STOP")
                    self.receive("STOP stop")
                    self.receive("GSTATE 0,1,0,0,0,1,E0000,8,3")
                elif outcome == "fault":
                    self.receive("MOVE OK")
                    self.receive("GSTATE 0,1,1,0,0,1,E2810,8,4")
                else:
                    self.now = 3.1
                    self.s.tick()
                    self.actions.tick()
                self.assertFalse(self.actions.active)
                self.assertNotIn("MOVE A R 0", self.sent)

    def test_no_sequence_without_operation_identity(self):
        self.s.state.has_operation = False
        self.assertFalse(self.actions.origin())
        self.assertEqual(self.sent, [])


class PositionButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from ui.main_window import MainWindow
        from tests.device_fixture import ready
        self.w = MainWindow()
        self.w.session_timer.stop()
        self.addCleanup(self.w.close)
        self.sent = []
        self.w.command_client.socket.write = lambda data: self.sent.append(bytes(data)) or len(data)
        ready(self.w, extended=True)
        self.sent.clear()

    def test_cap_button_queries_exact_target_then_moves(self):
        from PySide6.QtWidgets import QPushButton
        w = self.w
        w.findChild(QPushButton, "axis_cap_side").click()
        self.assertEqual(self.sent, [b"PGET 52\r\n"])
        w._log_received(b"PGET 51,10000\r\n")
        self.assertEqual(self.sent, [b"PGET 52\r\n"])
        w._log_received(b"PGET 52,15000\r\n")
        self.assertEqual(self.sent[-1], b"MOVE A Z 15000\r\n")
        self.assertFalse(w.findChild(QPushButton, "axis_origin").isEnabled())

    def test_cap_button_log_explains_a_rejected_coordinate(self):
        from PySide6.QtWidgets import QPushButton
        w = self.w
        w.findChild(QPushButton, "axis_cap_side").click()
        w._log_received(b"PGET 52,9000000\r\n")
        log = w.communication_log.toPlainText()
        self.assertIn("CAP SIDE · 후속 이동 취소: F/W 설정 좌표 PL 52 = 9000000 pulse", log)
        self.assertIn("리미트 범위", log)
        self.assertFalse(any(command.startswith(b"MOVE") for command in self.sent))

    def test_teaching_move_and_teach_logs_name_the_allowed_range(self):
        w = self.w
        session = w._selected_session()
        low, high = session.axis_limits("Z")[0]
        w.move_mode_combo.setCurrentIndex(w.move_mode_combo.findData("A"))
        w.move_axis_combo.setCurrentIndex(w.move_axis_combo.findData("Z"))
        w.move_position_input.setText(str(int(high) + 1))
        w._send_teaching_point()
        w.teach_target_combo.setCurrentIndex(w.teach_target_combo.findData(17))
        w.teach_value_input.setText(str(int(low) - 1))
        w._apply_teach()
        log = w.communication_log.toPlainText()
        self.assertIn(f"MOVE 실행 안 함: Z 목표 {int(high) + 1} pulse가 리미트 범위", log)
        self.assertIn(f"TEACH 적용 안 함: Z 목표 {int(low) - 1} pulse가 리미트 범위", log)
        self.assertEqual(self.sent, [])

    def test_caplr_lives_in_teaching_with_interval_and_toggles_like_a_switch(self):
        from PySide6.QtWidgets import QDoubleSpinBox, QPushButton
        w = self.w
        test_page, teaching_page = w.motion_tabs.widget(0), w.motion_tabs.widget(1)
        self.assertIsNone(test_page.findChild(QPushButton, "motion_caplr"))
        caplr = teaching_page.findChild(QPushButton, "motion_caplr")
        interval = teaching_page.findChild(QDoubleSpinBox, "caplr_interval_input")
        self.assertIsNotNone(caplr)
        self.assertEqual(interval.value(), 1.5)
        w.motion_tabs.setCurrentWidget(teaching_page)
        interval.setValue(3.0)
        self.assertEqual(caplr.text(), "CAPLR")
        self.assertTrue(caplr.isEnabled())
        caplr.click()
        self.assertEqual(w.position_actions["TCP"].dwell, 3.0)
        interval.setValue(2.5)                          # 반복 중 변경은 다음 대기부터 적용
        self.assertEqual(w.position_actions["TCP"].dwell, 2.5)
        self.assertEqual(self.sent, [b"CGRIP 1\r\n"])
        self.assertEqual(caplr.text(), "CAPLR 중지")
        self.assertTrue(caplr.isEnabled())
        self.assertFalse(w.findChild(QPushButton, "motion_home").isEnabled())
        self.assertTrue(w.findChild(QPushButton, "motion_stop").isEnabled())
        caplr.click()
        self.assertEqual(caplr.text(), "CAPLR")
        self.assertFalse(w.position_actions["TCP"].active)
        self.assertIn("CAPLR · 중지", w.communication_log.toPlainText())

    def test_caplr_stops_when_leaving_teaching_but_position_moves_stay_on_test(self):
        from PySide6.QtWidgets import QPushButton
        w = self.w
        w.motion_tabs.setCurrentIndex(1)
        w.findChild(QPushButton, "motion_caplr").click()
        self.assertTrue(w.position_actions["TCP"].cap_grip_running)
        w.motion_tabs.setCurrentIndex(0)
        self.assertFalse(w.position_actions["TCP"].active)
        self.assertIn("CAPLR · 반복 중단 · 0회 완료: 탭 변경", w.communication_log.toPlainText())

    def test_test_tab_labels_name_each_axis_and_gripper(self):
        from PySide6.QtWidgets import QLabel, QPushButton
        w = self.w
        page = w.motion_tabs.widget(0)
        labels = {label.text() for label in page.findChildren(QLabel)}
        self.assertTrue({"Y축 이동", "Z축 이동", "그리퍼", "자동"} <= labels)
        captions = {button.property("device_command"): button.text() for button in page.findChildren(QPushButton)}
        self.assertEqual(captions["READY 0"], "Forward")
        self.assertEqual(captions["READY 1"], "Backward")
        self.assertEqual([captions[f"BGRIP {v}"] for v in (1, 0)], ["Body Grip", "Body Ungrip"])
        self.assertEqual([captions[f"CGRIP {v}"] for v in (1, 0)], ["Cap Grip", "Cap Ungrip"])

    def test_stop_button_ends_caplr(self):
        from PySide6.QtWidgets import QPushButton
        w = self.w
        w.motion_tabs.setCurrentIndex(1)
        w.findChild(QPushButton, "motion_caplr").click()
        w.findChild(QPushButton, "motion_stop").click()
        self.assertIn(b"STOP\r\n", self.sent)
        self.assertFalse(w.position_actions["TCP"].active)
        self.assertIn("CAPLR · 반복 중단 · 0회 완료: STOP 요청", w.communication_log.toPlainText())

    def test_stop_cancels_origin_and_late_reply_never_starts_r(self):
        from PySide6.QtWidgets import QPushButton
        w = self.w
        w.findChild(QPushButton, "axis_origin").click()
        self.assertEqual(self.sent, [b"MOVE A Z 0\r\n"])
        w.findChild(QPushButton, "motion_stop").click()
        w._log_received(b"MOVE OK\r\nSTOP stop\r\nGSTATE 0,1,0,0,0,1,E0000,1,3\r\n")
        self.assertNotIn(b"MOVE A R 0\r\n", self.sent)
        self.assertFalse(w.position_actions["TCP"].active)

    def test_transport_switch_cancels_cap_before_parameter_reply(self):
        from PySide6.QtWidgets import QPushButton
        w = self.w
        w.findChild(QPushButton, "axis_cap_up").click()
        w.transport_combo.setCurrentIndex(w.transport_combo.findData("UART"))
        w._log_received(b"PGET 51,10000\r\n", "TCP")
        self.assertFalse(any(command.startswith(b"MOVE") for command in self.sent))

    def test_longrun_tab_cancels_followup_and_header_stop_reaches_single_device(self):
        from PySide6.QtWidgets import QPushButton
        w = self.w
        w.findChild(QPushButton, "axis_origin").click()
        w.motion_tabs.setCurrentWidget(w.longrun_panel)
        self.assertFalse(w.position_actions["TCP"].active)
        stop = w.findChild(QPushButton, "motion_stop")
        self.assertTrue(stop.isEnabled())
        stop.click()
        self.assertIn(b"STOP\r\n", self.sent)
        w._log_received(b"MOVE OK\r\nSTOP stop\r\nGSTATE 0,1,0,0,0,1,E0000,1,3\r\n")
        self.assertNotIn(b"MOVE A R 0\r\n", self.sent)
