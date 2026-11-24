import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QSlider
from unittest.mock import Mock

from ui.device_model_view import DeviceModelView
from ui.device_model import HEAD_TRAVEL, build_device_mesh


class DeviceModelViewTests(unittest.TestCase):
    def test_z_preview_translates_only_the_head(self):
        raised = build_device_mesh(z_position=0)
        lowered = build_device_mesh(z_position=1)
        changed = [(before, after) for (before, _), (after, _) in zip(raised, lowered)
                   if before != after]
        self.assertTrue(changed)
        self.assertLess(len(changed), len(raised))
        for before, after in changed:
            for (x0, y0, z0), (x1, y1, z1) in zip(before, after):
                self.assertEqual((x0, z0), (x1, z1))
                self.assertEqual(y1 - y0, -HEAD_TRAVEL)  # 캡 옆 위치에서 캡 높이
        self.assertEqual(build_device_mesh(z_position=2), lowered)

    def test_preview_sliders_and_gripper_apply_independent_motion(self):
        from ui.main_window import MainWindow
        window = MainWindow()
        self.addCleanup(window.close)
        window.command_client.send_command = Mock()
        window.serial_client.send_command = Mock()
        view = window.device_model_view
        angle = window.findChild(QSlider, 'r_preview_slider')
        height = window.findChild(QSlider, 'z_preview_slider')
        grip = window.findChild(QCheckBox, 'cap_gripper_preview_check')
        limits = window.findChild(QLabel, 'z_limit_preview_status')
        self.assertIsNotNone(limits)
        self.assertEqual(limits.text(), 'Z 리미트 · 상한')
        initial = view.grab().toImage()
        angle.setValue(31)
        rotated = view.grab().toImage()
        self.assertNotEqual(rotated, initial)
        height.setValue(50)
        self.assertEqual(limits.text(), 'Z 리미트 · 미감지')
        height.setValue(height.maximum())
        self.assertEqual(limits.text(), 'Z 리미트 · 하한')
        lowered = view.grab().toImage()
        self.assertNotEqual(lowered, rotated)
        grip.setChecked(True)
        self.assertNotEqual(view.grab().toImage(), lowered)
        grip.setChecked(False)
        self.assertEqual(view.grab().toImage(), lowered)
        body = window.findChild(QCheckBox, 'body_gripper_preview_check')
        self.assertIsNotNone(body)
        body.setChecked(True)
        self.assertNotEqual(view.grab().toImage(), lowered)
        body.setChecked(False)
        self.assertEqual(view.grab().toImage(), lowered)
        window.command_client.send_command.assert_not_called()
        window.serial_client.send_command.assert_not_called()

    def test_body_gripper_is_fixed_under_the_spindle_and_closes_sideways(self):
        # Renode 3D와 같이 기둥에 고정된 팔: 홀더(Y)와 함께 움직이지 않고 좌우로만 닫힌다.
        opened = build_device_mesh(0.5)
        closed = build_device_mesh(0.5, body_gripper_position=1)
        changed = [(before, after) for (before, _), (after, _) in zip(opened, closed)
                   if before != after]
        self.assertEqual(len(changed), 4 * 6)  # 양쪽 집게의 몸체와 패드
        for before, after in changed:
            for (x0, y0, z0), (x1, y1, z1) in zip(before, after):
                self.assertEqual((y0, z0), (y1, z1))
                self.assertLess(abs(x1), abs(x0))
        jaws = {tuple(points) for points, _ in closed} - {tuple(points) for points, _ in opened}
        moved = {tuple(points) for points, _ in build_device_mesh(1, body_gripper_position=1)}
        self.assertTrue(jaws <= moved)

    def test_body_gripper_stops_on_a_seated_vial(self):
        # 공압 집게: 바이알이 있으면 끝까지 닫히지 않고 몸통에 닿은 곳에서 멈춘다.
        empty = build_device_mesh(0, body_gripper_position=1)
        seated = build_device_mesh(0, body_gripper_position=1, vial_present=True)
        self.assertNotEqual(empty, seated)
        self.assertEqual(seated, build_device_mesh(0, body_gripper_position=0.95, vial_present=True))

    def test_held_cap_moves_with_head_and_open_vial_shows_its_neck(self):
        on_vial = build_device_mesh(0, vial_present=True)
        held = build_device_mesh(0, vial_present=True, cap_held=True)
        lowered = build_device_mesh(0, vial_present=True, cap_held=True, z_position=1)
        self.assertNotEqual(on_vial, held)
        self.assertNotEqual(held, lowered)
        self.assertNotEqual(build_device_mesh(0, vial_sensor=True), build_device_mesh(0))
        self.assertNotEqual(build_device_mesh(0, z_upper_limit=True), build_device_mesh(0))

    def test_carriage_travel_only_translates_lower_parts_front_to_back(self):
        rear = build_device_mesh(0)
        front = build_device_mesh(1)
        moving = []
        fixed = []
        for (before, color), (after, other_color) in zip(rear, front):
            self.assertEqual(color, other_color)
            if before == after:
                fixed.extend(before)
            else:
                moving.extend(before)
                for a, b in zip(before, after):
                    self.assertEqual(a[:2], b[:2])
                    self.assertAlmostEqual(b[2] - a[2], -65)
        self.assertTrue(moving)
        self.assertTrue(fixed)
        self.assertLess(max(p[1] for p in moving), 190)
        self.assertEqual(build_device_mesh(-1), rear)
        self.assertEqual(build_device_mesh(2), front)

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_drag_changes_render_and_double_click_restores_view(self):
        view = DeviceModelView()
        self.addCleanup(view.close)
        view.resize(400, 600)
        view.show()
        self.app.processEvents()
        original = view.grab().toImage()
        QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(100, 100))
        QTest.mouseMove(view, QPoint(180, 130))
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(180, 130))
        self.assertNotEqual(original, view.grab().toImage())
        QTest.mouseDClick(view, Qt.MouseButton.LeftButton, pos=QPoint(180, 130))
        self.assertEqual(original, view.grab().toImage())

    def test_wheel_changes_render_and_extreme_input_remains_bounded(self):
        view = DeviceModelView()
        self.addCleanup(view.close)
        view.resize(400, 600)
        original = view.grab().toImage()
        def scroll(delta):
            event = QWheelEvent(QPointF(100, 100), QPointF(100, 100), QPoint(),
                                QPoint(0, delta), Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(view, event)
        scroll(120)
        self.assertNotEqual(original, view.grab().toImage())
        for _ in range(20):
            scroll(12000)
        maximum = view.grab().toImage()
        scroll(12000)
        self.assertEqual(maximum, view.grab().toImage())
        for _ in range(20):
            scroll(-12000)
        minimum = view.grab().toImage()
        scroll(-12000)
        self.assertEqual(minimum, view.grab().toImage())
        self.assertNotEqual(maximum, minimum)

    def test_preview_slider_moves_model_without_sending_machine_commands(self):
        from ui.main_window import MainWindow
        window = MainWindow()
        self.addCleanup(window.close)
        window.command_client.send_command = Mock()
        window.serial_client.send_command = Mock()
        slider = window.findChild(QSlider, 'carriage_preview_slider')
        self.assertIsNotNone(slider)
        view = window.device_model_view
        before = view.grab().toImage()
        slider.setValue(slider.maximum())
        self.assertNotEqual(before, view.grab().toImage())
        window.command_client.send_command.assert_not_called()
        window.serial_client.send_command.assert_not_called()
