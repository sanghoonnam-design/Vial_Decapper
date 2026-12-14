"""Longrun 기록 파일(DATA/IP_날짜_시간.txt) 시험."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from tests.test_longrun_panel import FakeClient
from ui.longrun_panel import LongrunPanel
from ui.longrun_record import DATA_DIR_ENV, LongrunRecorder, data_dir


def body(path):
    """머리말(구분선 위)을 뺀 기록 줄."""
    return path.read_text(encoding="utf-8-sig").split("-" * 60 + "\n", 1)[1]


class LongrunRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "DATA"          # 없으면 만들어져야 한다
        self.logs = []
        self.panel = LongrunPanel(log=self.logs.append, client_factory=FakeClient, data_dir=lambda: self.folder)
        self.addCleanup(self.panel.close_connections)
        self.panel.set_ip(0, "192.168.0.170")
        self.panel.connect_selected()
        self.module = self.panel.modules[0]
        self.module.session.status_poll = "GSTATE"   # 기록 내용 검사는 GSTATE 응답으로 한다
        for reply in ("VERSION 1.0", "GSTA 0,1,1,0,E0000", "SPEED 100", "PCONFIG 1,35",
                      "GSTATE 0,1,0,0,0,1,E0000,0,0"):
            self.rx(reply)

    def rx(self, line):
        self.module.client.received.emit((line + "\r\n").encode())

    def files(self):
        return sorted(self.folder.glob("*.txt"))

    def test_lr_creates_data_folder_and_ip_time_file_with_all_replies(self):
        self.assertFalse(self.folder.exists())
        self.assertTrue(self.panel.start_selected(3))
        [path] = self.files()
        self.assertRegex(path.name, r"^192\.168\.0\.170_\d{8}_\d{6}\.txt$")
        header = path.read_text(encoding="utf-8-sig")
        self.assertIn("IP       : 192.168.0.170:8000", header)
        self.assertIn("명령     : LR 3 (목표 3회)", header)
        self.rx("LR LR")
        # 2026-12-02: 자동 조회 응답도 모두 적는다. 자동 조회 TX 줄만 뺀다.
        self.module.session.tick()
        self.rx("GSTATE 1,1,0,0,11,0,E0000,7,1")
        self.rx("LRCOUNT 1")
        self.module.recorder.flush()                   # 1초 묶음 쓰기를 기다리지 않고 바로 확인
        text = body(path)
        self.assertIn("TX: LR 3", text)
        self.assertIn("RX: LR LR", text)
        self.assertIn("RX: LRCOUNT 1", text)
        self.assertIn("RX: GSTATE 1,1,0,0,11,0,E0000,7,1", text)
        self.assertNotIn("TX: GSTATE", text)
        self.assertIn("GSENSOR: CT,", path.read_text(encoding="utf-8-sig"))   # 머리말에 필드 설명
        self.assertIn("기록:", self.panel.note.text())

    def test_stop_or_disconnect_writes_result_and_closes_file(self):
        self.panel.start_selected(0)
        [path] = self.files()
        self.rx("LR LR")
        self.module.client.disconnect_from_host()
        text = body(path)
        self.assertIn("Disconnected.", text)
        self.assertIn("종료 · 연결 끊김 · 결과 미확인", text)
        self.assertFalse(self.module.recorder.active)
        self.rx("LRCOUNT 9")                           # 닫힌 뒤에는 더 적지 않는다
        self.assertNotIn("LRCOUNT 9", path.read_text(encoding="utf-8-sig"))

    def test_each_start_gets_its_own_file(self):
        recorder = self.module.recorder
        times = iter([datetime(2026, 12, 1, 9, 0, 0)] * 3 + [datetime(2026, 12, 1, 9, 0, 0)] * 3)
        recorder.now = lambda: next(times, datetime(2026, 12, 1, 9, 0, 1))
        recorder.begin(self.module.session, "LR 5")
        recorder.begin(self.module.session, "LR 5")    # 같은 초에 다시 시작
        names = [path.name for path in self.files()]
        self.assertEqual(names, ["192.168.0.170_20261201_090000.txt", "192.168.0.170_20261201_090000_2.txt"])

    def test_lines_are_written_every_second_and_errors_at_once(self):
        now = [datetime(2026, 12, 2, 9, 0, 0)]
        recorder = LongrunRecorder(("192.168.0.172", 8000), folder=lambda: self.folder, now=lambda: now[0])
        recorder.begin(self.module.session, "LR")
        [path] = [p for p in self.files() if p.name.startswith("192.168.0.172_")]
        recorder.line("RX: GSTATE a")
        self.assertNotIn("GSTATE a", path.read_text(encoding="utf-8-sig"))   # 1초 안: 모아 둔다
        now[0] += timedelta(seconds=1)
        recorder.line("RX: GSTATE b")
        text = path.read_text(encoding="utf-8-sig")
        self.assertIn("GSTATE a", text)
        self.assertIn("GSTATE b", text)
        recorder.line("RX: GLR c")
        recorder.line("오류 발생 E2800", urgent=True)                      # 오류 줄은 바로 쓴다
        text = path.read_text(encoding="utf-8-sig")
        self.assertIn("RX: GLR c", text)
        self.assertIn("오류 발생 E2800", text)
        recorder.line("RX: GSTATE d")
        recorder.cancel("STOP")                                            # 닫을 때 남은 줄도 쓴다
        self.assertIn("RX: GSTATE d", path.read_text(encoding="utf-8-sig"))

    def test_sensor_summary_on_cycle_complete(self):
        session = self.module.session
        recorder = LongrunRecorder(("192.168.0.173", 8000), folder=lambda: self.folder)
        recorder.begin(session, "LR 2")
        session.track_longrun = True
        session.sensors = (1, 0, 1, 0, 1, 1, 0, 1, 0)
        session.longrun = (0, 2, 0, 0, 1)
        recorder.update(session)
        session.longrun = (1, 2, 1, 0, 1)
        recorder.update(session)
        recorder.flush()
        [path] = [p for p in self.files() if p.name.startswith("192.168.0.173_")]
        self.assertIn("센서 (1회 완료) CT=1 Z+(아래)=0 Z−(HOME)=1 YForward=0 YBack=1 "
                      "CapOpen=1 CapClose=0 BodyOpen=1 BodyClose=0", body(path))

    def test_unwritable_folder_reports_and_lr_still_starts(self):
        blocker = self.folder.parent / "file"
        blocker.write_text("x")
        self.panel.data_dir = lambda: blocker / "DATA"   # 파일 아래에는 폴더를 만들 수 없다
        self.module.recorder.folder = self.panel.data_dir
        self.assertTrue(self.panel.start_selected(0))
        self.assertEqual(self.module.client.commands[-1], "LR")
        self.assertTrue(any("기록 파일을 만들지 못했습니다" in line for line in self.logs))

    def test_rejected_lr_closes_file_with_reason(self):
        recorder = LongrunRecorder(("192.168.0.171", 8000), folder=lambda: self.folder)
        session = self.module.session
        recorder.begin(session, "LR 2")
        recorder.cancel("LR 전송 실패 · BUSY")
        [path] = [p for p in self.files() if p.name.startswith("192.168.0.171_")]
        self.assertIn("LR 전송 실패 · BUSY", body(path))
        self.assertFalse(recorder.active)

    def test_default_folder_is_next_to_exe_or_project(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(DATA_DIR_ENV, None)
            with patch.object(sys, "frozen", True, create=True), \
                 patch.object(sys, "executable", r"C:\Users\RND\Desktop\Vial Decapper.exe"):
                self.assertEqual(data_dir(), Path(r"C:\Users\RND\Desktop\DATA"))
            with patch.object(sys, "frozen", False, create=True):
                self.assertEqual(data_dir(), Path(__file__).resolve().parent.parent / "DATA")


if __name__ == "__main__":
    unittest.main()
