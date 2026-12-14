"""Longrun CT 무시 모드(CTIGN)와 CT 미감지 횟수(GDC) — F/W 2026-12-07 연동."""
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from simulator.device import SimulatedDevice
from tests.test_longrun_panel import FakeClient
from ui.device_faults import fault_summary
from ui.device_session import DeviceSession
from ui.longrun_panel import LongrunPanel


class CtIgnoreSessionTests(unittest.TestCase):
    def setUp(self):
        self.clock = 0.0
        self.sent, self.errors = [], []
        self.session = DeviceSession(lambda text: self.sent.append(text) or True,
                                     lambda: self.clock, self.errors.append)

    def ready(self, monitor=True, target=True):
        s = self.session
        s.ct_monitor, s.ct_ignore_target = monitor, target
        s.start()
        for reply in ("VERSION 1.0", "GSTA 0,1,1,0,E0000,", "SPEED SPEED 35", "PCONFIG 1,35",
                      "GSTATE 0,1,0,0,0,1,E0000"):
            s.receive(reply)
        self.sent.clear()

    def test_gdc_is_polled_and_checkbox_value_is_pushed_with_ctign(self):
        self.ready()
        s = self.session
        s.tick()
        self.assertEqual(self.sent, ["GDC"])
        s.receive("GDC 3,120,0")
        self.assertEqual(s.ct_counts, (3, 120))
        self.assertIs(s.ct_ignore, False)
        self.assertIn("확인 중", s.ct_ignore_issue(True))
        self.sent.clear()
        s.tick()
        self.assertEqual(self.sent, ["CTIGN 1"])
        s.receive("CTIGN 1")
        self.assertIs(s.ct_ignore, True)
        self.assertEqual(s.ct_ignore_issue(True), "")
        self.assertIn("해제", s.ct_ignore_issue(False))
        self.sent.clear()
        s.tick()
        self.assertNotIn("CTIGN 1", self.sent)   # 이미 맞으면 다시 보내지 않는다
        self.assertEqual(self.errors, [])

    def test_old_firmware_rejecting_gdc_is_marked_unsupported_quietly(self):
        self.ready()
        s = self.session
        s.tick()
        s.receive("GDC E1003")
        self.assertIs(s.ct_supported, False)
        self.assertIsNone(s.pending)
        self.assertEqual(self.errors, [])
        self.assertIn("지원하지", s.ct_ignore_issue(True))
        self.assertEqual(s.ct_ignore_issue(False), "")
        for _ in range(4):
            self.clock += 1
            self.sent.clear()
            s.tick()
            if s.pending:
                s.receive("GSTATE 0,1,0,0,0,1,E0000")
            self.assertNotIn("GDC", self.sent)

    def test_single_device_session_does_not_poll_gdc(self):
        self.ready(monitor=False, target=None)
        self.session.tick()
        self.assertNotIn("GDC", self.sent)


class CtIgnoreSimulatorTests(unittest.TestCase):
    def test_lr_stops_with_e2820_unless_ct_ignore_is_on(self):
        now = [0.0]
        device = SimulatedDevice(clock=lambda: now[0])
        self.assertEqual(device.command("CTIGN"), "CTIGN 0")
        device.set_vial(False)
        device.command("LR 2")
        self.assertEqual(device.error, "E2820")
        self.assertEqual(device.command("GDC"), "GDC 1,1,0")
        device.command("CLR")
        self.assertEqual(device.command("CTIGN 1"), "CTIGN 1")
        self.assertEqual(device.command("GDC 0"), "GDC 0,0,1")
        device.command("LR 2")
        for _ in range(10):
            now[0] += 0.7
            device.command("GLR")
        self.assertEqual(device.error, "E0000")
        self.assertEqual(device.command("GLR"), "GLR 2,2,1,0,0")
        miss, check, mode = device.command("GDC").split()[1].split(",")
        self.assertEqual((miss, mode), (check, "1"))
        self.assertGreater(int(miss), 0)
        self.assertEqual(device.command("CTIGN 2"), "CTIGN INVALID")


class CtIgnorePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_checkbox_beside_count_gates_start_until_module_confirms(self):
        panel = LongrunPanel(client_factory=FakeClient)
        self.addCleanup(panel.close_connections)
        panel.set_ip(0, "192.168.0.10")
        panel.connect_selected()
        module = panel.modules[0]
        module.session.status_poll = "GSTATE"
        for reply in ("VERSION 1.0", "GSTA 0,1,1,0,E0000", "SPEED 100", "PCONFIG 1,35",
                      "GSTATE 0,1,0,0,0,1,E0000,0,0"):
            module.client.received.emit((reply + "\r\n").encode())
        module.client.commands.clear()
        columns = {panel.table.horizontalHeaderItem(i).text(): i for i in range(panel.table.columnCount())}
        self.assertEqual(columns["진행"], 5)
        self.assertEqual(columns["CT미감지"], 6)

        panel.ct_ignore_check.setChecked(True)
        self.assertIs(module.session.ct_ignore_target, True)
        module.client.received.emit(b"GDC 0,0,0\r\n")
        self.assertFalse(panel.start_selected(3))
        self.assertIn("CT 무시 모드 적용 확인 중", panel.note.text())

        module.client.received.emit(b"GDC 2,10,1\r\n")
        panel.refresh()
        self.assertEqual(panel.table.item(0, 6).text(), "2")
        self.assertIn("확인 10회", panel.table.item(0, 6).toolTip())
        self.assertIn("켜짐", panel.table.item(0, 6).toolTip())
        self.assertTrue(panel.start_selected(3))
        self.assertIn("LR 3", module.client.commands)
        self.assertIn("CT 무시", panel.note.text())


class CtFaultTextTests(unittest.TestCase):
    """2026-12-10: F/W에 있는데 S/W 설명이 없던 오류(E2871·E2881·CT 미감지)와 조치 안내."""

    def test_grip_sensor_faults_have_korean_title_and_clr_hint(self):
        for code, name, gripper in (("E2871", "Cap", "캡"), ("E2881", "Body", "바디")):
            summary = fault_summary(code, f"IDLE step=0 - {name} grip sensor fault (Open=1 Close=1)")
            self.assertTrue(summary.startswith(f"{code} · {gripper} 그리퍼 센서 이상"), summary)
            self.assertIn("열림·닫힘 동시 감지", summary)
            self.assertNotIn("grip sensor fault", summary)
            self.assertIn("조치: ", summary)
            self.assertIn("CLR", summary)
            self.assertIn("조치: ", fault_summary(code, ""))        # 상세(GERD)가 아직 없어도

    def test_lr_ct_miss_is_translated_and_points_to_ct_ignore(self):
        summary = fault_summary("E2820", "LR/DECAP step=0 completed=12 - CT vial not detected")
        self.assertIn("Longrun DECAP · 완료 12회 · 단계 0 · CT 바이알 미감지", summary)
        self.assertIn("'CT 무시'", summary)

    def test_other_faults_get_no_hint(self):
        self.assertNotIn("조치:", fault_summary("E2872", "DECAP step=7 - Cap hold not confirmed (Open=0 Close=1)"))
        self.assertNotIn("조치:", fault_summary("E2820", "phase=3 - Abnormal Decapper state"))


class CtRunCountTests(unittest.TestCase):
    """2026-12-10: 이번 LR의 CT 미감지 횟수(시작 때 GDC와의 차이)와 'CT 초기화'(GDC 0) 예약."""

    def setUp(self):
        self.clock = 0.0
        self.sent, self.errors = [], []
        self.s = DeviceSession(lambda text: self.sent.append(text) or True, lambda: self.clock, self.errors.append)
        self.s.ct_monitor, self.s.ct_ignore_target = True, False
        self.s.start()
        for reply in ("VERSION 1.0", "GSTA 0,1,1,0,E0000,", "SPEED SPEED 35", "PCONFIG 1,35",
                      "GSTATE 0,1,0,0,0,1,E0000"):
            self.s.receive(reply)

    def test_reset_waits_for_gdc_support_then_goes_out_between_polls(self):
        self.assertFalse(self.s.request_ct_reset())               # GDC 응답 전(지원 여부 모름)
        self.s.tick()
        self.s.receive("GDC 5,9,0")
        self.assertTrue(self.s.request_ct_reset())
        self.sent.clear()
        self.s.tick()
        self.assertEqual(self.sent, ["GDC 0"])
        self.s.receive("GDC 0,0,0")
        self.assertEqual(self.s.ct_counts, (0, 0))
        self.assertFalse(self.s.ct_reset_pending)
        self.assertEqual(self.errors, [])

    def test_run_count_is_difference_from_lr_start_and_follows_a_reset(self):
        self.s.tick()
        self.s.receive("GDC 5,9,0")
        self.assertIsNone(self.s.ct_run())                       # LR을 시작한 적 없음
        self.assertTrue(self.s.request("LR 3"))
        self.assertEqual(self.s.lr_ct_start, (5, 9))
        self.s.receive("LR LR")
        self.s.receive("GDC 7,12,0")
        self.assertEqual(self.s.ct_run(), (2, 3))
        self.s.receive("GDC 0,0,0")                               # 실행 중 초기화: 그 뒤 횟수로 센다
        self.assertEqual(self.s.ct_run(), (0, 0))
        self.s.receive("GDC 1,1,0")
        self.assertEqual(self.s.ct_run(), (1, 1))


