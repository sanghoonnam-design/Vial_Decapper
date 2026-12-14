"""Exercise the simulator and the actual control widgets through loopback TCP."""
import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QElapsedTimer
from PySide6.QtNetwork import QHostAddress
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox, QPushButton

from simulator.device import FAULT_CASES, SimulatedDevice
from simulator.window import SimulatorWindow
from ui.device_faults import FAULTS, fault_summary
from ui.main_window import MainWindow


class SimulatorDeviceTests(unittest.TestCase):
    def test_detail_translates_firmware_values_and_preserves_unrecognized_text(self):
        summary = fault_summary("E2850", "HOME step=9 - Z home sensor not reached during slow search "
                                "(H=0 L=0 expected L=1)")
        self.assertIn("HOME · 단계 9 · Z HOME 저속 재탐색", summary)
        self.assertIn("입력 Z+(아래)=0, Z−(HOME)=0 / 기대 Z−(HOME)=1", summary)
        self.assertIn("R축 목표 0.434바퀴 (100001 pulse) · 허용 -0.434바퀴 ~ 0.434바퀴",
                      fault_summary("E2810", "MOVE A R step=0 - R target 100001 outside [-100000,100000] pulse"))
        self.assertIn("Z축 현재 위치 51 mm (40800 pulse) · 허용 -1 mm ~ 50 mm",   # 1 mm = 800 pulse
                      fault_summary("E2810", "MOVE A Z step=0 - Z position 40800 outside [-800,40000] pulse"))
        self.assertIn("R축 이동 한계 설정이 유효하지 않습니다.",
                      fault_summary("E2810", "MOVE A R step=0 - R limits invalid"))
        self.assertIn("센서가 감지 상태로 바뀌지 않았습니다.",
                      fault_summary("E2850", "Z home sensor not reached."))
        self.assertEqual(fault_summary("E9999", "phase=18 - New fault condition"),
                         "E9999 · 장비 오류\n동작 상태 18 · New fault condition")

    def test_z_limit_faults_show_active_low_inputs_without_expected_values(self):
        self.assertEqual(
            fault_summary("E2890", "MOVE R Z step=0 - Z travel blocked by High limit (H=1 L=0)"),
            "E2890 · Z+ 리미트 감지\nMOVE R Z · 단계 0 · Z+(아래) 리미트 감지로 이동 차단"
            " · 입력 Z+(아래)=1, Z−(HOME)=0 (1=감지)")
        self.assertIn("Longrun DECAP · 완료 7회 · 단계 8 · Z−(위) 리미트 감지로 이동 차단",
                      fault_summary("E2891", "LR/DECAP step=8 completed=7 - "
                                    "Z travel blocked by Low limit (H=0 L=1)"))
        self.assertIn("HOME · 단계 3 · Z+·Z− 리미트 동시 감지 · 입력 Z+(아래)=1, Z−(HOME)=1",
                      fault_summary("E2892", "HOME step=3 - Z High and Low limits both active (H=1 L=1)"))

    def test_z_limit_fault_during_z_move_names_the_move(self):
        device = SimulatedDevice()
        device.command("MOVE R Z 100")
        device.inject_fault("E2891")
        self.assertEqual(device.command("GERD"),
                         "GERD MOVE R Z step=0 - Z travel blocked by Low limit (H=0 L=1)")
        self.assertEqual(device.command("GERR"), "GERR E2891")

    def test_cap_release_fault_in_longrun_reports_completed_cycles(self):
        now = [0.0]
        device = SimulatedDevice(lambda: now[0])
        device.command("LR")
        for tick in (1.0, 2.0, 3.0):
            now[0] = tick
            device.tick()
        device.inject_fault("E2870")
        self.assertEqual(device.command("GERD"),
                         "GERD LR/CAP step=9 completed=1 - Cap release not confirmed "
                         "(Open=0 Close=0 expected 1/0)")
        self.assertEqual(device.command("GLR"), "GLR 1,0,0,0,0")

    def test_fault_uses_firmware_detail_and_keeps_first_cause_until_clear(self):
        device = SimulatedDevice()
        device.inject_fault("E2851")
        detail = "HOME step=6 - Z home sensor did not release (H=0 L=1 expected L=0)"
        self.assertEqual(device.command("GERR"), "GERR E2851")
        self.assertEqual(device.command("GERD"), f"GERD {detail}")
        self.assertEqual(device.command("ERD"), f"ERD {detail}")
        device.inject_fault("E2880")
        self.assertEqual(device.command("GERD"), f"GERD {detail}")
        self.assertEqual(device.command("CLR"), "CLR")
        self.assertEqual(device.command("GERR"), "GERR E0000")
        self.assertEqual(device.command("GERD"), "GERD No Error.")

    def test_pause_freezes_longrun_and_fault_prevents_restart_until_cleared(self):
        now = [0.0]
        device = SimulatedDevice(lambda: now[0])
        self.assertEqual(device.command("LR 2"), "LR LR")
        self.assertEqual(device.command("PAUSE"), "PAUSE pause")
        now[0] = 3.0
        self.assertEqual(device.command("GLR"), "GLR 0,2,0,1,1")
        self.assertEqual(device.command("RESUME"), "RESUME resume")
        now[0] = 4.0
        device.tick()
        now[0] = 5.0
        self.assertEqual(device.command("GLR"), "GLR 1,2,0,0,1")
        device.inject_fault("E2800")
        self.assertEqual(device.command("GLR"), "GLR 1,2,0,0,0")
        self.assertEqual(device.command("LR 2"), "LR E2800")
        self.assertEqual(device.command("CLR"), "CLR")
        self.assertEqual(device.command("LR 2"), "LR LR")

    def test_r_axis_uses_only_the_tmc429_coordinate_range(self):
        device = SimulatedDevice()
        self.assertEqual(device.command("TEACH 56,2.5"), "TEACH OK")          # 회전수(0.1 단위)
        self.assertEqual(device.command("TEACH 56,2.55"), "TEACH INVALID")
        self.assertEqual(device.command("PL 56,2.55"), "PL E2110")
        self.assertEqual(device.command("MOVE A R 36.4"), "MOVE OK")           # 8386560 pulse
        device.command("STOP")
        self.assertEqual(device.command("MOVE A R 36.41"), "MOVE E2110")      # ±8388607 pulse 초과
        self.assertEqual(device.command("MOVE A Z 200.00125"), "MOVE RANGE")  # 160001 pulse

    def test_wire_values_use_mm_and_turns_like_firmware(self):
        # F/W 2026-11-26 계약 예시: 응답은 Z mm 3자리, R 바퀴 4자리, 끝 0 생략. 내부는 pulse.
        now = [0.0]
        device = SimulatedDevice(lambda: now[0])
        self.assertEqual(device.command("PGET 49"), "PGET 49,375")             # 300000 pulse/s^2
        self.assertEqual(device.command("PGET 50"), "PGET 50,25")              # 20000 pulse/s
        self.assertEqual(device.command("PGET 56"), "PGET 56,2.5")             # 576000 pulse
        self.assertEqual(device.command("TEACH 51,32.625"), "TEACH OK")
        self.assertEqual(device.parameters[16], 26100)
        self.assertEqual(device.command("PL 51,30.0004"), "PL OK")             # 24000.32 → 24000 pulse
        self.assertEqual(device.command("PGET 51"), "PGET 51,30")
        self.assertEqual(device.command("PL 44,-1.25"), "PL OK")
        self.assertEqual(device.command("PGET 44"), "PGET 44,-1.25")
        self.assertEqual(device.command("PGET 43"), "PGET 43,0.434028")        # R 리미트 100000 pulse → 바퀴 6자리
        self.assertEqual(device.command("PGET 55"), "PGET 55,0.086806")        # R 속도 20000 pulse/s
        self.assertEqual(device.command("PL 55,0.217014"), "PL OK")
        self.assertEqual(device.parameters[20], 50000)                         # 0.217014×230400 = 49999.98
        self.assertEqual(device.command("PGET 55"), "PGET 55,0.217014")        # 다시 읽어도 같은 값
        self.assertEqual(device.command("PL 43,-1"), "PL E2110")               # 기본 리미트는 0 이상
        self.assertEqual(device.command("PL 46,1"), "PL E2110")                # 음 리미트 < 양 리미트
        self.assertEqual(device.command("PL 54,0"), "PL E2110")                # 가속도는 0 초과
        # F/W 18:57: 반올림한 pulse로 판정, 기본 리미트·속도·가속도는 32비트 상한
        self.assertEqual(device.command("PL 43,50"), "PL OK")                  # 공장값 11520000 pulse
        self.assertEqual(device.command("PGET 43"), "PGET 43,50")
        self.assertEqual(device.command("PL 43,9321"), "PL E2110")             # 2147558400 pulse > INT32_MAX
        self.assertEqual(device.command("PL 46,-36.408885"), "PL OK")          # -8388607.1 → -8388607
        self.assertEqual(device.command("PL 46,-36.40889"), "PL E2110")        # -8388608.5 → 좌표 범위 밖
        self.assertEqual(device.command("MOVE A Z 15"), "MOVE OK")
        now[0] = 1.0
        self.assertEqual(device.command("MOVE A R -0.0139"), "MOVE OK")        # -3202.56 → -3203 pulse
        now[0] = 2.0
        self.assertEqual(device.command("RPOS"), "RPOS 15,-0.0139")
        self.assertEqual(device.position, {"Z": 12000, "R": -3203})
        self.assertEqual(device.command("CD").split(";")[:2], ["CD TARGET_Z=12000", "TARGET_R=-3203"])
        self.assertEqual(device.command("SAVE R"), "SAVE OK")
        self.assertEqual(device.parameters[21], -3203)                          # 캡처 pulse 그대로 저장
        self.assertEqual(device.command("PGET 56"), "PGET 56,0.0")             # 0.1바퀴로 반올림 표시

    def test_gpos_reports_intermediate_positions_while_moving(self):
        # 3D 따라가기 확인용: 이동 중 GPOS는 시작~목표 사이 값을 돌려준다.
        now = [0.0]
        device = SimulatedDevice(lambda: now[0])
        self.assertEqual(device.command("MOVE A R -0.5"), "MOVE OK")
        now[0] = 0.3
        self.assertEqual(device.command("GPOS R"), "GPOS R,-0.25")
        self.assertEqual(device.command("GPOS Z"), "GPOS Z,0")
        now[0] = 1.0
        device.command("GSTATE")
        self.assertEqual(device.command("GPOS R"), "GPOS R,-0.5")

    def test_axis_capture_is_saved_to_the_selected_parameter(self):
        now = [0.0]
        device = SimulatedDevice(lambda: now[0])
        self.assertEqual(device.command("MOVE A R -0.5"), "MOVE OK")
        now[0] = 1.0
        self.assertEqual(device.command("RPOS"), "RPOS 0,-0.5")
        self.assertEqual(device.command("SAVE R"), "SAVE OK")
        self.assertEqual(device.command("PGET 56"), "PGET 56,-0.5")
        self.assertEqual(device.command("PGET 51"), "PGET 51,12.5")
        self.assertEqual(device.command("SAVE R"), "SAVE NO_RPOS")
        self.assertEqual(device.command("LOAD"), "LOAD OK HOME_REQUIRED")
        self.assertEqual(device.command("PGET 56"), "PGET 56,-0.5")
        self.assertEqual(device.command("PL 42,2500"), "PL OK")
        self.assertEqual(device.command("PGET 42"), "PGET 42,2500")

    def test_bare_save_is_same_as_save_1(self):
        # F/W 2026-12-01: 인자 없는 SAVE도 SAVE 1처럼 RAM 설정 전체를 EEPROM에 저장한다
        for save in ("SAVE", "SAVE 1"):
            device = SimulatedDevice(lambda: 0.0)
            self.assertEqual(device.command("PL 57,70"), "PL OK")     # CAP R 전류 비율(base 35 + 22)
            self.assertEqual(device.command(save), "SAVE OK")
            self.assertEqual(device.command("PL 57,30"), "PL OK")     # 저장 안 한 RAM 변경
            self.assertEqual(device.command("LOAD"), "LOAD OK HOME_REQUIRED")
            self.assertEqual(device.command("PGET 57"), "PGET 57,70", save)


class SimulatorIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.sim = SimulatorWindow()
        self.window = MainWindow()
        self.addCleanup(self.sim.close)
        self.addCleanup(self.window.close)
        self.assertTrue(self.sim.server.listen(QHostAddress("127.0.0.1"), 0),
                        self.sim.server.errorString())
        self.port = self.sim.server.serverPort()

    def wait(self, predicate, label, timeout_ms=8000):
        elapsed = QElapsedTimer()
        elapsed.start()
        while not predicate() and elapsed.elapsed() < timeout_ms:
            QTest.qWait(20)
        self.assertTrue(predicate(), label + "\n" + "\n".join(self.window.communication_log.toPlainText().splitlines()[-25:]))

    def button(self, name):
        button = self.window.findChild(QPushButton, name)
        self.assertIsNotNone(button, name)
        self.assertTrue(button.isEnabled(), name)
        return button

    def test_control_app_homes_moves_and_displays_each_injected_fault(self):
        window = self.window
        window.findChild(QLineEdit, "ip_address_input").setText("127.0.0.1")
        window.port_input.setText(str(self.port))
        window.connect_button.click()
        session = window.sessions["TCP"]
        self.wait(lambda: session.can_move and session.parameters and not session.missing_parameters() and not session.pending, "handshake")
        self.assertIn("SIM 1.0", window.device_state_label.text())
        self.button("motion_home").click()
        self.wait(lambda: session.can_move and session.state.homed and not session.pending, "HOME")
        self.wait(lambda: self.button_enabled("motion_decap") and not session.pending, "CT ready")
        self.button("motion_decap").click()
        self.wait(lambda: session.can_move and self.sim.device.cap_held and not session.pending, "DECAP")
        self.wait(lambda: self.button_enabled("motion_cap") and not session.pending, "CAP ready")
        self.button("motion_cap").click()
        self.wait(lambda: session.can_move and not self.sim.device.cap_held and not session.pending, "CAP")
        window.motion_tabs.setCurrentIndex(1)
        # Teaching MOVE Send(회전수): 끝나면 Read를 누르지 않아도 RPOS가 자동으로 나가 위치를 읽는다
        window.teach_target_combo.setCurrentIndex(window.teach_target_combo.findData(21))
        window.move_mode_combo.setCurrentIndex(window.move_mode_combo.findData("A"))
        window.move_axis_combo.setCurrentIndex(window.move_axis_combo.findData("R"))
        window.move_position_input.setText("-0.5")
        self.button("move_send_button").click()
        self.wait(lambda: session.captured_targets.get("R") == -0.5 and not session.pending, "MOVE 후 자동 RPOS")
        self.assertEqual(window.teach_value_input.text(), "-0.5")
        self.assertIsNone(window.findChild(QPushButton, "teach_save_r"))      # SAVE R 버튼 없음
        self.button("teach_apply").click()                                     # R DECAP RAM 적용
        self.wait(lambda: session.parameters.get(56) == -0.5 and not session.pending, "R DECAP 적용")
        self.assertTrue(window._send_motion_command("SAVE 1"))
        self.wait(lambda: "EEPROM 저장 확인" in session.setting_text and not session.pending, "SAVE 1")
        self.assertEqual(self.sim.device.saved[21], -115200)                  # 장비 내부는 pulse
        window.motion_tabs.setCurrentIndex(0)
        codes = {"E2800", "E2810", "E2820", "E2850", "E2851", "E2860", "E2861", "E2870", "E2871", "E2872", "E2873",
                 "E2874", "E2880", "E2881", "E2882", "E2890", "E2891", "E2892"}   # 2026-12-10: E2871·E2881 추가
        self.assertEqual(set(FAULTS), codes)
        self.assertEqual(set(FAULT_CASES), codes)
        for code in sorted(codes):
            with self.subTest(code=code):
                self.sim.fault_choice.setCurrentIndex(self.sim.fault_choice.findData(code))
                self.sim.fault_button.click()
                self.wait(lambda: code in window.device_state_label.text() and not session.pending, code)
                self.assertEqual(window.device_state_label.property("tone"), "fault")
                self.assertFalse(self.button_enabled("motion_home"))
                self.wait(lambda: " step=" in session.error_detail and not session.pending, "fault details")
                self.assertIn(code, window.device_detail_label.text())
                self.assertIn("단계", window.device_detail_label.text())
                self.assertIn(session.error_detail, window.device_detail_label.toolTip())
                if code in {"E2850", "E2851", "E2860", "E2861", "E2870", "E2872", "E2873", "E2874", "E2880",
                            "E2882"}:
                    self.assertIn("기대", window.device_detail_label.text())
                if code in {"E2890", "E2891", "E2892"}:
                    self.assertIn("(1=감지)", window.device_detail_label.text())
                if code in {"E2871", "E2881"}:
                    self.assertIn("대기 중 · 단계 0", window.device_detail_label.text())
                    self.assertIn("조치:", window.device_detail_label.text())
                self.button("device_clear").click()
                self.wait(lambda: session.can_move and not session.pending
                          and self.sim.fault_button.isEnabled(), "CLR")
                self.assertEqual(self.sim.device.error, "E0000")
                self.assertTrue(window.device_detail_label.isHidden())
                self.assertTrue(self.button_enabled("motion_home"))

    def button_enabled(self, name):
        return self.window.findChild(QPushButton, name).isEnabled()

    def test_origin_move_is_z_only_and_org_is_a_single_firmware_command(self):
        window, device = self.window, self.sim.device
        window.findChild(QLineEdit, "ip_address_input").setText("127.0.0.1")
        window.port_input.setText(str(self.port))
        window.connect_button.click()
        session = window.sessions["TCP"]
        action = window.position_actions["TCP"]
        self.wait(lambda: session.can_move and session.parameters and not session.missing_parameters() and not session.pending, "handshake")
        self.button("motion_home").click()
        self.wait(lambda: session.can_move and session.state.homed and not session.pending, "HOME")
        # Z mm, R 바퀴: 15 mm = 12000 pulse, 0.25바퀴 = 57600 pulse
        for command in ("MOVE A R 0.25", "MOVE A Z 15", "READY 1"):
            self.wait(lambda: session.can_move and not session.pending and not session.queue, command)
            self.assertTrue(window._send_motion_command(command), command)
            self.wait(lambda: session.can_move and not session.motion_wait and not session.pending, command)
        self.assertEqual((device.position, device.y_forward), ({"Z": 12000, "R": 57600}, False))
        # 원점 이동: Z만 0, R·Y는 그대로
        self.wait(lambda: self.button_enabled("axis_origin"), "원점 이동 준비")
        self.button("axis_origin").click()
        self.wait(lambda: not action.active and session.can_move and not session.pending, "원점 이동")
        self.assertEqual(session.operation_text, "원점 이동 · 이동 완료")
        self.assertEqual((device.position, device.y_forward), ({"Z": 0, "R": 57600}, False))
        # ORG: PC는 ORG 하나만 보낸다. Z·R=0 · Body 해제 · Y Forward는 F/W가 처리한다.
        self.assertTrue(window._send_motion_command("MOVE A Z 15"))
        self.wait(lambda: session.can_move and not session.motion_wait and not session.pending, "Z 재이동")
        self.wait(lambda: self.button_enabled("motion_org"), "ORG 준비")
        self.button("motion_org").click()
        self.wait(lambda: device.motion is not None and device.motion.command == "ORG", "ORG 시작")
        self.wait(lambda: session.can_move and not session.motion_wait and not session.pending, "ORG 완료")
        self.assertEqual((device.position, device.y_forward, device.body_closed), ({"Z": 0, "R": 0}, True, False))
        log = window.communication_log.toPlainText()
        self.assertNotIn("TX: MOVE A R", log[log.index("TX: ORG"):])   # ORG 뒤 PC가 R을 따로 보내지 않는다

    def test_longrun_reaches_target_then_records_an_injected_fault(self):
        panel = self.window.longrun_panel
        self.window.motion_tabs.setCurrentWidget(panel)
        panel.add_module("127.0.0.1")
        panel.port_input.setValue(self.port)
        panel.count_input.setValue(2)
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        panel.data_dir = lambda: Path(folder.name) / "DATA"
        panel.connect_selected()
        self.assertEqual(len(panel.modules), 1)
        session = panel.modules[0].session
        self.wait(lambda: panel.finite_button.isEnabled(), "Longrun ready")
        panel.finite_button.click()
        self.wait(lambda: len(session.longrun_history) == 1, "Longrun completed")
        self.assertEqual(session.longrun_history[-1].count, 2)
        self.assertEqual(session.longrun_history[-1].result, "목표 달성")
        self.wait(lambda: panel.unlimited_button.isEnabled(), "Longrun ready again")
        panel.unlimited_button.click()
        self.wait(lambda: session.lr_entered and session.longrun and session.longrun[0] > 0, "Longrun running")
        self.sim.fault_choice.setCurrentIndex(self.sim.fault_choice.findData("E2800"))
        self.sim.fault_button.click()
        self.wait(lambda: len(session.longrun_history) == 2, "Longrun fault recorded")
        self.assertEqual(session.longrun_history[-1].result, "오류")
        self.assertEqual(session.longrun_history[-1].error_code, "E2800")
        self.assertGreaterEqual(session.longrun_history[-1].count, 1)
        status_item = panel.table.item(len(panel.rows) - 1, 4)
        self.wait(lambda: "완료 " in status_item.toolTip(), "Longrun fault details")
        self.assertIn("동작 시간 초과", status_item.toolTip())
        self.assertIn("LR/", status_item.toolTip())
        self.assertFalse(panel.unlimited_button.isEnabled())
        self.sim.clear_button.click()
        self.wait(lambda: panel.unlimited_button.isEnabled(), "Longrun fault cleared")
        # DATA/IP_날짜_시간.txt: 실행마다 한 파일. 2026-12-02부터 자동 조회 응답까지 모두 적는다(자동 TX 줄만 뺌)
        first, second = (path.read_text(encoding="utf-8-sig").split("-" * 60 + "\n", 1)[1]
                         for path in sorted((Path(folder.name) / "DATA").glob("127.0.0.1_*.txt")))
        self.assertIn("TX: LR 2", first)
        self.assertIn("진행 1/2", first)
        self.assertIn("종료 · 목표 달성 · 완료 2/2", first)
        self.assertIn("TX: LR\\r\\n", second)   # 로그처럼 CR/LF를 \r\n 글자로 적는다
        self.assertIn("오류 발생 E2800", second)
        self.assertIn("오류 상세 LR/", second)
        self.assertIn("종료 · 오류", second)
        for text in (first, second):
            for reply in ("RX: GSTA ", "RX: GLR ", "RX: GSENSOR "):     # Longrun 중 센서도 읽어 적는다
                self.assertIn(reply, text)
            for poll in ("TX: GSTA", "TX: GLR", "TX: GSENSOR"):
                self.assertNotIn(poll, text)
            self.assertNotIn("GSTATE", text)   # 2026-12-03: 자동 상태 조회는 GSTA만
        self.assertIn("센서 (1회 완료) CT=", first)
        self.assertIn("센서 (오류 E2800 직전) CT=", second)
        self.assertIn("RX: GERD ", second)

    def test_cap_r_current_pl58_is_pget_only_and_range_checked(self):
        # F/W 2026-11-27: base+22 = CAP R 전류 비율(%) · PL 전체 조회에는 넣지 않는다
        device = SimulatedDevice()
        self.assertNotIn("57,", device.command("PL"))
        self.assertEqual(device.command("PGET 57"), "PGET 57,50")
        self.assertEqual(device.command("PL 57,30"), "PL OK")
        self.assertEqual(device.command("PGET 57"), "PGET 57,30")
        self.assertNotEqual(device.command("PL 57,9"), "PL OK")
        self.assertNotEqual(device.command("PL 57,50.5"), "PL OK")
        self.assertEqual(device.command("PGET 57"), "PGET 57,30")

