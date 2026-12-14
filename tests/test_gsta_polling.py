"""2026-12-03: 앱의 자동 상태 조회를 GSTA로만 할 때(AUTO_STATUS_POLL)의 판정.

F/W 2026-12-03부터 동작 접수 즉시 busy=1이므로, 접수 응답 뒤 GSTA busy=0이면 완료·정지·오류로 끝난 것이다.
GSTA 응답: busy,enable,homed,error,error_code,isGripCap,isGripBody
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ui.device_session import AUTO_STATUS_POLL, DeviceSession
from ui.position_actions import PositionActions

IDLE = "GSTA 0,1,1,0,E0000,0,0"
BUSY = "GSTA 1,1,1,0,E0000,0,0"


class GstaPollingTests(unittest.TestCase):
    def setUp(self):
        self.clock = 0.0
        self.sent, self.errors = [], []
        self.s = DeviceSession(lambda text: self.sent.append(text) or True,
                               lambda: self.clock, self.errors.append, status_poll="GSTA")
        s = self.s
        s.start()
        for line in ("VERSION 1.0", "GSTA 0,1,1,0,E0000,0,0", "SPEED SPEED 100", "PCONFIG 1,35"):
            s.receive(line)
        self.assertEqual(self.sent[-1], "GSTA")          # PCONFIG 뒤 상태 확인도 GSTA
        s.receive(IDLE)
        s.receive("GSENSOR 1,0,1,1,0,1,0,1,0")           # CT 감지·대기 중 센서(DECAP 조건)
        # Z 리미트(7, 9, 10) mm, 소프트 리미트 사용(13)
        for offset, value in ((7, 200), (9, -200), (10, 200), (13, 1)):
            s.parameters[35 + offset] = value
        self.sent.clear()

    def poll(self, reply):
        """0.5초 주기 상태 조회 한 번: GSTA를 보내는지 보고 응답을 넣는다."""
        self.clock += 0.6
        self.s.tick()
        self.assertEqual(self.sent[-1], "GSTA")
        self.s.receive(reply)

    def test_app_default_is_gsta(self):
        self.assertEqual(AUTO_STATUS_POLL, "GSTA")
        self.assertTrue(self.s.gsta_only)

    def test_auto_poll_sends_only_gsta_and_typed_gstate_is_log_only(self):
        s = self.s
        for _ in range(3):
            self.poll(IDLE)
        self.clock += 0.6
        s.tick(sensors=True)
        s.receive(IDLE)
        s.tick(sensors=True)
        self.assertEqual(self.sent[-1], "GSENSOR")
        s.receive("GSENSOR 1,0,1,1,0,1,0,1,0")
        self.assertNotIn("GSTATE", self.sent)
        # 사용자가 직접 친 GSTATE: 응답은 받지만 판정 상태(GSTA 기준)는 바꾸지 않는다
        self.assertTrue(s.request("GSTATE"))
        s.receive("GSTATE 1,1,0,1,3,0,E0000,9,1")
        self.assertIsNone(s.pending)
        self.assertFalse(s.state.busy)
        self.assertTrue(s.can_move)

    def test_short_motion_finishes_on_first_idle_gsta_after_ack(self):
        s = self.s
        self.assertTrue(s.request("MOVE A Z 10"))
        s.receive("MOVE OK")
        self.assertEqual(self.sent[-1], "GSTA")          # 접수 응답 뒤 바로 GSTA
        s.receive(IDLE)                                  # 그 사이 이미 끝남(F/W 접수 즉시 busy=1)
        self.assertFalse(s.motion_wait)
        self.assertFalse(s.completion_unknown)
        self.assertEqual(s.motion_result, "완료")
        self.assertEqual(s.operation_text, "MOVE · 완료")
        self.assertFalse(self.errors)
        self.assertTrue(s.can_move)

    def test_decap_busy_pause_resume_then_error(self):
        s = self.s
        self.assertTrue(s.request("DECAP"))
        s.receive("DECAP DECAP")
        s.receive(BUSY)
        self.assertTrue(s.motion_wait)
        self.assertEqual(s.operation_text, "DECAP · 동작 중")
        self.assertTrue(s.can_pause())
        self.assertTrue(s.request("PAUSE"))
        s.receive("PAUSE pause")
        s.receive(BUSY)
        self.assertTrue(s.state.paused)
        self.assertEqual(s.operation_text, "일시정지 확인")
        self.assertTrue(s.can_pause(resume=True))
        self.assertTrue(s.request("RESUME"))
        s.receive("RESUME resume")
        s.receive(BUSY)
        self.assertFalse(s.state.paused)
        self.assertEqual(s.operation_text, "재개 확인")
        self.poll("GSTA 0,1,1,1,E2800,0,0")
        self.assertFalse(s.motion_wait)
        self.assertEqual(s.motion_result, "오류")
        self.assertEqual(s.operation_text, "DECAP · 오류")

    def test_pause_is_refused_outside_decap_cap_lr(self):
        s = self.s
        s.request("MOVE A Z 50")
        s.receive("MOVE OK")
        s.receive(BUSY)
        self.assertFalse(s.can_pause())

    def test_longrun_reaches_target_with_gsta_and_glr(self):
        s = self.s
        self.assertTrue(s.request("LR 2"))
        s.receive("LR LR")
        s.receive("GSTA 1,1,1,0,E0000,0,1")
        self.assertTrue(s.lr_entered)
        s.tick()
        self.assertEqual(self.sent[-1], "GLR")           # LR 접수만으로 진행 조회 시작
        s.receive("GLR 1,2,1,0,1")
        self.assertEqual(s.longrun, (1, 2, 1, 0, 1))
        self.poll("GSTA 0,1,1,0,E0000,0,1")              # LR 끝(busy=0)
        self.assertFalse(s.motion_wait)
        s.tick()
        self.assertEqual(self.sent[-1], "GLR")           # 최종 횟수
        s.receive("GLR 2,2,1,0,0")
        self.assertEqual(self.sent[-1], "GSTA")          # 그 뒤 대기 확인도 GSTA
        s.receive("GSTA 0,1,1,0,E0000,0,1")
        self.assertFalse(s.track_longrun)
        record = s.longrun_history[-1]
        self.assertEqual((record.result, record.count), ("목표 달성", 2))
        self.assertNotIn("GSTATE", self.sent)

    def test_longrun_stop_keeps_final_count(self):
        s = self.s
        self.assertTrue(s.request("LR"))
        s.receive("LR LR")
        s.receive("GSTA 1,1,1,0,E0000,0,1")
        s.tick()
        s.receive("GLR 3,0,0,0,1")
        self.assertTrue(s.request("STOP"))
        s.receive("STOP stop")
        s.receive("GSTA 0,1,1,0,E0000,0,0")
        self.assertFalse(s.stop_wait)
        self.assertEqual(s.motion_result, "STOP")
        s.tick()
        self.assertEqual(self.sent[-1], "GLR")
        s.receive("GLR 3,0,0,0,0")
        s.receive("GSTA 0,1,1,0,E0000,0,0")
        record = s.longrun_history[-1]
        self.assertEqual((record.result, record.count), ("STOP", 3))

    def test_longrun_error_is_recorded(self):
        s = self.s
        s.request("LR 5")
        s.receive("LR LR")
        s.receive("GSTA 1,1,1,0,E0000,0,1")
        self.poll("GSTA 0,1,1,1,E2800,0,1")
        s.tick()
        s.receive("GLR 1,5,0,0,0")
        s.receive("GSTA 0,1,1,1,E2800,0,1")
        record = s.longrun_history[-1]
        self.assertEqual((record.result, record.count, record.error_code), ("오류", 1, "E2800"))

    def test_longrun_error_before_any_busy_gsta_still_reads_final_count(self):
        # 2026-12-07 점검: 접수 뒤 첫 GSTA가 이미 오류(GSTA 한 번 사이에 E2820 등)여도
        # LR은 시작된 것이므로 '최종 횟수 미확인'으로 끝내지 않고 GLR로 횟수를 읽는다.
        s = self.s
        s.request("LR 3")
        s.receive("LR LR")
        self.poll("GSTA 0,1,1,1,E2820,0,0")
        self.assertTrue(s.lr_entered)
        s.tick()
        self.assertEqual(self.sent[-1], "GLR")
        s.receive("GLR 0,3,0,0,0")
        s.receive("GSTA 0,1,1,1,E2820,0,0")
        record = s.longrun_history[-1]
        self.assertEqual((record.result, record.count, record.error_code), ("오류", 0, "E2820"))

    def test_position_actions_advance_on_gsta_completion(self):
        s = self.s
        actions = PositionActions(s)
        self.assertTrue(actions.ready())
        self.assertTrue(actions.origin())
        self.assertEqual(self.sent[-1], "MOVE A Z 0")
        s.receive("MOVE OK")
        actions.tick()
        s.receive(BUSY)
        actions.tick()
        self.assertTrue(actions.active)
        self.poll(IDLE)
        actions.tick()
        self.assertFalse(actions.active)
        self.assertEqual(s.operation_text, "원점 이동 · 이동 완료")

    def test_caplr_cycles_with_gsta(self):
        s = self.s
        actions = PositionActions(s)
        self.assertTrue(actions.cap_grip_cycle(dwell=1))
        self.assertEqual(self.sent[-1], "CGRIP 1")
        s.receive("CGRIP OK")
        s.receive("GSTA 0,1,1,0,E0000,1,0")              # CGRIP은 F/W가 바로 끝낸다
        actions.tick()
        self.assertEqual(actions.phase, "grip_wait")
        self.poll("GSTA 0,1,1,0,E0000,1,0")
        actions.tick()
        self.poll("GSTA 0,1,1,0,E0000,1,0")
        actions.tick()
        self.assertEqual(self.sent[-1], "CGRIP 0")
        s.receive("CGRIP OK")
        s.receive("GSTA 0,1,1,0,E0000,0,0")
        actions.tick()
        self.assertEqual(actions.cycles, 1)


if __name__ == "__main__":
    unittest.main()
