from datetime import datetime
from pathlib import Path
import ipaddress
import re

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QIcon
from PySide6.QtNetwork import QAbstractSocket
from PySide6.QtWidgets import (
    QFrame,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QGridLayout,
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QDoubleSpinBox,
    QHeaderView,
    QTableWidget,
    QAbstractItemView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtSerialPort import QSerialPortInfo

from ui.branding import asset_path
from ui.command_wire import ResponseStream
from ui.device_controls import DeviceControls
from ui.device_session import AUTO_STATUS_POLL, DeviceSession, PARAMETERS, TEACH_OFFSETS, wire_value_issue
from ui.device_telemetry import axis_text, decimal_input
from ui.serial_command_client import SerialCommandClient
from ui.device_model_view import DeviceModelView
from ui.tcp_command_client import TcpCommandClient
from ui.longrun_panel import LongrunPanel, MODULE_PRESETS
from ui.position_actions import CAPLR_DWELL_SECONDS, PositionActions
from ui.theme import WINDOW_STYLE


DEFAULT_BOARD_IP = "192.168.0.170"
BOARD_TCP_PORT = 8000
RENODE_BOARD_IP = "192.168.0.1"
RENODE_TCP_ENDPOINT = ("127.0.0.1", 18200)
# 끝나면 현재 위치를 자동으로 한 번 읽는 동작(축 위치를 바꾸는 명령만; DECAP/CAP·LR·그리퍼는 제외)
AUTO_READ_MOTIONS = {"HOME", "ORG", "READY", "MOVE"}
# 자동 조회 로그 탭(2026-12-03 사용자 요청): 모든 줄은 '전체' 탭에, 같은 줄을 명령별 탭에 한 번 더 넣는다.
POLL_TABS = ("GSTA", "GPOS", "GSENSOR", "GLR", "기타")
POLL_TAB_OF = {"GSTA": "GSTA", "ST": "GSTA", "GPOS": "GPOS", "GSENSOR": "GSENSOR",
               "GLR": "GLR", "LRCOUNT": "GLR"}   # LR 사이클 완료 알림은 진행 횟수라 GLR 탭에
_POLL_NAME = re.compile(r"\b(?:TX|RX): ([A-Za-z?]+)")


def poll_tab(message):
    """자동 조회 로그 한 줄이 들어갈 명령별 탭 이름(VERSION·PCONFIG·PL·PGET·GERD 등은 '기타')."""
    match = _POLL_NAME.search(message)
    return POLL_TAB_OF.get(match[1].upper(), "기타") if match else "기타"


class MainWindow(DeviceControls, QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Vial Decapper")
        self.setMinimumSize(1000, 820)
        self.setStyleSheet(WINDOW_STYLE)

        self.command_client = TcpCommandClient(self)
        self.serial_client = SerialCommandClient(self)
        self._responses = {
            source: ResponseStream(lambda source=source: self._log_error(
                f"[{source}] RX line exceeded 64 KiB; discarding until newline."))
            for source in ("TCP", "UART")
        }
        self.command_client.connected.connect(self._on_connected)
        self.command_client.disconnected.connect(self._on_disconnected)
        self.command_client.received.connect(lambda data: self._log_received(data, "TCP"))
        self.command_client.sent.connect(lambda data: self._log_sent(data, "TCP"))
        self.command_client.error.connect(lambda message: self._log_error(f"[TCP] {message}"))
        self.serial_client.connected.connect(self._on_uart_connected)
        self.serial_client.disconnected.connect(self._on_uart_disconnected)
        self.serial_client.received.connect(lambda data: self._log_received(data, "UART"))
        self.serial_client.sent.connect(lambda data: self._log_sent(data, "UART"))
        self.serial_client.error.connect(lambda message: self._log_error(f"[UART] {message}"))

        self.sessions = {
            source: DeviceSession(lambda command, source=source: self._send_to_route(source, command),
                                  report=lambda message, source=source: self._log_error(f"[{source}] {message}"),
                                  status_poll=AUTO_STATUS_POLL)
            for source in ("TCP", "UART")
        }
        self.position_actions = {source: PositionActions(session,
            report=lambda message, source=source: self._append_log(f"[{source}] {message}"))
            for source, session in self.sessions.items()}
        self._primed_routes = set()
        # 자동 조회 응답을 기다리는 순간 누른 명령: 그 응답 직후 보낸다(경로별 1개).
        self._deferred_commands = {}
        # PL ROAD: 엑셀 PL 값을 한 항목씩 RAM에 적용하는 진행 상태(경로별 1개)와 마지막으로 연 파일
        self.pl_road_runs = {}
        self.pl_road_path = None
        self._displayed_speed = None
        self._displayed_parameter = None
        self._teaching_read = None
        self._move_auto_read = None   # (경로, 세션): HOME·ORG·READY·MOVE가 끝나면 현재 위치를 자동으로 읽는다
        self._rel_move_after_read = None   # (경로, 세션, 축, 값, 전송값): 위치를 읽은 뒤 이어서 보낼 REL MOVE
        self.setMenuWidget(self._create_connection_bar())
        self.setCentralWidget(self._create_workspace())
        self.session_timer = QTimer(self)
        self.session_timer.setInterval(100)
        self.session_timer.timeout.connect(self._tick_sessions)
        self.session_timer.start()
        self._refresh_device_controls()

    def _create_workspace(self) -> QWidget:
        workspace = QWidget()
        layout = QVBoxLayout(workspace)
        layout.setContentsMargins(14, 0, 14, 14)
        layout.setSpacing(8)

        separator = QFrame()
        separator.setObjectName("connection_separator")
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setFrameShadow(QFrame.Shadow.Plain)
        separator.setFixedHeight(1)
        layout.addWidget(separator)

        content_splitter = QSplitter(Qt.Orientation.Horizontal)
        content_splitter.setObjectName("content_splitter")

        visual_area = QGroupBox("Vial Decapper Image")
        visual_area.setObjectName("visual_area")
        visual_layout = QVBoxLayout(visual_area)
        self.device_model_view = DeviceModelView()
        visual_layout.addWidget(self.device_model_view, 1)

        preview_row = QHBoxLayout()
        preview_row.addWidget(QLabel("Y축 이동"))
        preview_row.addWidget(QLabel("Back"))
        carriage_slider = self.carriage_slider = QSlider(Qt.Orientation.Horizontal)
        carriage_slider.setObjectName("carriage_preview_slider")
        carriage_slider.setRange(0, 100)
        carriage_slider.setAccessibleName("Y축 Back/Forward 위치 미리보기")
        carriage_slider.setToolTip("Y축 미리보기 · 실제 장비는 움직이지 않습니다")
        carriage_slider.valueChanged.connect(
            lambda value: self._apply_preview_slider(carriage_slider, self.device_model_view.set_carriage_position(value)))
        preview_row.addWidget(carriage_slider, 1)
        preview_row.addWidget(QLabel("Forward"))
        visual_layout.addLayout(preview_row)

        self.model_preview_controls = [carriage_slider]
        head_preview = QGridLayout()
        self.z_limit_preview_status = QLabel("Z 리미트 · 상한")
        self.z_limit_preview_status.setObjectName("z_limit_preview_status")
        self.z_limit_preview_status.setToolTip("화면의 Z축 상·하한 센서 미리보기")
        for column, (label, name, maximum, motor, update) in enumerate((
            ("Z축 하강", "z_preview_slider", 100, "PKP235D15A-R2EL", self._set_z_preview),
            ("R축 회전", "r_preview_slider", 360, "PKP223U09A-SG36", self.device_model_view.set_rotation_degrees),
        )):
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setObjectName(name)
            slider.setRange(0, maximum)
            slider.setAccessibleName(f"{label} 미리보기")
            slider.setToolTip(f"{label} 미리보기 · {motor}")
            slider.valueChanged.connect(update)
            self.model_preview_controls.append(slider)
            setattr(self, name, slider)
            head_preview.addWidget(QLabel(label), 0, 2 * column)
            head_preview.addWidget(slider, 0, 2 * column + 1)
            head_preview.setColumnStretch(2 * column + 1, 1)
        cap_gripper_check = QCheckBox("캡 그리퍼 닫기")
        cap_gripper_check.setObjectName("cap_gripper_preview_check")
        cap_gripper_check.setToolTip("공압 캡 그리퍼 개폐 미리보기")
        cap_gripper_check.toggled.connect(
            lambda closed: self._apply_preview_check(cap_gripper_check, self.device_model_view.set_cap_gripper_closed(closed)))
        head_preview.addWidget(cap_gripper_check, 1, 0, 1, 2)
        head_preview.addWidget(self.z_limit_preview_status, 1, 2, 1, 2)
        body_gripper_check = QCheckBox("바디 그리퍼 닫기")
        body_gripper_check.setObjectName("body_gripper_preview_check")
        body_gripper_check.setToolTip("공압 바디 그리퍼 개폐 미리보기")
        body_gripper_check.toggled.connect(
            lambda closed: self._apply_preview_check(body_gripper_check, self.device_model_view.set_body_gripper_closed(closed)))
        head_preview.addWidget(body_gripper_check, 2, 0, 1, 2)
        self.model_preview_controls += [cap_gripper_check, body_gripper_check]
        visual_layout.addLayout(head_preview)

        # 상단에서 장비 한 대에 연결되어 있으면 3D가 그 장비의 Z/R 좌표와 센서를 따라 움직인다(Longrun 탭 제외).
        self.live_model_check = QCheckBox("연결 장비 동작 따라가기 · 읽기 전용")
        self.live_model_check.setObjectName("live_model_check")
        self.live_model_check.setChecked(True)
        self.live_model_check.setToolTip("연결된 장비의 GPOS Z/R · GSENSOR · GSTA 값을 읽어 3D에 표시합니다. "
                                         "명령은 보내지 않으며 Longrun 탭에서는 따라가지 않습니다.")
        self.live_model_check.toggled.connect(self._refresh_device_controls)
        visual_layout.addWidget(self.live_model_check)
        # 부품끼리 닿을 때 안내: 미리보기는 닿기 직전에서 멈추고, 따라가기는 1초 넘게 겹치면 빨갛게 표시한다.
        self.model_contact_label = QLabel("")
        self.model_contact_label.setObjectName("model_contact_label")
        self.model_contact_label.setWordWrap(True)
        self.model_contact_label.setStyleSheet("color: #e0524d;")
        self.model_contact_label.hide()
        self.device_model_view.contact_changed.connect(self._show_model_contact)
        visual_layout.addWidget(self.model_contact_label)

        self.live_model_label = self._compact_label("Y / 캡: 확인 안 됨")
        self.live_model_label.hide()
        visual_layout.addWidget(self.live_model_label)

        visual_caption = QLabel("연결 전: 미리보기 조작은 화면에만 적용 · 연결 후: 장비 동작을 따라 움직임")
        visual_caption.setWordWrap(True)
        visual_caption.setObjectName("visual_caption")
        visual_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        visual_layout.addWidget(visual_caption)
        content_splitter.addWidget(visual_area)

        right_splitter = QSplitter(Qt.Orientation.Vertical)
        right_splitter.setObjectName("right_splitter")

        right_splitter.addWidget(self._create_teaching_point_area())
        # 아래쪽은 자동 조회 로그(왼쪽)와 직접 보낸 명령 로그(오른쪽)를 1:1로 나눈다
        # (2026-12-03: 자동 조회에 명령별 탭을 두면서 2:3에서 넓힘).
        log_splitter = self.log_splitter = QSplitter(Qt.Orientation.Horizontal)
        log_splitter.setObjectName("log_splitter")
        log_splitter.addWidget(self._create_polling_area())
        log_splitter.addWidget(self._create_command_area())
        log_splitter.setStretchFactor(0, 1)
        log_splitter.setStretchFactor(1, 1)
        log_splitter.setChildrenCollapsible(False)
        log_splitter.setSizes([500, 500])
        right_splitter.addWidget(log_splitter)

        content_splitter.addWidget(right_splitter)
        content_splitter.setStretchFactor(0, 1)
        content_splitter.setStretchFactor(1, 1)
        content_splitter.setSizes([500, 500])
        right_splitter.setStretchFactor(0, 1)
        right_splitter.setStretchFactor(1, 1)
        right_splitter.setChildrenCollapsible(False)
        right_splitter.setSizes([600, 400])
        # Apply the ratio after Qt has calculated the actual page minimum sizes.
        QTimer.singleShot(0, lambda: right_splitter.setSizes(
            [int(right_splitter.height()*0.6), int(right_splitter.height()*0.4)]))
        layout.addWidget(content_splitter)

        return workspace

    def _create_teaching_point_area(self) -> QWidget:
        input_area = QGroupBox("Teaching && Motion")
        input_area.setObjectName("input_area")
        outer = QVBoxLayout(input_area)
        outer.setContentsMargins(8, 16, 8, 8)
        outer.setSpacing(4)
        self.motion_buttons = []
        self.device_state_label = QLabel("연결 후 장비 상태를 확인합니다.")
        self.device_state_label.setObjectName("device_state")
        self.device_state_label.setWordWrap(False)
        self.device_state_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.device_state_label.setMinimumHeight(24)
        outer.addWidget(self.device_state_label)
        self.device_detail_label = QLabel("")
        self.device_detail_label.setObjectName("device_fault")
        self.device_detail_label.setTextFormat(Qt.TextFormat.PlainText)
        self.device_detail_label.setWordWrap(True)
        self.device_detail_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        outer.addWidget(self.device_detail_label)
        controls = QHBoxLayout()
        controls.setSpacing(5)
        for title, command in (("정지 · STOP", "STOP"), ("일시정지", "PAUSE"), ("재개", "RESUME")):
            button = self._motion_button(title, command)
            button.setProperty("danger", command == "STOP")
            controls.addWidget(button, 2 if command == "STOP" else 1)
        for title, name, command in (("오류 상세", "device_error", "GERD"),
                ("오류 해제", "device_clear", "CLR")):
            button = self._action_button(title, name, lambda checked=False, command=command: self._send_motion_command(command))
            button.setProperty("device_command", command)
            controls.addWidget(button, 1)
        outer.addLayout(controls)
        self.motion_tabs = QTabWidget()
        self.motion_tabs.setObjectName("motion_tabs")
        outer.addWidget(self.motion_tabs)

        def page(title):
            content = QWidget()
            content.setObjectName("motion_page")
            content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            rows = QVBoxLayout(content)
            rows.setContentsMargins(8, 8, 8, 8)
            rows.setSpacing(4)
            self.motion_tabs.addTab(content, title)
            return rows

        def command_row(rows, title, commands):
            row = QHBoxLayout()
            row.addWidget(QLabel(title))
            for label, command in commands:
                button = self._motion_button(label, command)
                if len(commands) > 2:
                    button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                row.addWidget(button)
            rows.addLayout(row)
            return row

        automatic = page("Test")
        automatic.setSpacing(2)
        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(2)
        grid.setColumnMinimumWidth(0, 58)
        for column in range(1, 5):
            grid.setColumnStretch(column, 1)
        automatic.addLayout(grid)

        def test_button(button):
            button.setFixedHeight(30)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.setStyleSheet("font-size:12px; padding:3px 4px;")
            return button

        def test_row(index, title, commands):
            grid.addWidget(QLabel(title), index, 0)
            for column, (caption, command) in enumerate(commands, 1):
                button = test_button(self._motion_button(caption, command))
                button.setToolTip({"HOME": "홈 찾기 · HOME", "ORG": "원위치 · ORG",
                                   "DECAP": "캡 열기 · DECAP", "CAP": "캡 닫기 · CAP"}.get(command, command))
                grid.addWidget(button, index, column)

        test_row(0, "Y축 이동",
                    (("Forward", "READY 0"), ("Backward", "READY 1")))
        grid.addWidget(QLabel("Z축 이동"), 1, 0)
        for column, (caption, name, offset) in enumerate(
                (("원점 이동", "axis_origin", None), ("CAP UP", "axis_cap_up", 16),
                 ("CAP SIDE", "axis_cap_side", 17)), 1):
            button = self._action_button(caption, name,
                lambda checked=False, offset=offset: self._start_position_action(offset))
            button.setProperty("position_action", True)
            button.setToolTip("현재 좌표계에서 Z축만 0으로 이동 · R·Y 그대로 · HOME 탐색 없음" if offset is None
                              else "F/W 설정 좌표를 읽어 Z축 절대이동 · 설정/EEPROM 변경 없음")
            grid.addWidget(test_button(button), 1, column)
        test_row(2, "그리퍼",
                    (("Body Grip", "BGRIP 1"), ("Body Ungrip", "BGRIP 0"),
                     ("Cap Grip", "CGRIP 1"), ("Cap Ungrip", "CGRIP 0")))
        grid.addWidget(QLabel("속도"), 3, 0)
        self.speed_input = QSpinBox()
        self.speed_input.setObjectName("speed_input")
        self.speed_input.setRange(1, 100)
        self.speed_input.setValue(100)
        self.speed_input.setSuffix(" %")
        self.speed_input.setToolTip("설정할 속도 비율입니다. 적용을 눌러 전송합니다.")
        self.speed_input.setFixedHeight(30)
        self.speed_input.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        grid.addWidget(self.speed_input, 3, 1)
        grid.addWidget(test_button(self._motion_button("조회", "SPEED")), 3, 2)
        grid.addWidget(test_button(self._action_button("적용", "speed_apply_button", self._send_speed)), 3, 3)
        grid.setRowMinimumHeight(4, 12)
        test_row(5, "유닛 시험", (("UDECAP", "UDECAP"), ("UCAP", "UCAP")))
        grid.addWidget(test_button(self._motion_button("센서 조회", "GSENSOR")), 6, 1)
        self.sensor_status_label = self._compact_label("센서 상태: 확인 안 됨")
        grid.addWidget(self.sensor_status_label, 6, 2, 1, 3)
        grid.addWidget(test_button(self._motion_button("상태 조회", "GSTA")), 7, 1)
        self.grip_status_label = self._compact_label("캡 / 바이알: 확인 안 됨")
        grid.addWidget(self.grip_status_label, 7, 2, 1, 3)
        test_row(8, "자동", (("DECAP", "DECAP"), ("CAP", "CAP"), ("HOME", "HOME"), ("ORG", "ORG")))
        self.auto_condition_label = self._compact_label("자동 운전 조건: 확인 안 됨")
        self.operation_label = self._compact_label("최근 동작: --")
        automatic.addWidget(self.auto_condition_label)
        automatic.addWidget(self.operation_label)
        automatic.addStretch()

        layout = page("Teaching")

        move_row = QHBoxLayout()
        move_row.setSpacing(8)
        layout.addLayout(move_row)

        move_label = QLabel("MOVE")
        move_label.setObjectName("move_command_label")
        move_row.addWidget(move_label)

        mode_combo = QComboBox()
        mode_combo.setObjectName("move_mode_combo")
        # Firmware A is absolute position, not velocity.
        mode_combo.addItem("REL", "R")
        mode_combo.addItem("ABS", "A")
        mode_combo.setToolTip("REL: 상대 이동 / ABS: 절대 위치 이동")
        move_row.addWidget(mode_combo)

        axis_combo = QComboBox()
        axis_combo.setObjectName("move_axis_combo")
        axis_combo.addItem("Z", "Z")
        axis_combo.addItem("R", "R")
        move_row.addWidget(axis_combo)

        position_input = QLineEdit()
        position_input.setObjectName("move_position_input")
        position_input.setMaxLength(16)
        position_input.setPlaceholderText("Z (mm)")   # 축에 따라 Z mm / R 바퀴로 바뀜
        position_input.setClearButtonEnabled(True)
        position_input.setMinimumWidth(80)
        move_row.addWidget(position_input, 1)

        send_button = QPushButton("Send")
        send_button.setObjectName("move_send_button")
        send_button.setEnabled(False)
        send_button.clicked.connect(self._send_teaching_point)
        move_row.addWidget(send_button)

        rpos_row = QHBoxLayout()
        rpos_row.setSpacing(8)
        layout.addLayout(rpos_row)

        rpos_label = QLabel("GPOS")
        rpos_label.setObjectName("rpos_command_label")
        rpos_row.addWidget(rpos_label)

        current_position = QLabel("Current Z Position")
        current_position.setObjectName("current_z_position_label")
        rpos_row.addWidget(current_position)

        current_position_value = QLabel("--")
        current_position_value.setObjectName("current_z_position_value")
        rpos_row.addWidget(current_position_value, 1)

        rpos_button = QPushButton("Read")
        rpos_button.setObjectName("rpos_read_button")
        rpos_button.setEnabled(False)
        rpos_button.clicked.connect(self._send_rpos_command)
        rpos_row.addWidget(rpos_button)
        teach_row = QHBoxLayout()
        self.teach_target_combo = QComboBox()
        for title, offset in (("Z 캡 위 위치",16),("Z 캡 옆 위치",17),("Z 원위치",18),("R DECAP 설정값",21)):
            self.teach_target_combo.addItem(title, offset)
        self.teach_value_input = QLineEdit()
        self.teach_value_input.setPlaceholderText("mm")   # R DECAP 선택 시 바퀴(0.1 단위)
        self.teach_target_combo.currentIndexChanged.connect(self._refresh_device_controls)
        teach_row.addWidget(self.teach_target_combo)
        teach_row.addWidget(self.teach_value_input,1)
        teach_row.addWidget(self._action_button("적용", "teach_apply", self._apply_teach))
        layout.addLayout(teach_row)
        save_row = QHBoxLayout()
        # 2026-12-01 사용자 요청: SAVE R 버튼은 없앤다(R DECAP은 '적용' 후 SAVE 1로 저장)
        for axis in ("Z",):
            button = self._action_button(f"SAVE {axis}", f"teach_save_{axis.lower()}",
                                         lambda checked=False, axis=axis: self._save_captured_axis(axis))
            button.setProperty("save_teaching_axis", axis)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.setStyleSheet("font-size:12px; padding:3px 6px;")
            save_row.addWidget(button, 1)
        # 2026-12-01 사용자 요청: '적용'(RAM)한 티칭·설정을 버튼으로 EEPROM에 저장(SAVE 1)
        save_all = self._action_button("EEPROM 저장", "teach_save_all", self._save_all_settings)
        save_all.setToolTip("장비 RAM의 설정 전체(적용한 티칭 위치·모션 설정)를 EEPROM에 저장합니다. "
                            "저장하지 않은 SAVE Z 캡처값은 지워집니다.")
        save_all.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        save_all.setStyleSheet("font-size:12px; padding:3px 6px;")
        save_row.addWidget(save_all, 1)
        layout.addLayout(save_row)
        self.teach_target_combo.setToolTip("적용은 RAM에 반영합니다. EEPROM 저장으로 전원을 꺼도 남게 합니다. "
                                           "SAVE Z는 Z CAP UP 캡처값만 바로 저장합니다.")
        rpos_button.setToolTip("현재 위치를 읽습니다. HOME 완료 후 대기 중에는 Z/R 위치를 읽어 저장 후보로 표시합니다. "
                               "MOVE Send로 움직이면 끝난 뒤 자동으로 한 번 읽습니다.")
        parameter_row = QHBoxLayout()
        self.parameter_combo = QComboBox()
        for offset,(title,unit) in enumerate(PARAMETERS):
            if offset <= 6 or offset in TEACH_OFFSETS:
                continue
            self.parameter_combo.addItem(title, offset)
            if unit:
                self.parameter_combo.setItemData(self.parameter_combo.count() - 1, unit, Qt.ItemDataRole.ToolTipRole)
        self.parameter_value_input = QLineEdit()
        self.parameter_value_input.setPlaceholderText("설정값")
        parameter_row.addWidget(self.parameter_combo, 2)
        parameter_row.addWidget(self.parameter_value_input, 1)
        read_parameter = self._action_button("읽기", "parameter_read", self._read_parameter)
        read_parameter.setToolTip("선택한 모션 설정의 현재 값을 읽습니다.")
        parameter_row.addWidget(read_parameter)
        apply_parameter = self._action_button("적용", "parameter_apply", self._apply_parameter)
        apply_parameter.setToolTip("선택한 모션 설정을 RAM에 반영합니다.")
        parameter_row.addWidget(apply_parameter)
        layout.addLayout(parameter_row)
        # 캡 그리퍼 반복(CAPLR): Cap Grip/Ungrip을 입력한 간격(초)마다 번갈아 보낸다.
        caplr_row = QHBoxLayout()
        caplr_button = self._action_button("CAPLR", "motion_caplr", self._toggle_caplr)
        caplr_button.setProperty("caplr", True)
        caplr_button.setToolTip("Cap Grip(CGRIP 1)과 Cap Ungrip(CGRIP 0)을 오른쪽 간격마다 번갈아 반복합니다. "
                                "다시 누르거나 STOP으로 중지합니다.")
        caplr_row.addWidget(caplr_button, 2)
        caplr_row.addWidget(QLabel("간격"))
        self.caplr_interval_input = QDoubleSpinBox()
        self.caplr_interval_input.setObjectName("caplr_interval_input")
        self.caplr_interval_input.setRange(0.5, 60.0)
        self.caplr_interval_input.setDecimals(1)
        self.caplr_interval_input.setSingleStep(0.1)
        self.caplr_interval_input.setValue(CAPLR_DWELL_SECONDS)
        self.caplr_interval_input.setSuffix(" 초")
        self.caplr_interval_input.setToolTip("각 Grip/Ungrip 완료 확인 후 다음 명령까지 기다릴 시간입니다. 반복 중에 바꾸면 다음 대기부터 적용됩니다.")
        self.caplr_interval_input.valueChanged.connect(self._set_caplr_interval)
        caplr_row.addWidget(self.caplr_interval_input, 1)
        layout.addLayout(caplr_row)
        self.setting_status_label = self._compact_label("")
        layout.addWidget(self.setting_status_label)
        self.parameter_combo.currentIndexChanged.connect(self._refresh_device_controls)

        for label in (move_label, rpos_label):
            label.setMinimumWidth(48)
        for control in (mode_combo, axis_combo, position_input, send_button, rpos_button):
            control.setMinimumHeight(32)
        for button in (send_button, rpos_button):
            button.setMinimumWidth(72)
        current_position_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)

        self.move_mode_combo = mode_combo
        self.move_axis_combo = axis_combo
        self.move_position_input = position_input
        self.move_send_button = send_button
        self.current_z_position_label = current_position
        self.current_z_position_value = current_position_value
        self.rpos_read_button = rpos_button
        self.motion_buttons.extend((send_button, rpos_button))
        self.move_axis_combo.currentIndexChanged.connect(self._refresh_device_controls)

        diagnostics = page("Status")
        query_row = command_row(diagnostics, "조회", (("SL", "SL"), ("CD", "CD"), ("PL", "PL")))
        # SL·CD·PL 마지막 조회 값을 엑셀로 저장. 장비 명령이 아니라 연결이 끊겨도 저장 가능.
        self.status_excel_button = QPushButton("EXCEL SAVE")
        self.status_excel_button.setObjectName("status_excel_save")
        self.status_excel_button.setEnabled(False)
        self.status_excel_button.setMinimumHeight(28)
        self.status_excel_button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.status_excel_button.setToolTip("SL · CD · PL 중 하나 이상 조회한 뒤 저장할 수 있습니다.")
        self.status_excel_button.clicked.connect(self._save_status_excel)
        query_row.addWidget(self.status_excel_button)
        # 엑셀 PL 시트의 값 열(예: 2mL Vial)을 골라 장비 모션 설정(RAM)에 차례로 적용
        pl_road = self._action_button("PL ROAD", "pl_road", self._open_pl_road)
        pl_road.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        pl_road.setToolTip("엑셀 PL 시트에서 값 열(바이알 종류)을 골라 장비 현재값과 비교한 뒤, "
                           "체크한 항목을 RAM에 적용합니다. 장비 대기 상태에서만 가능합니다.")
        query_row.addWidget(pl_road)
        self.diagnostic_label = self._compact_label("SL 상태 · CD 제어값 · PL 설정")
        diagnostics.addWidget(self.diagnostic_label)
        self.diagnostic_table = QTableWidget(0, 2)
        self.diagnostic_table.setObjectName("diagnostic_table")
        self.diagnostic_table.setHorizontalHeaderLabels(("항목", "값"))
        self.diagnostic_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.diagnostic_table.verticalHeader().hide()
        self.diagnostic_table.verticalHeader().setDefaultSectionSize(20)
        self.diagnostic_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.diagnostic_table.setMinimumHeight(100)
        self.diagnostic_table.setAlternatingRowColors(True)
        diagnostics.addWidget(self.diagnostic_table, 1)
        self.longrun_panel = LongrunPanel(log=self._append_log, poll_log=self._append_poll_log,
            single_endpoint=self._single_endpoint,
            terminators=lambda: (self.cr_checkbox.isChecked(), self.lf_checkbox.isChecked()),
            initial_ips=MODULE_PRESETS)
        self.motion_tabs.addTab(self.longrun_panel, "Longrun")
        self._create_live_status_page()
        self.motion_tabs.currentChanged.connect(self._on_motion_tab_changed)
        return input_area

    def _create_live_status_page(self):
        """상태 조회 탭: 자동 조회 값(GSTA·GPOS·GSENSOR·GLR)을 뜻과 함께 실시간 표로 보인다.

        이 탭을 보는 동안에는 GSENSOR·GPOS도 자동으로 읽는다(_tick_sessions). 명령은 보내지 않는다."""
        page = self.live_status_page = QWidget()
        page.setObjectName("motion_page")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        rows = QVBoxLayout(page)
        rows.setContentsMargins(8, 8, 8, 8)
        rows.setSpacing(4)
        self.live_status_label = self._compact_label(
            "선택한 연결(TCP/UART)의 최근 자동 조회 값 · 3초 넘게 갱신되지 않은 값은 흐리게 표시")
        rows.addWidget(self.live_status_label)
        table = self.live_status_table = QTableWidget(0, 3)
        table.setObjectName("live_status_table")
        table.setHorizontalHeaderLabels(("항목 · 뜻", "값", "출처 · 갱신"))
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(20)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.setMinimumHeight(100)
        rows.addWidget(table, 1)
        self.motion_tabs.addTab(page, "상태 조회")

    def _compact_label(self, text):
        label = QLabel(text)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        label.setStyleSheet("font-size: 11px;")
        return label

    def _action_button(self, title, name, handler):
        button = QPushButton(title)
        button.setObjectName(name)
        button.setEnabled(False)
        button.setMinimumHeight(28)
        button.clicked.connect(handler)
        self.motion_buttons.append(button)
        return button

    def _motion_button(self, title, command):
        button = self._action_button(title, "motion_" + command.replace(" ", "_").lower(),
                                     lambda checked=False: self._send_motion_command(command))
        button.setToolTip(command)
        button.setProperty("device_command", command)
        return button

    def _send_motion_command(self, command):
        stopping = command.strip().upper() == "STOP"
        if stopping:
            for action in self.position_actions.values():
                action.cancel("STOP 요청")
            for run in self.pl_road_runs.values():
                run.cancel("STOP 요청으로 중지했습니다.")
        if stopping and self.motion_tabs.currentWidget() is self.longrun_panel:
            self.longrun_panel.stop_all()
            for session in self.sessions.values():
                if self._session_needs_stop(session):
                    session.request("STOP")
            return True
        action = self.position_actions[self.transport_combo.currentData()]
        if not stopping and action.active:
            self._log_error(f"{action.label} 절차가 진행 중입니다. 중단하려면 STOP을 누르세요.")
            return False
        road = self.pl_road_runs.get(self.transport_combo.currentData())
        if not stopping and road is not None and road.active:
            self._log_error("PL ROAD 적용이 진행 중입니다. 중단하려면 STOP을 누르세요.")
            return False
        if self._active_command_client() is None:
            self._log_error("Cannot send: connect TCP/IP or UART first.")
            return False
        source = self.transport_combo.currentData()
        session = self.sessions[source]
        if (not stopping and session.pending and not session.pending_user and not session.queue
                and source not in self._deferred_commands):
            # 자동 조회(GSTATE·GPOS 등) 응답을 기다리는 중: 거절하지 않고 그 응답 직후 보낸다.
            self._deferred_commands[source] = command
            self._arm_position_read(source, session, command)
            return True
        self._deferred_commands.pop(source, None)
        result = session.request(command)
        if result:
            self._arm_position_read(source, session, command)
        self._refresh_device_controls()
        return result

    def _arm_position_read(self, source, session, command):
        """2026-12-01 사용자 요청: 위치를 바꾸는 동작이 끝나면 Read를 누르지 않아도 한 번 읽는다(_tick_move_auto_read)."""
        if command.split()[0].upper() in AUTO_READ_MOTIONS:
            self._move_auto_read = (source, session)

    def _send_deferred_command(self, source):
        """보류한 명령을 자동 조회 응답이 끝난 뒤 보낸다. 그 사이 연결이 끊기면 버린다."""
        command = self._deferred_commands.get(source)
        session = self.sessions[source]
        if command is None or session.pending or session.queue:
            return
        del self._deferred_commands[source]
        if not session.connected or source != self.transport_combo.currentData():
            self._log_error(f"{command} · 연결/경로가 바뀌어 보내지 않았습니다.")
            return
        session.request(command)

    @staticmethod
    def _session_needs_stop(session):
        return (session.connected and (session.motion_wait or session.stop_wait or session.uncertain
                or (session.state and (session.state.busy or not session.state.idle))))

    def _on_motion_tab_changed(self, _index):
        # 위치 이동(Test 탭)과 CAPLR(Teaching 탭)은 시작한 탭을 벗어나면 후속 명령을 멈춘다.
        tab = self.motion_tabs.tabText(self.motion_tabs.currentIndex())
        for action in self.position_actions.values():
            # 상태 조회 탭은 읽기 전용이라 그 탭으로 옮겨 지켜봐도 진행 중인 동작을 멈추지 않는다.
            if action.active and tab not in {"Teaching" if action.cap_grip_running else "Test", "상태 조회"}:
                action.cancel("탭 변경")
        self._refresh_device_controls()

    def _start_position_action(self, offset):
        action = self.position_actions[self.transport_combo.currentData()]
        result = action.origin() if offset is None else action.cap(offset)
        self._refresh_device_controls()
        return result

    def _toggle_caplr(self):
        action = self.position_actions[self.transport_combo.currentData()]
        if action.cap_grip_running:
            action.stop_cycle()
            result = True
        else:
            result = action.cap_grip_cycle(self.caplr_interval_input.value())
        self._refresh_device_controls()
        return result

    def _set_caplr_interval(self, seconds):
        for action in self.position_actions.values():
            action.dwell = seconds

    def _send_speed(self):
        self._send_motion_command(f"SPEED {self.speed_input.value()}")

    def _create_polling_area(self) -> QWidget:
        """프로그램이 주기적으로 보내는 상태 조회와 그 응답만 보여 주는 로그."""
        polling_area = QGroupBox("자동 조회")
        polling_area.setObjectName("polling_area")
        layout = QVBoxLayout(polling_area)
        buttons = QHBoxLayout()
        note = QLabel("명령별 탭 · '전체'에 모든 줄")
        note.setStyleSheet("font-size: 11px;")
        note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        buttons.addWidget(note, 1)
        save_button = QPushButton("Save")
        save_button.setObjectName("polling_save_button")
        save_button.clicked.connect(self._save_polling_log)
        buttons.addWidget(save_button)
        clear_button = QPushButton("Clear")
        clear_button.setObjectName("polling_clear_button")
        clear_button.clicked.connect(self._clear_polling_log)
        buttons.addWidget(clear_button)
        for button in (save_button, clear_button):   # 좁은 창에서도 좌우 열 너비가 같도록 작게 둔다
            button.setStyleSheet("padding: 4px 8px; min-width: 0px;")
        save_button.setToolTip("보고 있는 탭의 로그를 저장합니다.")
        clear_button.setToolTip("모든 탭의 자동 조회 로그를 지웁니다.")
        buttons.setSpacing(4)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addLayout(buttons)
        tabs = self.polling_tabs = QTabWidget()
        tabs.setObjectName("polling_tabs")
        tabs.setUsesScrollButtons(True)   # 아주 좁은 창에서는 탭을 화살표로 넘긴다
        self.polling_logs = {}
        self._poll_user_hscroll = set()   # 사용자가 가로 스크롤을 직접 옮긴 탭
        for name in ("전체", *POLL_TABS):
            log = QPlainTextEdit()
            log.setObjectName("polling_log" if name == "전체" else
                              f"polling_log_{'other' if name == '기타' else name}")
            log.setReadOnly(True)
            log.setMaximumBlockCount(10000)
            log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)  # 좁은 창에서도 한 줄에 하나씩
            log.setToolTip(f"{'모든 자동 조회' if name == '전체' else name + ' 자동 조회'} TX/RX입니다. "
                           "최근 10,000줄을 표시·저장합니다.")
            log.setPlaceholderText("자동 조회 TX / RX" if name == "전체" else f"{name} TX / RX")
            # 끌기·화살표·휠 등 사용자 조작만 actionTriggered를 낸다(setValue는 내지 않음)
            log.horizontalScrollBar().actionTriggered.connect(
                lambda _action, name=name: self._poll_user_hscroll.add(name))
            self.polling_logs[name] = log
            tabs.addTab(log, name)
        tabs.setTabToolTip(POLL_TABS.index("GLR") + 1, "GLR 조회와 장비의 LR 사이클 완료 알림(LRCOUNT)")
        tabs.setTabToolTip(POLL_TABS.index("기타") + 1, "VERSION·PCONFIG·PL·PGET·GERD·RPOS 등")
        self.polling_log = self.polling_logs["전체"]
        layout.addWidget(tabs)
        return polling_area

    def _create_command_area(self) -> QWidget:
        command_area = QGroupBox("Command")
        command_area.setObjectName("command_area")
        layout = QVBoxLayout(command_area)

        transport_row = QHBoxLayout()
        transport_row.addWidget(QLabel("전송 경로"))
        self.transport_combo = QComboBox()
        self.transport_combo.setObjectName("transport_combo")
        self.transport_combo.addItem("TCP/IP", "TCP")
        self.transport_combo.addItem("UART", "UART")
        self.transport_combo.setToolTip("모든 명령 버튼에 적용됩니다. 연결이 끊겨도 다른 경로로 자동 전환하지 않습니다.")
        self.transport_combo.currentIndexChanged.connect(self._on_transport_changed)
        transport_row.addWidget(self.transport_combo)
        transport_note = QLabel("현재 펌웨어의 TCP 명령은 CR·LF 모두 체크해야 실행됩니다.")
        transport_note.setWordWrap(True)
        transport_row.addWidget(transport_note, 1)
        layout.addLayout(transport_row)

        command_row = QHBoxLayout()

        command_input = QLineEdit()
        self.command_input = command_input
        command_input.setObjectName("command_input")
        command_input.setPlaceholderText("Enter command")
        command_input.setToolTip("한 줄에 ASCII 명령 하나를 입력하세요. 최대 253바이트입니다.")
        command_input.setMaximumHeight(32)
        command_row.addWidget(command_input)

        command_send_button = QPushButton("Send")
        self.command_send_button = command_send_button
        command_send_button.setObjectName("command_send_button")
        command_send_button.setEnabled(False)
        command_row.addWidget(command_send_button)

        save_button = QPushButton("Save")
        save_button.setObjectName("log_save_button")
        save_button.clicked.connect(self._save_communication_log)
        command_row.addWidget(save_button)

        clear_button = QPushButton("Clear")
        clear_button.setObjectName("log_clear_button")
        clear_button.clicked.connect(self._clear_communication_log)
        command_row.addWidget(clear_button)
        layout.addLayout(command_row)

        communication_log = QPlainTextEdit()
        self.communication_log = communication_log
        communication_log.setObjectName("communication_log")
        communication_log.setReadOnly(True)
        communication_log.setMaximumBlockCount(10000)
        communication_log.setToolTip("최근 10,000줄을 표시·저장합니다. TX는 전송 버퍼 접수이며, 실행 결과는 RX에서 확인합니다.")
        communication_log.setPlaceholderText("TX / RX communication log")
        layout.addWidget(communication_log)

        command_send_button.clicked.connect(self._send_command)
        command_input.returnPressed.connect(self._send_command)

        return command_area

    def _create_connection_bar(self) -> QWidget:
        connection_bar = QWidget()
        connection_bar.setObjectName("connection_bar")
        layout = QHBoxLayout(connection_bar)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(8)

        title_label = QLabel("Vial Decapper")
        title_label.setObjectName("app_title")
        title_label.setFont(QFont("Segoe UI", 22, QFont.Weight.Bold))
        brand_mark = QLabel("◈")
        brand_mark.setObjectName("brand_mark")
        brand_mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand_mark.setFixedSize(36, 36)
        logo = QIcon(str(asset_path("app_icon.ico"))).pixmap(36, 36)
        if not logo.isNull():  # 앱 아이콘을 로고로 쓰고, 파일이 없으면 기존 글자 로고를 유지한다
            brand_mark.setPixmap(logo)
            brand_mark.setStyleSheet("background: transparent; border: 0;")
        layout.addWidget(brand_mark)
        layout.addWidget(title_label)
        layout.addStretch()

        layout.addWidget(QLabel("TCP/IP"))

        ip_address_input = self.ip_address_input = QLineEdit()
        ip_address_input.setObjectName("ip_address_input")
        ip_address_input.setPlaceholderText("IP Address")
        ip_address_input.setText(DEFAULT_BOARD_IP)
        ip_address_input.setMaximumWidth(150)
        layout.addWidget(ip_address_input)

        port_input = QLineEdit()
        self.port_input = port_input
        port_input.setObjectName("port_input")
        port_input.setPlaceholderText("Port")
        port_input.setText(str(BOARD_TCP_PORT))
        port_input.setMaximumWidth(90)
        layout.addWidget(port_input)

        connect_button = QPushButton("Connect")
        self.connect_button = connect_button
        connect_button.setObjectName("connect_button")
        layout.addWidget(connect_button)
        self.renode_connection_check = QCheckBox("Renode")
        self.renode_connection_check.setObjectName("renode_connection_check")
        self.renode_connection_check.setToolTip(
            f"가상 ISBC {RENODE_BOARD_IP}:{BOARD_TCP_PORT}에 로컬 TCP로 연결"
        )
        self.renode_connection_check.toggled.connect(self._set_renode_connection_mode)
        self.command_client.socket.stateChanged.connect(
            lambda state: self.renode_connection_check.setEnabled(
                state == QAbstractSocket.SocketState.UnconnectedState
            )
        )
        layout.addWidget(self.renode_connection_check)

        cr_checkbox = QCheckBox("CR")
        cr_checkbox.setObjectName("cr_checkbox")
        cr_checkbox.setChecked(True)
        layout.addWidget(cr_checkbox)

        lf_checkbox = QCheckBox("LF")
        lf_checkbox.setObjectName("lf_checkbox")
        lf_checkbox.setChecked(True)
        layout.addWidget(lf_checkbox)

        self.cr_checkbox = cr_checkbox
        self.lf_checkbox = lf_checkbox
        connect_button.clicked.connect(self._toggle_connection)

        layout.addWidget(QLabel("UART"))
        serial_port_combo = QComboBox()
        self.serial_port_combo = serial_port_combo
        serial_port_combo.setObjectName("serial_port_combo")
        serial_port_combo.setMinimumWidth(100)
        for info in QSerialPortInfo.availablePorts():
            serial_port_combo.addItem(info.portName())
        if serial_port_combo.count() == 0:
            serial_port_combo.addItem("COM1")
        layout.addWidget(serial_port_combo)

        serial_baud_combo = QComboBox()
        self.serial_baud_combo = serial_baud_combo
        serial_baud_combo.setObjectName("serial_baud_combo")
        for baud in (9600, 19200, 38400, 57600, 115200):
            serial_baud_combo.addItem(str(baud), baud)
        serial_baud_combo.setCurrentText("115200")
        layout.addWidget(serial_baud_combo)

        uart_connect_button = QPushButton("UART Connect")
        self.uart_connect_button = uart_connect_button
        uart_connect_button.setObjectName("uart_connect_button")
        layout.addWidget(uart_connect_button)
        uart_connect_button.clicked.connect(self._toggle_uart_connection)

        return connection_bar

    @staticmethod
    def _apply_preview_slider(slider, accepted) -> None:
        """3D 부품이 닿아 멈춘 위치로 슬라이더를 되돌린다(닿기 직전 값, 내림)."""
        value = int(accepted) if accepted >= slider.value() else -int(-accepted)
        if value != slider.value():
            slider.blockSignals(True)
            slider.setValue(value)
            slider.blockSignals(False)

    @staticmethod
    def _apply_preview_check(check, accepted) -> None:
        if accepted != check.isChecked():
            check.blockSignals(True)
            check.setChecked(accepted)
            check.blockSignals(False)

    def _show_model_contact(self, text: str) -> None:
        self.model_contact_label.setText(text)
        self.model_contact_label.setVisible(bool(text))

    def _set_z_preview(self, percent: int) -> None:
        self._apply_preview_slider(self.z_preview_slider, self.device_model_view.set_z_position(percent))
        percent = self.z_preview_slider.value()
        if self.device_model_view.following:
            return
        limit = {0: "상한", 100: "하한"}.get(percent, "미감지")
        self.z_limit_preview_status.setText(f"Z 리미트 · {limit}")

    def _set_renode_connection_mode(self, enabled: bool) -> None:
        if enabled:
            self._physical_tcp_target = (self.ip_address_input.text(), self.port_input.text())
            host, port = RENODE_BOARD_IP, str(BOARD_TCP_PORT)
        else:
            host, port = self._physical_tcp_target
        self.ip_address_input.setText(host)
        self.port_input.setText(port)
        self.ip_address_input.setReadOnly(enabled)
        self.port_input.setReadOnly(enabled)

    def _toggle_connection(self) -> None:
        if self.command_client.socket.state() != QAbstractSocket.SocketState.UnconnectedState:
            self.command_client.disconnect_from_host()
            return
        host = self.ip_address_input.text().strip()
        if not host:
            self._append_log("ERROR: Enter an IP address.")
            return
        try:
            address = ipaddress.IPv4Address(host)
            if address.is_unspecified or address.is_multicast:
                raise ValueError
            host = str(address)
        except ValueError:
            self._log_error("올바른 IPv4 주소를 입력하세요.")
            return
        try:
            port = int(self.port_input.text())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            self._append_log("ERROR: Port must be between 1 and 65535.")
            return
        if self.renode_connection_check.isChecked():
            if (host, port) != (RENODE_BOARD_IP, BOARD_TCP_PORT):
                self._log_error(f"Renode 연결 주소는 {RENODE_BOARD_IP}:{BOARD_TCP_PORT}입니다.")
                return
            host, port = RENODE_TCP_ENDPOINT
        if self.longrun_panel.endpoint_in_use((host, port)):
            self._log_error("Longrun에서 연결 중인 IP입니다. 해당 행의 연결을 먼저 해제하세요.")
            return
        self._single_tcp_endpoint = (host, port)
        self.command_client.connect_to_host(host, port)

    def _single_endpoint(self):
        reserved = (self.command_client.is_connected() or
                    self.command_client.socket.state() != QAbstractSocket.SocketState.UnconnectedState)
        return getattr(self, "_single_tcp_endpoint", None) if reserved else None

    def _send_command(self) -> None:
        if self.motion_tabs.currentWidget() is self.longrun_panel:
            self._log_error("Longrun 탭에서는 IP 목록의 시작/STOP 버튼을 사용하세요.")
            return
        self._send_motion_command(self.command_input.text())

    def closeEvent(self, event):
        self.session_timer.stop()
        self.longrun_panel.close_connections()
        self.command_client.disconnect_from_host()
        self.serial_client.close()
        super().closeEvent(event)

    def _send_teaching_point(self) -> None:
        # F/W 2026-11-26: MOVE 값은 Z mm, R 회전수(바퀴). 소수 허용, 장비가 가장 가까운 pulse로 바꾼다.
        mode,axis = self.move_mode_combo.currentData(),self.move_axis_combo.currentData()
        parsed = decimal_input(self.move_position_input.text())
        if parsed is None:
            self._log_error(f"{axis} 위치는 {'mm' if axis == 'Z' else '회전수(바퀴)'} 숫자로 입력하세요.")
            return
        value, wire = parsed
        issue = wire_value_issue(axis, value)
        if issue:
            self._log_error(f"MOVE 실행 안 함: {issue}")
            return
        self._teaching_move(mode, axis, value, wire)

    def _teaching_move(self, mode, axis, value, wire, read_first=True):
        """MOVE 전송. REL인데 최근 위치(3초 이내)가 없으면 먼저 위치를 읽고 읽힌 뒤 이어서 보낸다."""
        source = self.transport_combo.currentData()
        session = self._selected_session()
        if session.extended:
            target = value
            if mode == "R":
                current = session.fresh_position(axis)
                if current is None:
                    # 2026-12-01 사용자 요청: Read를 다시 누르지 않게 먼저 읽고 이어서 이동(_tick_rel_move_after_read)
                    if read_first and session.can_move and self._send_rpos_command(axis):
                        self._rel_move_after_read = (source, session, axis, value, wire)
                        self._append_log(f"상대 이동 전 현재 {axis} 위치를 먼저 읽고 이어서 MOVE R {axis} {wire}를 보냅니다.")
                        return
                    self._log_error("상대 이동 전에 장비 대기 상태에서 현재 축 위치를 Read로 다시 확인하세요.")
                    return
                target += current
            issue = session.range_issue(axis, target)
            if issue:
                self._log_error(f"MOVE 실행 안 함: {issue}")
                return
        self._send_motion_command(f"MOVE {mode} {axis} {wire}")

    def _send_rpos_command(self, axis=None) -> bool:
        session = self._selected_session()
        axis = axis or self.move_axis_combo.currentData()
        if session.teaching_read_captures:
            command = "RPOS"
        elif session.extended:
            command = f"GPOS {axis}"
        elif axis == "Z":
            self._log_error("구형 F/W: RPOS는 Z 티칭 저장 후보도 변경합니다.")
            command = "RPOS"
        else:
            self._log_error("R 위치 조회에는 확장 F/W가 필요합니다.")
            return False
        target = self.teach_target_combo.currentData()
        text = self.teach_value_input.text()
        if self._send_motion_command(command):
            self._teaching_read = (session.pending, target, text)
            return True
        return False

    def _finish_teaching_read(self, session, pending, readings):
        if not self._teaching_read or self._teaching_read[0] is not pending or session.pending is pending:
            return
        _, target, text = self._teaching_read
        self._teaching_read = None
        if target != self.teach_target_combo.currentData() or text != self.teach_value_input.text():
            return
        axis = "R" if target == 21 else "Z"
        if readings and axis in readings and (axis == "Z" or session.paired_rpos):
            position = session.fresh_position(axis)
            if position is not None:
                self.teach_value_input.setText(axis_text(axis, position))

    def _active_command_client(self):
        client = self.command_client if self.transport_combo.currentData() == "TCP" else self.serial_client
        return client if client.is_connected() else None

    def _on_transport_changed(self, _index):
        for action in self.position_actions.values():
            action.cancel("전송 경로 변경")
        for session in self.sessions.values():
            session.clear_teaching_capture()
        self._teaching_read = None
        self._move_auto_read = None
        self._rel_move_after_read = None
        self.current_z_position_value.setText("--")
        self._displayed_speed = None
        self._displayed_parameter = None
        self._refresh_device_controls()
        self._append_log(f"전송 경로: {self.transport_combo.currentText()}")

    def _reset_receive_state(self, source):
        self._responses[source].reset()
        if self.transport_combo.currentData() == source:
            self._teaching_read = None
            self.current_z_position_value.setText("--")

    def _toggle_uart_connection(self) -> None:
        if self.serial_client.is_connected():
            self.serial_client.close()
            return
        port_name = self.serial_port_combo.currentText().strip()
        baud_rate = int(self.serial_baud_combo.currentData())
        self.serial_client.open(port_name, baud_rate)

    def _append_log(self, message: str) -> None:
        timestamp = datetime.now().time().isoformat(timespec="milliseconds")
        self.communication_log.appendPlainText(f"[{timestamp}] {message}")

    def _append_poll_log(self, message: str) -> None:
        timestamp = datetime.now().time().isoformat(timespec="milliseconds")
        line = f"[{timestamp}] {message}"
        for name in ("전체", poll_tab(message)):   # 전체 + 명령별 탭
            # 줄 바꿈이 없어 긴 줄(PL 응답 등)이 들어오면 Qt가 가로로 끝까지 밀어 시각이 잘린다.
            # 사용자가 직접 가로로 옮긴 경우에만 그 위치를 지키고, 아니면 왼쪽(시각부터)에 둔다.
            log = self.polling_logs[name]
            bar = log.horizontalScrollBar()
            x = bar.value()
            if x == 0:
                self._poll_user_hscroll.discard(name)
            log.appendPlainText(line)
            bar.setValue(x if name in self._poll_user_hscroll else 0)

    def _on_connected(self) -> None:
        self.position_actions["TCP"].cancel("재연결")
        peer = self.command_client.socket.peerAddress()
        if not peer.isNull():
            self._single_tcp_endpoint = (peer.toString().removeprefix("::ffff:"), self.command_client.socket.peerPort())
        self.connect_button.setText("Disconnect")
        self._reset_receive_state("TCP")
        self._append_log("[TCP] Connected.")
        self._primed_routes.discard("TCP")
        self.sessions["TCP"].start()
        self._refresh_device_controls()

    def _on_disconnected(self) -> None:
        self.position_actions["TCP"].cancel("연결 끊김")
        self._deferred_commands.pop("TCP", None)
        self.connect_button.setText("Connect")
        self._reset_receive_state("TCP")
        self._append_log("[TCP] Disconnected.")
        self.sessions["TCP"].stop()
        self._primed_routes.discard("TCP")
        self._refresh_device_controls()

    def _on_uart_connected(self) -> None:
        self.position_actions["UART"].cancel("재연결")
        self.uart_connect_button.setText("UART Disconnect")
        self._reset_receive_state("UART")
        self._append_log("UART connected.")
        self._primed_routes.discard("UART")
        self.sessions["UART"].start()
        self._refresh_device_controls()

    def _on_uart_disconnected(self) -> None:
        self.position_actions["UART"].cancel("연결 끊김")
        self._deferred_commands.pop("UART", None)
        self.uart_connect_button.setText("UART Connect")
        self._reset_receive_state("UART")
        self._append_log("UART disconnected.")
        self.sessions["UART"].stop()
        self._primed_routes.discard("UART")
        self._refresh_device_controls()

    def _log_sent(self, payload: bytes, source="TCP") -> None:
        # 세션이 자동 조회로 보내는 명령은 왼쪽 자동 조회 창, 나머지는 명령 창에 남긴다.
        log = self._append_poll_log if self.sessions[source].sending_auto else self._append_log
        log(f"[{source}] TX: {self._render_bytes(payload)}")

    def _log_received(self, payload: bytes, source="TCP") -> None:
        session = self.sessions[source]
        received = False
        for line in self._responses[source].feed(payload):
            received = True
            log = self._append_poll_log if session.reply_is_auto(line) else self._append_log
            log(f"[{source}] RX: {line}")
            pending = session.pending
            readings = session.receive(line)
            self._prime_device_parameters(source)
            self.position_actions[source].tick()
            if source == self.transport_combo.currentData():
                self._finish_teaching_read(session, pending, readings)
        if received:
            self._send_deferred_command(source)
        if received and source == self.transport_combo.currentData():
            self._refresh_device_controls()

    def _log_error(self, message: str) -> None:
        self._append_log(f"ERROR: {message}")

    @staticmethod
    def _render_bytes(payload: bytes) -> str:
        return payload.decode("ascii", errors="backslashreplace").replace("\r", "\\r").replace("\n", "\\n")

    def _save_log(self, log, prefix, title) -> None:
        default_name = f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}.txt"
        filename, _ = QFileDialog.getSaveFileName(self, title, default_name, "Text files (*.txt)")
        if filename:
            try:
                Path(filename).write_text(log.toPlainText(), encoding="utf-8")
            except OSError as error:
                self._log_error(f"Log save failed: {error}")

    def _save_communication_log(self) -> None:
        self._save_log(self.communication_log, "vial_decapper_log", "Save communication log")

    def _save_polling_log(self) -> None:
        """보고 있는 탭만 저장한다(전체 탭이면 모든 자동 조회)."""
        name = self.polling_tabs.tabText(self.polling_tabs.currentIndex())
        suffix = "" if name == "전체" else f"_{name}"
        self._save_log(self.polling_tabs.currentWidget(), f"vial_decapper_polling{suffix}",
                       f"자동 조회 로그 저장 ({name})")

    def _clear_communication_log(self) -> None:
        self.communication_log.clear()

    def _clear_polling_log(self) -> None:
        for log in self.polling_logs.values():
            log.clear()
