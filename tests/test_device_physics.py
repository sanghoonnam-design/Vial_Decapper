"""3D 강체 간섭 모델 시험: 부품끼리 뚫고 지나가지 않는지, 그리퍼가 닿는 곳에서 멈추는지."""
import itertools
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QLabel, QSlider, QWidget

from ui.device_model import (CONTACT_COLOR, build_device_parts, find_interference, parts_intersect,
                             parts_to_faces)
from ui.device_model_view import DeviceModelView
from ui.model_pose import ModelPose


def hits(*args, **kwargs):
    return find_interference(build_device_parts(*args, **kwargs))


def part(parts, name):
    return [p for p in parts if p.name == name]


class DevicePhysicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_holder_never_runs_into_the_front_ct_pillar(self):
        for y in (i / 20 for i in range(21)):
            with self.subTest(y=y):
                parts = build_device_parts(y, vial_present=True)
                self.assertEqual(hits(y, vial_present=True), [])
                pillar = part(parts, "CT 센서 기둥")[0]
                for moving in parts:
                    if moving.group in {"carriage", "vial", "cap"}:
                        self.assertFalse(parts_intersect(moving, pillar), moving.name)

    def test_normal_operating_poses_have_no_interference(self):
        # 헤드가 캡 높이(z 0.9 이상)일 때는 Y Back에서만 작업한다. 그 밖의 모든 자세가 간섭 없어야 한다.
        grid = (0, 0.1, 0.25, 0.5, 0.75, 0.9, 1)
        for y, z, r, cap, body, vial, held in itertools.product(
                grid, grid, (0, 90, 200), (0, 0.7, 1), (0, 1), (False, True), (False, True)):
            if (held and not vial) or (z >= 0.9 and y > 0 and vial):
                continue
            found = hits(y, z_position=z, rotation_degrees=r, cap_gripper_position=cap,
                         body_gripper_position=body, vial_present=vial, cap_held=held)
            self.assertEqual(found, [], (y, z, r, cap, body, vial, held, [(a.name, b.name) for a, b in found]))

    def test_moving_y_with_the_head_at_cap_height_is_reported(self):
        found = hits(0.25, z_position=1, vial_present=True, cap_held=True, cap_gripper_position=0.7)
        self.assertTrue(found)
        self.assertTrue(any({a.group, b.group} & {"vial", "vial_neck"} for a, b in found))
        # 같은 상태라도 Y Back(중심이 맞음)에서는 캡이 나사 목에 체결되는 정상 자세다.
        self.assertEqual(hits(0, z_position=1, vial_present=True, cap_held=True, cap_gripper_position=0.7), [])

    def test_grippers_close_until_they_touch_what_they_hold(self):
        for y in (0, 0.05, 0.1):
            parts = build_device_parts(y, vial_present=True, body_gripper_position=1)
            jaws = [p for p in parts if p.group == "body_jaw"]
            vial = [p for p in parts if p.group == "vial"]
            self.assertFalse(any(parts_intersect(a, b) for a in jaws for b in vial))
        empty = part(build_device_parts(0, body_gripper_position=1), "바디 집게 패드")
        held = part(build_device_parts(0, body_gripper_position=1, vial_present=True), "바디 집게 패드")
        self.assertLess(abs(empty[1].center[0]), abs(held[1].center[0]))
        # 캡 그리퍼: 잡은 캡 표면에서 멈추고, 캡 높이까지 내려가 바이알 위 캡을 잡을 때도 같다.
        for pose in ({"cap_held": True}, {"z_position": 1}):
            parts = build_device_parts(0, vial_present=True, cap_gripper_position=1, rotation_degrees=33, **pose)
            pads = part(parts, "캡 그리퍼 패드")
            cap = part(parts, "캡")[0]
            self.assertFalse(any(parts_intersect(p, cap) for p in pads), pose)
            open_pads = part(build_device_parts(0, vial_present=True, rotation_degrees=33, **pose), "캡 그리퍼 패드")
            self.assertNotEqual([p.center for p in pads], [p.center for p in open_pads])

    def test_preview_slider_stops_at_contact_and_snaps_back(self):
        from ui.main_window import MainWindow
        window = MainWindow()
        self.addCleanup(window.close)
        visual = window.findChild(QWidget, "visual_area")
        self.assertEqual([w.text() for w in visual.findChildren(QLabel) if w.text() in {"Y축 이동", "Back", "Forward"}],
                         ["Y축 이동", "Back", "Forward"])
        self.assertFalse([w for w in visual.findChildren(QLabel) if "이송" in w.text()])
        slider = window.findChild(QSlider, "carriage_preview_slider")
        slider.setValue(100)                                   # 실제 기하: 앞 끝까지 막힘 없음
        self.assertEqual(slider.value(), 100)
        self.assertFalse(window.model_contact_label.isVisible() and window.model_contact_label.text())
        slider.setValue(0)

        def fake(parts):   # 시험용 장애물: 홀더가 절반 넘게 나가면 닿는다
            holder = part(parts, "홀더 받침")[0]
            return [(holder, holder)] if holder.center[2] < -37 - 65 * 0.5 else []
        with patch("ui.device_model_view.find_interference", side_effect=fake):
            slider.setValue(90)
        self.assertEqual(slider.value(), 49)
        self.assertIn("닿아서 멈춤", window.model_contact_label.text())
        self.assertAlmostEqual(window.device_model_view._shown["carriage"], 0.5, delta=0.01)

    def test_follow_marks_lasting_interference_in_red(self):
        view = DeviceModelView()
        self.addCleanup(view.close)
        texts = []
        view.contact_changed.connect(texts.append)
        safe = ModelPose(carriage=0, z=1, r_degrees=0, cap_grip=0.7, body_grip=0.7, vial_present=True, cap_held=True)
        view.set_device_pose(safe)
        view.settle()
        self.assertEqual(view.contact_text, "")
        crash = ModelPose(carriage=0.25, z=1, r_degrees=0, cap_grip=0.7, body_grip=0, vial_present=True, cap_held=True)
        view.set_device_pose(crash)
        view.settle()
        self.assertEqual(view.contact_text, "")               # 1초 지나기 전에는 표시하지 않는다
        self.assertTrue(view._contact_timer.isActive())
        view._show_contact()                                   # 1초 경과
        self.assertTrue(view.contact_text.startswith("3D 간섭"))
        self.assertTrue(any(color == CONTACT_COLOR for _, color in view._faces))
        view.set_device_pose(safe)
        view.settle()
        self.assertEqual(view.contact_text, "")
        self.assertFalse(any(color == CONTACT_COLOR for _, color in view._faces))
        self.assertEqual(texts[-1], "")
        self.assertTrue(any(text.startswith("3D 간섭") for text in texts))

    def test_faces_keep_colors_unless_highlighted(self):
        parts = build_device_parts(0)
        self.assertFalse(any(color == CONTACT_COLOR for _, color in parts_to_faces(parts)))
        self.assertEqual(sum(color == CONTACT_COLOR for _, color in parts_to_faces(parts, [parts[0]])), 6)


if __name__ == "__main__":
    unittest.main()