class CtRunRecordTests(unittest.TestCase):
    """패널 + 시뮬레이터 장비로 LR을 끝까지 돌려 기록 파일의 이번 실행 요약 줄과 'CT 초기화'를 본다."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "DATA"
        self.panel = LongrunPanel(client_factory=FakeClient, data_dir=lambda: self.folder)
        self.addCleanup(self.panel.close_connections)
        self.device_now = [0.0]
        self.device = SimulatedDevice(clock=lambda: self.device_now[0])
        self.device.ct_miss, self.device.ct_check = 5, 9          # 전에 쌓인 장비 누적값
        self.panel.set_ip(0, "192.168.0.10")
        self.panel.connect_selected()
        self.module = self.panel.modules[0]
        self.now = [time.monotonic()]                             # 연결 때 쓴 실제 시계에서 이어서 수동으로 진행
        self.module.session.clock = lambda: self.now[0]

    def pump(self, until, seconds=60):
        """0.1초씩 진행하며 세션이 보낸 명령을 시뮬레이터 장비가 답하게 한다."""
        session = self.module.session
        for _ in range(int(seconds * 10)):
            if until():
                return True
            self.now[0] += 0.1
            self.device_now[0] += 0.1
            self.panel.tick()
            while session.pending:
                reply = self.device.command(session.pending[0])
                self.module.client.received.emit((reply + "\r\n").encode())
        return until()

    def test_record_ends_with_this_run_ct_count_and_reset_button_clears(self):
        panel, session = self.panel, self.module.session
        self.assertTrue(self.pump(lambda: session.ct_supported and panel.finite_button.isEnabled()))
        self.assertTrue(panel.ct_reset_button.isEnabled())
        self.assertEqual(panel.table.item(0, 6).text(), "5")
        panel.ct_ignore_check.setChecked(True)
        self.device.set_vial(False)
        self.assertTrue(self.pump(lambda: session.ct_ignore is True and panel.finite_button.isEnabled()))
        self.assertTrue(panel.start_selected(2))
        self.assertTrue(self.pump(lambda: session.longrun_history and not self.module.recorder.active))
        record = session.longrun_history[-1]
        self.assertEqual((record.result, record.count), ("목표 달성", 2))
        [path] = sorted(self.folder.glob("*.txt"))
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        end = next(i for i, line in enumerate(lines) if "종료 · 목표 달성 · 완료 2/2" in line)
        # 2회 × DECAP·CAP = CT 확인 4번, 바이알이 없으니 모두 미감지. 장비 누적은 5+4 / 9+4
        self.assertTrue(lines[end + 1].endswith("CT 미감지 (이번 실행) 4회 / 확인 4회 · 장비 누적 9회 / 13회"),
                        lines[end + 1])
        self.assertIn("마지막 LR 시작 이후: 미감지 4회 / 확인 4회", panel.table.item(0, 6).toolTip())

        self.assertEqual(panel.reset_ct_counts(), 1)
        self.assertIn("1대", panel.note.text())
        self.assertTrue(self.pump(lambda: session.ct_counts == (0, 0)))
        self.assertEqual((self.device.ct_miss, self.device.ct_check), (0, 0))
        panel.refresh()
        self.assertEqual(panel.table.item(0, 6).text(), "0")
        self.assertIn("마지막 LR 시작 이후: 미감지 0회 / 확인 0회", panel.table.item(0, 6).toolTip())

    def test_reset_button_is_off_without_gdc_support(self):
        self.assertFalse(self.panel.ct_reset_button.isEnabled())   # GDC 응답 전
        self.assertEqual(self.panel.reset_ct_counts(), 0)
        self.assertIn("초기화할 모듈이 없습니다", self.panel.note.text())


if __name__ == "__main__":
    unittest.main()
