import os, unittest
from unittest.mock import patch
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtWidgets import QApplication, QPushButton, QMessageBox, QScrollArea
from ui.main_window import MainWindow
from tests.device_fixture import ready

class DeviceControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.w=MainWindow();self.addCleanup(self.w.close)
        self.sent=[]
        self.w.command_client.is_connected=lambda:True
        self.w.command_client.socket.write=lambda payload:self.sent.append(bytes(payload)) or len(payload)

    def ready(self):
        s = ready(self.w, extended=True)
        self.sent.clear()
        return s

    def test_connect_waits_for_device_status_before_motion(self):
        w=self.w;w._on_connected()
        self.assertEqual(self.sent,[b"VERSION\r\n"])
        self.assertFalse(w.findChild(QPushButton,"motion_decap").isEnabled())
        self.assertTrue(w.findChild(QPushButton,"motion_stop").isEnabled())

    def test_error_status_updates_display_and_leaves_clear_stop_available(self):
        self.ready();w=self.w
        w._log_received(b"GSTATE 0,1,1,0,0,1,E2810,1,4\r\n")
        self.assertIn("E2810",w.device_detail_label.text())
        self.assertFalse(w.findChild(QPushButton,"motion_decap").isEnabled())
        self.assertTrue(w.findChild(QPushButton,"device_clear").isEnabled())

    def test_position_read_before_home_queries_selected_axis_without_capturing(self):
        self.ready();w=self.w;w.move_axis_combo.setCurrentIndex(1)
        w._log_received(b"GSTATE 0,0,0,0,0,1,E0000,0,0\r\n")
        w.rpos_read_button.click()
        self.assertEqual(self.sent,[b"GPOS R\r\n"])
        w._log_received(b"GPOS R,-0.0139\r\n")             # R은 회전수(바퀴, F/W 2026-11-26)
        self.assertEqual(w.current_z_position_value.text(),"-0.0139바퀴")

    def test_selected_teaching_target_is_applied_to_ram(self):
        session=self.ready();w=self.w
        w.teach_target_combo.setCurrentIndex(1);w.teach_value_input.setText("+12.3450")   # Z mm
        w.findChild(QPushButton,"teach_apply").click()
        self.assertEqual(self.sent,[b"TEACH 52,12.345\r\n"])
        w._log_received(b"TEACH OK\r\n");w._log_received(b"PGET 52,12.345\r\n")
        self.assertEqual(self.sent, [b"TEACH 52,12.345\r\n", b"PGET 52\r\n"])
        self.assertEqual(session.verified_settings[52], (18.75, 12.345))

    def test_r_decap_teach_accepts_only_tenth_turns(self):
        self.ready();w=self.w
        w.teach_target_combo.setCurrentIndex(w.teach_target_combo.findData(21))
        self.assertEqual(w.teach_value_input.placeholderText(), "바퀴 (0.1 단위)")
        w.teach_value_input.setText("2.55")
        w.findChild(QPushButton,"teach_apply").click()
        self.assertEqual(self.sent, [])
        self.assertIn("0.1바퀴 단위", w.communication_log.toPlainText())
        w.teach_value_input.setText("-2.5")
        w.findChild(QPushButton,"teach_apply").click()
        self.assertEqual(self.sent, [b"TEACH 56,-2.5\r\n"])

    def test_axis_teaching_buttons_capture_and_save_the_selected_axis(self):
        session = self.ready()
        window = self.w
        save_z = window.findChild(QPushButton, "teach_save_z")
        # 2026-12-01: SAVE R 버튼은 없앴다(R DECAP은 '적용' 후 SAVE 1)
        for removed in ("teach_rpos", "teach_capture", "motion_save", "teach_save_r"):
            self.assertIsNone(window.findChild(QPushButton, removed))
        self.assertEqual(save_z.text(), "SAVE Z")
        self.assertFalse(save_z.isEnabled())
        window.teach_target_combo.setCurrentIndex(window.teach_target_combo.findData(21))
        window.rpos_read_button.click()
        self.assertEqual(self.sent, [b"RPOS\r\n"])
        window._log_received(b"RPOS 15,-0.0139\r\n")       # Z mm, R 바퀴(12000 / -3200 pulse)
        self.assertEqual(save_z.text(), "SAVE Z · 15 mm")
        self.assertEqual(window.teach_value_input.text(), "-0.0139")
        self.assertTrue(save_z.isEnabled())
        with patch("ui.device_controls.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            save_z.click()
        self.assertEqual(self.sent[-1], b"SAVE Z\r\n")
        window._log_received(b"SAVE OK\r\nPGET 51,15\r\n")
        self.assertEqual(session.parameters[51], 15)
        self.assertIn("저장 확인", session.setting_text)
        self.assertFalse(save_z.isEnabled())

    def test_transport_change_invalidates_captures_and_in_flight_capture(self):
        session = self.ready()
        window = self.w
        window.rpos_read_button.click()
        window._log_received(b"RPOS 12000,-3200\r\n")
        self.assertEqual(session.captured_targets["R"], -3200)
        window.rpos_read_button.click()
        window.transport_combo.setCurrentIndex(window.transport_combo.findData("UART"))
        window.transport_combo.setCurrentIndex(window.transport_combo.findData("TCP"))
        window._log_received(b"RPOS 13000,-3400\r\n")
        self.assertFalse(session.captured_targets)
        self.assertEqual(window.teach_value_input.text(), "12000")
        self.assertFalse(window.findChild(QPushButton, "teach_save_z").isEnabled())

    def test_teaching_move_reads_position_automatically_when_finished(self):
        # 2026-12-01 사용자 요청: MOVE Send 후 동작이 끝나면 Read를 누르지 않아도 현재 위치를 읽는다
        s = self.ready(); w = self.w
        w._tick_sessions()                                  # 첫 tick의 PL 58 조회(PGET 57)에 먼저 응답
        self.assertEqual(self.sent, [b"PGET 57\r\n"])
        w._log_received(b"PGET 57,50\r\n")
        self.sent.clear()
        w.move_mode_combo.setCurrentIndex(w.move_mode_combo.findData("A"))
        w.move_position_input.setText("10")
        w.move_send_button.click()
        self.assertEqual(self.sent, [b"MOVE A Z 10\r\n"])
        w._log_received(b"MOVE OK\r\nGSTATE 1,1,0,0,11,0,E0000,1,1\r\n")
        self.sent.clear()
        w._tick_sessions()                                  # 아직 동작 중: 읽지 않는다
        self.assertNotIn(b"RPOS\r\n", self.sent)
        w._log_received(b"GPOS Z,5\r\n")                    # 동작 중 따라가기 조회 응답
        w._log_received(b"GSTATE 0,1,0,0,0,1,E0000,1,2\r\n")   # 완료
        self.assertFalse(s.motion_wait)
        self.sent.clear()
        w._tick_sessions()
        self.assertEqual(self.sent[:1], [b"RPOS\r\n"])
        w._log_received(b"RPOS 10,0\r\n")
        self.assertEqual(w.current_z_position_value.text(), "10 mm")
        self.assertEqual(w.teach_value_input.text(), "10")
        self.sent.clear()
        w._tick_sessions()                                  # 한 번만 읽는다
        self.assertNotIn(b"RPOS\r\n", self.sent)
        w.move_mode_combo.setCurrentIndex(w.move_mode_combo.findData("R"))
        w.move_position_input.setText("2.5")
        w._send_teaching_point()                            # 자동으로 읽은 위치로 바로 상대 이동 가능
        self.assertIn(b"MOVE R Z 2.5\r\n", self.sent)

    def answer_tick(self, gstate):
        """tick 한 번 돌리고 나간 자동 조회에 응답한다(PL 58 조회·따라가기 GPOS·GSTATE)."""
        self.sent.clear()
        self.w._tick_sessions()
        for line in [p.decode().strip() for p in self.sent]:
            if line == "PGET 57":
                self.w._log_received(b"PGET 57,50\r\n")
            elif line.startswith("GPOS"):
                self.w._log_received(f"{line},0\r\n".encode())   # 예: GPOS Z → GPOS Z,0
            elif line == "GSTATE":
                self.w._log_received(gstate)

    def test_stale_relative_move_reads_position_first_then_moves(self):
        # 2026-12-01 사용자 요청: 읽은 지 3초가 지나 REL이 막히던 것 → 먼저 위치를 읽고 이어서 이동
        s = self.ready(); w = self.w
        self.answer_tick(b"GSTATE 0,1,0,0,0,1,E0000,0,0\r\n")
        self.assertIsNone(s.fresh_position("Z"))
        w.move_position_input.setText("5")                  # 기본 REL
        self.sent.clear()
        w.move_send_button.click()
        self.assertEqual(self.sent, [b"RPOS\r\n"])
        self.assertIn("먼저 읽고 이어서 MOVE R Z 5", w.communication_log.toPlainText())
        w._log_received(b"RPOS 10,0\r\n")
        self.sent.clear()
        w._tick_sessions()
        self.assertEqual(self.sent[:1], [b"MOVE R Z 5\r\n"])
        self.assertIsNone(w._rel_move_after_read)

    def test_home_reads_position_when_finished(self):
        # 2026-12-01 사용자 요청: HOME 직후 현재값이 '--'라 REL이 막히던 것 → HOME 끝나면 자동으로 읽는다
        s = self.ready(); w = self.w
        self.answer_tick(b"GSTATE 0,1,0,0,0,1,E0000,0,0\r\n")
        self.sent.clear()
        w.findChild(QPushButton, "motion_home").click()
        self.assertEqual(self.sent, [b"HOME\r\n"])
        w._log_received(b"HOME home\r\nGSTATE 1,0,0,0,1,0,E0000,1,1\r\n")
        self.answer_tick(b"GSTATE 1,0,0,0,1,0,E0000,1,1\r\n")
        self.assertNotIn(b"RPOS\r\n", self.sent)            # HOME 중에는 읽지 않는다
        w._log_received(b"GSTATE 0,1,0,0,0,1,E0000,1,2\r\n")
        self.assertFalse(s.motion_wait)
        self.sent.clear()
        w._tick_sessions()
        self.assertEqual(self.sent[:1], [b"RPOS\r\n"])
        w._log_received(b"RPOS 0,0\r\n")
        self.assertEqual(w.current_z_position_value.text(), "0 mm")

    def test_teaching_save_all_button_confirms_then_sends_save_1(self):
        self.ready(); w = self.w
        button = w.findChild(QPushButton, "teach_save_all")
        self.assertEqual(button.text(), "EEPROM 저장")
        self.assertTrue(button.isEnabled())
        with patch("ui.device_controls.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            button.click()
        self.assertEqual(self.sent, [])
        with patch("ui.device_controls.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            button.click()
        self.assertEqual(self.sent, [b"SAVE 1\r\n"])
        w._log_received(b"SAVE OK\r\n")
        self.assertEqual(w.sessions["TCP"].setting_text, "EEPROM 저장 확인")
        w._log_received(b"GSTATE 1,1,0,0,11,0,E0000,1,1\r\n")   # 동작 중에는 누를 수 없다
        self.assertFalse(button.isEnabled())

    def test_move_outside_device_limit_is_blocked_before_write(self):
        s=self.ready();w=self.w
        s.positions["Z"]=150;s.position_at["Z"]=s.clock()   # mm, 리미트 200 mm
        w.move_position_input.setText("100")
        w.move_send_button.click()
        self.assertEqual(self.sent,[])
        self.assertIn("리미트",w.communication_log.toPlainText())

    def test_parameter_apply_sends_real_pl_and_queries_readback(self):
        self.ready();w=self.w
        # Z 가속도는 mm/s^2(소수 허용)
        w.parameter_combo.setCurrentIndex(w.parameter_combo.findData(14));w.parameter_value_input.setText("437.5")
        w.findChild(QPushButton,"parameter_apply").click()
        self.assertEqual(self.sent,[b"PL 49,437.5\r\n"])
        w._log_received(b"PL OK\r\n")
        self.assertEqual(self.sent[-1],b"PGET 49\r\n")

    def test_r_limits_speed_and_acceleration_are_exchanged_in_turns(self):
        s=self.ready();w=self.w
        # F/W 18:48 빌드: R 리미트·가속도·속도(base+8, 11, 12, 19, 20)는 바퀴로 주고받는다(응답 6자리).
        w.parameter_combo.setCurrentIndex(w.parameter_combo.findData(11))
        w._refresh_device_controls()
        self.assertEqual(w.parameter_value_input.placeholderText(), "설정값 (바퀴)")
        self.assertEqual(w.parameter_value_input.text(), "-0.434028")
        w.parameter_value_input.setText("-1.25")
        w.findChild(QPushButton,"parameter_apply").click()
        self.assertEqual(self.sent,[b"PL 46,-1.25\r\n"])        # 변환 없이 바퀴 그대로
        w._log_received(b"PL OK\r\n")
        self.assertEqual(self.sent[-1],b"PGET 46\r\n")
        w._log_received(b"PGET 46,-1.25\r\n")
        self.assertEqual(s.setting_text, "RAM 확인: -0.434028 → -1.25")
        # 6자리로 반올림된 응답과 요청이 같은 pulse면 검증 일치로 본다(0.2170138… → 0.217014).
        w.parameter_combo.setCurrentIndex(w.parameter_combo.findData(20))
        w._refresh_device_controls()
        self.assertEqual(w.parameter_value_input.placeholderText(), "설정값 (바퀴/s)")
        w.parameter_value_input.setText("0.2170138")
        w.findChild(QPushButton,"parameter_apply").click()
        self.assertEqual(self.sent[-1],b"PL 55,0.2170138\r\n")
        w._log_received(b"PL OK\r\nPGET 55,0.217014\r\n")
        self.assertIn("→ 0.217014", s.setting_text)
        # 표 단위
        w.findChild(QPushButton,"motion_pl").click()
        from tests.device_fixture import parameter_snapshot
        w._log_received((parameter_snapshot()+"\r\n").encode())
        table=w.diagnostic_table
        rows={table.item(i,0).text():table.item(i,1).text() for i in range(table.rowCount())}
        self.assertEqual(rows["43 R 기본 리미트"], "0.434028 바퀴")
        self.assertEqual(rows["54 R 가속도"], "1.302083 바퀴/s^2")
        self.assertEqual(rows["55 R 속도"], "0.086806 바퀴/s")

    def test_r_turn_settings_are_checked_before_transmission(self):
        self.ready();w=self.w
        # F/W 18:57: 반올림한 pulse로 판정. 소프트 리미트(11, 12)는 좌표 ±8388607, 기본 리미트·속도·가속도는 32비트.
        for offset, text, reason in ((11, "-36.40889", "R 설정값은 ±36.408885바퀴 이내입니다(8388607 pulse"),
                                     (8, "9321", "R 설정값은 ±9320.675551바퀴 이내입니다(2147483647 pulse"),
                                     (8, "-1", "R 기본 리미트는 0바퀴 이상입니다."),
                                     (19, "0.000001", "R 속도와 가속도는 0보다 커야 합니다"),
                                     (11, "0.5", "음의 리미트가 양의 리미트보다 작아야 합니다.")):
            with self.subTest(offset=offset, text=text):
                w.parameter_combo.setCurrentIndex(w.parameter_combo.findData(offset))
                w.parameter_value_input.setText(text)
                w.findChild(QPushButton,"parameter_apply").click()
                self.assertEqual(self.sent,[])
                self.assertIn(reason, w.communication_log.toPlainText())

    def test_longrun_controls_are_in_their_own_tab(self):
        w = self.w
        self.assertEqual(w.motion_tabs.tabText(3), "Longrun")
        self.assertEqual(w.motion_tabs.widget(0).findChildren(QPushButton, "motion_lr"), [])
        self.assertIsNotNone(w.longrun_panel.findChild(QPushButton, "motion_lr"))

    def test_main_connecting_endpoint_is_reserved_against_longrun(self):
        from PySide6.QtNetwork import QAbstractSocket
        from tests.test_longrun_panel import FakeClient
        w = self.w
        w._single_tcp_endpoint = ("192.168.0.10", 8000)
        w.command_client.socket.state = lambda: QAbstractSocket.SocketState.ConnectingState
        w.longrun_panel.client_factory = FakeClient
        w.longrun_panel.set_ip(0, "192.168.0.10")
        w.longrun_panel.set_checked(0, True)
        w.longrun_panel.connect_selected()
        self.assertEqual(w.longrun_panel.modules, [])

    def test_longrun_header_stop_targets_all_batch_modules(self):
        from tests.test_longrun_panel import FakeClient
        w = self.w
        p = w.longrun_panel
        p.client_factory = FakeClient
        p.set_ip(0, "192.168.0.10")
        p.set_checked(0, True)
        p.add_module("192.168.0.11")
        p.connect_selected()
        p.set_checked(0, False)
        w.motion_tabs.setCurrentWidget(p)
        w.findChild(QPushButton, "motion_stop").click()
        self.assertTrue(all(m.client.commands[-1] == "STOP" for m in p.modules))
        self.assertFalse(w.command_send_button.isEnabled())

    def test_other_transport_cannot_replace_selected_device_state(self):
        self.ready();w=self.w;before=w.device_state_label.text()
        w._log_received(b"GSTATE 1,0,1,0,5,0,E2800,2,4\r\n","UART")
        self.assertEqual(w.device_state_label.text(),before)

    def test_motion_pages_have_no_scroll_and_command_area_is_smaller(self):
        w=self.w;w.resize(1100,760);w.show();self.app.processEvents()
        self.assertEqual(w.motion_tabs.findChildren(QScrollArea),[])
        self.assertNotIn("\n",w.device_state_label.text())
        self.assertLessEqual(w.device_state_label.font().pointSizeF(),11)
        top=w.findChild(type(w.centralWidget()),"input_area")
        bottom=w.findChild(type(w.centralWidget()),"command_area")
        self.assertGreater(top.height(),bottom.height())
        self.assertGreaterEqual(bottom.height(),w.findChild(type(w.centralWidget()),"right_splitter").height()*0.35)

    def test_teaching_parameter_editor_omits_hardware_and_duplicate_positions(self):
        w = self.w
        for offset in (*range(7), 16, 17, 18, 21):
            self.assertEqual(w.parameter_combo.findData(offset), -1)
        self.assertEqual([w.teach_target_combo.itemData(i) for i in range(w.teach_target_combo.count())],
                         [16, 17, 18, 21])

    def test_invalid_soft_limit_selection_is_blocked_before_transmission(self):
        self.ready()
        w = self.w
        w.parameter_combo.setCurrentIndex(w.parameter_combo.findData(13))
        w.parameter_value_input.setText("2")
        w.findChild(QPushButton, "parameter_apply").click()
        self.assertEqual(self.sent, [])

    def test_legacy_fast_motion_displays_explicit_stop_recovery(self):
        from tests.device_fixture import ready
        ready(self.w);w=self.w
        w.findChild(QPushButton,"motion_bgrip_1").click()
        w._log_received(b"BGRIP OK\r\nGSTA 0,1,1,0,E0000\r\n")
        self.assertIn("STOP",w.device_state_label.text())
        self.assertFalse(w.findChild(QPushButton,"motion_decap").isEnabled())
        w.findChild(QPushButton,"motion_stop").click()
        w._log_received(b"STOP stop\r\nGSTA 0,1,1,0,E0000\r\n")
        self.assertTrue(w.findChild(QPushButton,"motion_bgrip_1").isEnabled())

    def test_live_device_preview_uses_only_sensor_endpoints(self):
        self.ready()
        w = self.w
        w.live_model_check.setChecked(True)
        w._log_received(b"GSTA 0,1,1,0,E0000,1,1\r\nGSENSOR 1,0,1,1,0,0,0,1,0\r\n")
        self.assertIn("Forward", w.live_model_label.text())
        self.assertIn("보유", w.live_model_label.text())
        self.assertFalse(w.carriage_slider.isEnabled())
        w._log_received(b"GSENSOR 0,0,1,0,0,0,0,1,0\r\n")
        self.assertIn("양쪽 미감지", w.live_model_label.text())
        self.assertIn("Forward 마지막 감지", w.grip_status_label.text())
        self.assertEqual(self.sent, [])

    def test_status_cd_renders_request_values_and_recent_measured_positions(self):
        self.ready()
        w = self.w
        w._log_received(b"GPOS Z,42\r\n")
        w.findChild(QPushButton, "motion_cd").click()
        w._log_received(b"CD TARGET_Z=100;TARGET_R=200;SPEED=50;LR=1,10,0,0,1\r\n")
        table = w.diagnostic_table
        rows = {table.item(i, 0).text(): table.item(i, 1).text() for i in range(table.rowCount())}
        # CD는 F/W 내부 pulse로 오지만 화면은 Z mm(800 pulse/mm) · R 바퀴(230400 pulse/바퀴)로 보여준다.
        self.assertEqual(rows["Z 이동 요청값 (mm)"], "0.125 mm")
        self.assertEqual(rows["R 이동 요청값 (바퀴)"], "0.0009바퀴")
        self.assertEqual(rows["Z 최근 읽기 (mm)"], "42 mm")

    def test_teaching_and_relative_move_require_new_position_after_motion(self):
        s = self.ready()
        w = self.w
        w._log_received(b"GPOS Z,1.25\r\n")
        self.assertTrue(s.request("MOVE A Z 198.75"))
        w._log_received(b"MOVE OK\r\nGSTATE 1,1,0,0,11,0,E0000,1,1\r\n")
        w.rpos_read_button.click()
        w._log_received(b"GPOS Z,100\r\n")  # A position read while moving.
        w._log_received(b"GSTATE 0,1,0,0,0,1,E0000,1,2\r\n")
        self.assertEqual(w.teach_value_input.text(), "")
        w.move_position_input.setText("2.5")
        self.sent.clear()
        w._send_teaching_point()          # 이동 중에 읽은 위치는 쓰지 않는다: REL 전에 RPOS로 다시 읽는다
        self.assertEqual(self.sent, [b"RPOS\r\n"])
        w._log_received(b"RPOS 198.75,0\r\n")
        self.assertEqual(w.teach_value_input.text(), "198.75")
        self.sent.clear()
        w._tick_rel_move_after_read("TCP", s)   # 읽은 위치 + 2.5 mm는 200 mm 리미트를 넘어 이어서 보내지 않는다
        self.assertEqual(self.sent, [])
        self.assertIn("리미트", w.communication_log.toPlainText())
        self.assertIsNone(w._rel_move_after_read)
        w._send_teaching_point()
        self.assertEqual(self.sent, [])  # +2.5 mm would now cross the 200 mm limit.
        w.move_position_input.setText("0.625")
        w._send_teaching_point()
        self.assertEqual(self.sent, [b"MOVE R Z 0.625\r\n"])
