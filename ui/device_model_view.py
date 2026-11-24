"""Small orthographic mesh viewer; no OpenGL context or render loop required."""

from math import cos, sin, radians, sqrt

from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from ui.device_model import (build_device_parts, describe_interference, find_interference,
                             parts_to_faces)


# 따라가기 중 화면이 목표값으로 다가가는 비율(30 ms마다). 약 0.3초면 거의 도착한다.
ANIMATION_STEP = 0.3
ANIMATION_INTERVAL_MS = 30
NUMERIC_JOINTS = ("carriage", "z", "r", "cap", "body")
SNAP = {"carriage": 0.002, "z": 0.002, "r": 0.3, "cap": 0.005, "body": 0.005}
CONTACT_HOLD_MS = 1000   # 따라가기 중 이 시간 넘게 이어진 간섭만 표시(센서 갱신 시차로 생기는 순간 겹침 제외)


def _parts_for(values, flags):
    return build_device_parts(
        values["carriage"], z_position=values["z"], rotation_degrees=values["r"],
        cap_gripper_position=values["cap"], body_gripper_position=values["body"], **flags)


class DeviceModelView(QWidget):
    contact_changed = Signal(str)   # 간섭 안내 문구(없으면 빈 문자열)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('device_model_view')
        self.setMinimumSize(180, 240)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip('드래그: 회전 · 휠: 확대/축소 · 더블클릭: 기본 시점')
        # 미리보기(슬라이더·체크박스) 값과, 장비를 따라갈 때의 목표값·화면값을 따로 둔다.
        self._preview = {"carriage": 0.0, "z": 0.0, "r": 0.0, "cap": 0.0, "body": 0.0}
        self._target = dict(self._preview)
        self._shown = dict(self._preview)
        self._flags = {}
        self._following = False
        self._animation = QTimer(self)
        self._animation.setInterval(ANIMATION_INTERVAL_MS)
        self._animation.timeout.connect(self._animate)
        self._contact_timer = QTimer(self, singleShot=True, interval=CONTACT_HOLD_MS)
        self._contact_timer.timeout.connect(self._show_contact)
        self.contact_text = ""
        self._last_position = None
        self._mesh_key = None
        self._faces = []
        self._redraw_mesh()
        self.reset_view()

    def reset_view(self):
        self.yaw, self.pitch, self.zoom = -32.0, -16.0, 1.0
        self.update()

    # ----- 미리보기: 장비에 명령을 보내지 않고 화면만 바꾼다 -----
    def _preview_blocked(self, joint, value):
        values = dict(self._preview, **{joint: value})
        return find_interference(_parts_for(values, {}))

    def _set_preview(self, joint, value):
        """미리보기 관절을 옮긴다. 부품이 닿으면 닿기 직전에서 멈추고 실제로 옮긴 값을 돌려준다."""
        start = self._preview[joint]
        hits = self._preview_blocked(joint, value) if value != start else []
        accepted = value
        if hits:
            low, high = start, value       # start는 간섭 없는 자세
            for _ in range(14):
                middle = (low + high) / 2
                if self._preview_blocked(joint, middle):
                    high = middle
                else:
                    low = middle
            accepted = low
            self.contact_text = f"닿아서 멈춤: {describe_interference(hits)}"
        else:
            self.contact_text = ""
        self._preview[joint] = accepted
        if not self._following:
            self._shown[joint] = self._target[joint] = accepted
            self._redraw_mesh()
            self.contact_changed.emit(self.contact_text)
        return accepted

    def set_carriage_position(self, percent):
        """Change only the illustrative carriage; this never sends device commands."""
        return round(self._set_preview("carriage", percent / 100) * 100, 6)

    def set_z_position(self, percent):
        return round(self._set_preview("z", percent / 100) * 100, 6)

    def set_rotation_degrees(self, degrees):
        return self._set_preview("r", degrees)

    def set_cap_gripper_closed(self, closed):
        return self._set_preview("cap", 1.0 if closed else 0.0) > 0

    def set_body_gripper_closed(self, closed):
        return self._set_preview("body", 1.0 if closed else 0.0) > 0

    # ----- 장비 따라가기 -----
    @property
    def following(self):
        return self._following

    def set_device_pose(self, pose):
        """pose(ModelPose)를 따라 움직인다. None이면 미리보기 값으로 돌아간다."""
        if pose is None:
            if self._following:
                self._following = False
                self._animation.stop()
                self._flags = {}
                self._shown = dict(self._preview)
                self._target = dict(self._preview)
                self.contact_text = ""
                self._redraw_mesh()
                self.contact_changed.emit("")
            return
        first = not self._following
        self._following = True
        values = {"carriage": pose.carriage, "z": pose.z, "r": pose.r_degrees,
                  "cap": pose.cap_grip, "body": pose.body_grip}
        for joint, value in values.items():
            if value is not None:
                self._target[joint] = value
        if first:
            self._shown = dict(self._target)  # 처음에는 바로 맞춘다(R이 여러 바퀴 헛돌지 않게)
        self._flags = {"vial_present": pose.vial_present, "cap_held": pose.cap_held,
                       "vial_sensor": pose.vial_sensor, "z_upper_limit": pose.z_upper_limit,
                       "z_lower_limit": pose.z_lower_limit}
        if self._shown != self._target:
            if not self._animation.isActive():
                self._animation.start()
        self._redraw_mesh()

    def settle(self):
        """애니메이션을 끝까지 진행한다(시험·즉시 표시용)."""
        self._animation.stop()
        self._shown = dict(self._target)
        self._redraw_mesh()

    def _animate(self):
        done = True
        for joint in NUMERIC_JOINTS:
            difference = self._target[joint] - self._shown[joint]
            if abs(difference) <= SNAP[joint]:
                self._shown[joint] = self._target[joint]
            else:
                self._shown[joint] += difference * ANIMATION_STEP
                done = False
        if done:
            self._animation.stop()
        self._redraw_mesh()

    def _redraw_mesh(self, force=False):
        shown = self._shown
        key = (tuple(shown[joint] for joint in NUMERIC_JOINTS), tuple(sorted(self._flags.items())))
        if key == self._mesh_key and not force:
            return
        self._mesh_key = key
        parts = _parts_for(shown, self._flags)
        hits = find_interference(parts) if self._following else []
        highlight = ()
        if not hits:
            self._contact_timer.stop()
            if self._following and self.contact_text:
                self.contact_text = ""
                self.contact_changed.emit("")
        elif self.contact_text.startswith("3D 간섭"):
            # 이미 알린 간섭은 이어지는 동안 바로 칠하고 문구를 갱신한다.
            highlight = [part for pair in hits for part in pair]
            text = f"3D 간섭: {describe_interference(hits)}"
            if text != self.contact_text:
                self.contact_text = text
                self.contact_changed.emit(text)
        elif not self._contact_timer.isActive():
            self._contact_timer.start()
        self._faces = parts_to_faces(parts, highlight)
        self.update()

    def _show_contact(self):
        """간섭이 CONTACT_HOLD_MS 넘게 이어지면 부품을 빨갛게 칠하고 알린다."""
        if not self._following:
            return
        self.contact_text = "3D 간섭: …"     # 아래 다시 그리기에서 실제 부품 이름으로 바뀐다
        self._redraw_mesh(force=True)
        if self.contact_text == "3D 간섭: …":   # 그사이 간섭이 풀렸다
            self.contact_text = ""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        background = QLinearGradient(0, 0, self.width(), self.height())
        background.setColorAt(0, QColor("#162d3f"))
        background.setColorAt(1, QColor("#0a1521"))
        painter.fillRect(self.rect(), background)
        scale = min(self.width()/320, self.height()/430) * self.zoom
        yaw, pitch = radians(self.yaw), radians(self.pitch)
        cy, sy, cp, sp = cos(yaw), sin(yaw), cos(pitch), sin(pitch)

        def rotate(point):
            x, y, z = point
            y -= 167
            x, z = x * cy + z * sy, -x * sy + z * cy
            return x, y * cp - z * sp, y * sp + z * cp

        def project(point):
            return QPointF(self.width()/2 + point[0]*scale,
                           self.height()/2 - point[1]*scale)

        # Draw the floor first; it is deliberately outside the equipment mesh.
        painter.setPen(QPen(QColor("#294553"), 1))
        for offset in range(-140, 141, 28):
            for start, end in (((offset,-8,-140),(offset,-8,140)),
                               ((-140,-8,offset),(140,-8,offset))):
                painter.drawLine(project(rotate(start)), project(rotate(end)))

        transformed = [(tuple(rotate(point) for point in points), color)
                       for points, color in self._faces]
        # Orthographic painter ordering is sufficient for these simple solid parts.
        transformed.sort(key=lambda face: sum(p[2] for p in face[0])/len(face[0]), reverse=True)
        for points, color in transformed:
            a, b, c = points[:3]
            u = tuple(b[i]-a[i] for i in range(3))
            v = tuple(c[i]-a[i] for i in range(3))
            normal = (u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])
            length = sqrt(sum(n*n for n in normal)) or 1
            light = .58 + .42*abs(sum(n*l for n, l in zip(normal, (-.35,.65,-.67)))/length)
            base = QColor(color)
            shade = QColor(*(min(255, int(channel*light)) for channel in (base.red(),base.green(),base.blue())))
            painter.setBrush(shade)
            painter.setPen(QPen(shade.darker(140), .65))
            painter.drawPolygon(QPolygonF([project(p) for p in points]))
        painter.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._last_position = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._last_position is not None and event.buttons() & Qt.MouseButton.LeftButton:
            delta = event.position() - self._last_position
            self.yaw = (self.yaw + delta.x()*.5) % 360
            self.pitch = max(-75, min(75, self.pitch + delta.y()*.4))
            self._last_position = event.position()
            self.update()
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._last_position = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        steps = max(-10, min(10, event.angleDelta().y()/120))
        self.zoom = max(.55, min(2.5, self.zoom * 1.12**steps))
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset_view()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)
