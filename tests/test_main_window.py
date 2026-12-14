import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtNetwork import QAbstractSocket
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QWidget,
)
from ui.main_window import MainWindow
from tests.device_fixture import ready


class MainWindowTests(unittest.TestCase):
    def test_motion_buttons_send_firmware_commands_with_crlf(self):
        window = MainWindow()
        self.addCleanup(window.close)
        payloads=[]
        window.command_client.socket.write=lambda data:payloads.append(bytes(data)) or len(data)
        commands=["HOME","STOP","PAUSE","RESUME","DECAP","CAP","ORG","READY 0","READY 1",
                  "BGRIP 0","BGRIP 1","CGRIP 0","CGRIP 1","UDECAP","UCAP","GSTA","SL","CD","PL","SPEED"]
        for command in commands:
            with self.subTest(command=command):
                ready(window,extended=True)
                if command in {"PAUSE","RESUME"}:
                    paused=1 if command=="RESUME" else 0
                    window._log_received(f"GSTATE 1,1,0,{paused},3,0,E0000,1,1\r\n".encode())
                payloads.clear()
                button=window.findChild(QPushButton,"motion_"+command.replace(" ","_").lower())
                self.assertIsNotNone(button)
                self.assertTrue(button.isEnabled())
                button.click()
                self.assertEqual(payloads,[command.encode()+b"\r\n"])

    def test_command_buttons_follow_cr_lf_selection(self):
        window=MainWindow()
        self.addCleanup(window.close)
        payloads=[]
        window.command_client.socket.write=lambda data:payloads.append(bytes(data)) or len(data)
        for cr,lf,suffix in ((False,False,b""),(True,False,b"\r"),(False,True,b"\n"),(True,True,b"\r\n")):
            for command,action in (("HOME",lambda:window.findChild(QPushButton,"motion_home").click()),
                   ("STOP",lambda:window.findChild(QPushButton,"motion_stop").click()),
                   ("SPEED 35",window._send_speed),("MOVE R Z -123",window._send_teaching_point),
                   ("RPOS",window._send_rpos_command)):
                with self.subTest(cr=cr,lf=lf,command=command):
                    window.cr_checkbox.setChecked(True);window.lf_checkbox.setChecked(True)
                    ready(window)
                    payloads.clear()
                    window.cr_checkbox.setChecked(cr);window.lf_checkbox.setChecked(lf)
                    window.speed_input.setValue(35)
                    window.move_position_input.setText("-123")
                    action()
                    self.assertEqual(payloads,[command.encode()+suffix])

    def test_speed_control_builds_command(self):
        window = MainWindow()
        self.addCleanup(window.close)
        payloads = []
        window.command_client.is_connected = lambda: True
        window.command_client.socket.write = lambda data: payloads.append(bytes(data)) or len(data)
        ready(window)
        payloads.clear()
        window.speed_input.setValue(35)
        window.findChild(QPushButton, "speed_apply_button").click()
        self.assertEqual(payloads[-1], b"SPEED 35\r\n")

    def test_motion_tabs_use_requested_names_and_status_only_has_queries(self):
        window = MainWindow()
        self.addCleanup(window.close)
        self.assertEqual(
            [window.motion_tabs.tabText(i) for i in range(window.motion_tabs.count())],
            ["Test", "Teaching", "Status", "Longrun", "상태 조회"],
        )
        status_page = window.motion_tabs.widget(2)
        status_buttons = status_page.findChildren(QPushButton)
        self.assertEqual([button.text() for button in status_buttons], ["SL", "CD", "PL", "EXCEL SAVE", "PL ROAD"])
        self.assertIsNone(window.findChild(QPushButton, "pl_apply_button"))
        self.assertIsNone(window.findChild(QPushButton, "motion_st"))
        self.assertIsNone(window.findChild(QPushButton, "motion_spd"))
        self.assertIsNone(window.findChild(QPushButton, "motion_capdecaplr"))

    def test_renode_mode_routes_the_virtual_board_to_the_local_bridge(self):
        window = MainWindow()
        self.addCleanup(window.close)
        calls = []
        window.command_client.connect_to_host = lambda *args: calls.append(args)
        ip = window.findChild(QLineEdit, "ip_address_input")
        self.assertEqual(ip.text(), "192.168.0.170")
        window._toggle_connection()
        self.assertEqual(calls, [("192.168.0.170", 8000)])
        ip.setText("192.168.0.151")
        window.port_input.setText("9000")
        window.renode_connection_check.setChecked(True)
        self.assertEqual(ip.text(), "192.168.0.1")
        self.assertEqual(window.port_input.text(), "8000")
        self.assertTrue(ip.isReadOnly())
        window._toggle_connection()
        self.assertEqual(calls[-1], ("127.0.0.1", 18200))
        window.renode_connection_check.setChecked(False)
        self.assertEqual(ip.text(), "192.168.0.151")
        self.assertEqual(window.port_input.text(), "9000")
        self.assertFalse(ip.isReadOnly())

    def test_main_ip_field_rejects_hostnames_before_connection(self):
        window = MainWindow()
        self.addCleanup(window.close)
        calls = []
        window.command_client.connect_to_host = lambda *args: calls.append(args)
        window.findChild(QLineEdit, "ip_address_input").setText("localhost")
        window._toggle_connection()
        self.assertEqual(calls, [])
        self.assertIn("IPv4", window.communication_log.toPlainText())

    def test_motion_controls_follow_selected_uart_connection(self):
        window = MainWindow()
        self.addCleanup(window.close)
        stop = window.findChild(QPushButton, "motion_stop")
        self.assertIsNotNone(stop)
        self.assertFalse(stop.isEnabled())
        window.transport_combo.setCurrentIndex(window.transport_combo.findData("UART"))
        window.serial_client.is_connected = lambda: True
        window._on_uart_connected()
        window._on_disconnected()
        self.assertTrue(stop.isEnabled())
        sent = []
        window.serial_client.send_command = lambda *args: sent.append(args)
        stop.click()
        self.assertEqual(sent, [("STOP", True, True)])
        window.serial_client.is_connected = lambda: False
        window._on_uart_disconnected()
        self.assertFalse(stop.isEnabled())

    def test_move_rejects_malformed_and_out_of_range_pulses(self):
        window = MainWindow()
        self.addCleanup(window.close)
        payloads = []
        window.command_client.is_connected = lambda: True
        window.command_client.socket.write = lambda data: payloads.append(bytes(data)) or len(data)
        ready(window)
        payloads.clear()
        # Z는 mm: 소수는 허용, 지수 표기·형식 오류·F/W 변환 범위(±10485.758 mm) 초과는 보내지 않는다.
        for invalid in ("--3", "+-3", "1e3", "12.5.1", "10485.76", "-2147483649"):
            window.move_position_input.setText(invalid)
            window._send_teaching_point()
        self.assertEqual(payloads, [])
        window.move_position_input.setText("-12.50")
        window._send_teaching_point()
        self.assertEqual(payloads, [b"MOVE R Z -12.5\r\n"])

    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication([])

    def test_window_has_starter_configuration(self) -> None:
        window = MainWindow()

        self.assertEqual(window.windowTitle(), "Vial Decapper")
        self.assertGreaterEqual(window.minimumWidth(), 800)
        self.assertGreaterEqual(window.minimumHeight(), 600)
        self.assertIsInstance(window.centralWidget(), QWidget)

    def test_connection_controls_accept_device_address(self) -> None:
        window = MainWindow()

        ip_address_input = window.findChild(QLineEdit, "ip_address_input")
        port_input = window.findChild(QLineEdit, "port_input")
        connect_button = window.findChild(QPushButton, "connect_button")

        self.assertIsNotNone(ip_address_input)
        self.assertIsNotNone(port_input)
        self.assertIsNotNone(connect_button)
        self.assertEqual(connect_button.text(), "Connect")

    def test_connect_button_cancels_a_pending_tcp_connection(self) -> None:
        window = MainWindow()
        window.findChild(QLineEdit, "ip_address_input").setText("192.168.0.10")
        window.command_client.socket.state = lambda: QAbstractSocket.SocketState.ConnectingState
        window.command_client.disconnect_from_host = lambda: setattr(window, "_disconnect_called", True)

        window._toggle_connection()

        self.assertTrue(getattr(window, "_disconnect_called", False))

    def test_connection_bar_includes_uart_controls(self) -> None:
        window = MainWindow()

        com_input = window.findChild(QComboBox, "serial_port_combo")
        baud_input = window.findChild(QComboBox, "serial_baud_combo")
        uart_button = window.findChild(QPushButton, "uart_connect_button")

        self.assertIsNotNone(com_input)
        self.assertIsNotNone(baud_input)
        self.assertIn("9600", [baud_input.itemText(i) for i in range(baud_input.count())])
        self.assertEqual(baud_input.currentText(), "115200")
        self.assertIsNotNone(uart_button)
        self.assertEqual(uart_button.text(), "UART Connect")

    def test_send_is_disabled_until_tcp_connection_is_established(self) -> None:
        window = MainWindow()

        self.assertFalse(window.command_send_button.isEnabled())

        window._on_connected()
        self.assertTrue(window.command_send_button.isEnabled())

        window._on_disconnected()
        self.assertFalse(window.command_send_button.isEnabled())

    def test_connection_bar_defaults_to_cr_and_lf_terminators(self) -> None:
        window = MainWindow()

        cr_checkbox = window.findChild(QCheckBox, "cr_checkbox")
        lf_checkbox = window.findChild(QCheckBox, "lf_checkbox")

        self.assertIsNotNone(cr_checkbox)
        self.assertEqual(cr_checkbox.text(), "CR")
        self.assertTrue(cr_checkbox.isChecked())
        self.assertIsNotNone(lf_checkbox)
        self.assertEqual(lf_checkbox.text(), "LF")
        self.assertTrue(lf_checkbox.isChecked())

    def test_connection_bar_defaults_to_firmware_port(self) -> None:
        window = MainWindow()

        port_input = window.findChild(QLineEdit, "port_input")

        self.assertEqual(port_input.text(), "8000")

    def test_command_area_includes_save_button(self) -> None:
        window = MainWindow()

        save_button = window.findChild(QPushButton, "log_save_button")

        self.assertIsNotNone(save_button)
        self.assertEqual(save_button.text(), "Save")

    def test_command_area_includes_clear_button_after_save(self) -> None:
        window = MainWindow()

        save_button = window.findChild(QPushButton, "log_save_button")
        clear_button = window.findChild(QPushButton, "log_clear_button")

        self.assertIsNotNone(save_button)
        self.assertIsNotNone(clear_button)
        self.assertEqual(clear_button.text(), "Clear")

    def test_clear_button_removes_all_communication_log_text(self) -> None:
        window = MainWindow()
        window.communication_log.setPlainText("TX: MOVE R Z 100\\r\\n\nRX: OK")

        window._clear_communication_log()

        self.assertEqual(window.communication_log.toPlainText(), "")

    @patch("ui.main_window.QFileDialog.getSaveFileName")
    def test_save_writes_complete_communication_log(self, dialog_mock) -> None:
        window = MainWindow()
        log = window.findChild(QPlainTextEdit, "communication_log")
        log.setPlainText("TX: GSTA\\r\\n\nRX: GSTA,0")
        with tempfile.TemporaryDirectory() as temp_directory:
            output_path = Path(temp_directory) / "communication.txt"
            dialog_mock.return_value = (str(output_path), "Text files (*.txt)")

            window._save_communication_log()

            self.assertEqual(output_path.read_text(encoding="utf-8"), log.toPlainText())

    def test_workspace_separates_visual_input_and_command_areas(self) -> None:
        window = MainWindow()

        separator = window.findChild(QFrame, "connection_separator")
        content_splitter = window.findChild(QSplitter, "content_splitter")
        visual_area = window.findChild(QWidget, "visual_area")
        right_splitter = window.findChild(QSplitter, "right_splitter")
        input_area = window.findChild(QWidget, "input_area")
        command_input = window.findChild(QLineEdit, "command_input")
        command_send_button = window.findChild(QPushButton, "command_send_button")

        self.assertIsNotNone(separator)
        self.assertEqual(separator.frameShape(), QFrame.Shape.HLine)
        self.assertIsNotNone(content_splitter)
        self.assertEqual(content_splitter.orientation(), Qt.Orientation.Horizontal)
        self.assertIsNotNone(visual_area)
        self.assertIsNotNone(right_splitter)
        self.assertEqual(right_splitter.orientation(), Qt.Orientation.Vertical)
        self.assertIsNotNone(input_area)
        self.assertIsNotNone(command_input)
        self.assertIsNotNone(command_send_button)
        self.assertEqual(command_send_button.text(), "Send")

    def test_teaching_point_controls_have_move_mode_axis_position_and_send(self) -> None:
        window = MainWindow()

        move_label = window.findChild(QLabel, "move_command_label")
        mode_combo = window.findChild(QComboBox, "move_mode_combo")
        axis_combo = window.findChild(QComboBox, "move_axis_combo")
        position_input = window.findChild(QLineEdit, "move_position_input")
        send_button = window.findChild(QPushButton, "move_send_button")

        self.assertIsNotNone(move_label)
        self.assertEqual(move_label.text(), "MOVE")
        self.assertIsNotNone(mode_combo)
        self.assertEqual([mode_combo.itemText(i) for i in range(mode_combo.count())], ["REL", "ABS"])
        self.assertIsNotNone(axis_combo)
        self.assertEqual([axis_combo.itemText(i) for i in range(axis_combo.count())], ["Z", "R"])
        self.assertIsNotNone(position_input)
        self.assertIsNotNone(send_button)
        self.assertEqual(send_button.text(), "Send")
        self.assertFalse(send_button.isEnabled())

    def test_teaching_point_send_builds_move_command(self) -> None:
        window = MainWindow()
        window.findChild(QComboBox, "move_mode_combo").setCurrentText("ABS")
        window.findChild(QComboBox, "move_axis_combo").setCurrentText("R")
        window.findChild(QLineEdit, "move_position_input").setText("2.5")   # R 회전수(바퀴)

        sent = []
        window.command_client.is_connected = lambda: True
        window.command_client.send_command = lambda command, append_cr, append_lf: sent.append(
            (command, append_cr, append_lf)
        ) or b"sent"
        ready(window)
        sent.clear()
        window._send_teaching_point()

        self.assertEqual(sent, [("MOVE A R 2.5", True, True)])

    def test_teaching_point_rejects_malformed_position(self) -> None:
        window = MainWindow()
        window._on_connected()
        window.findChild(QLineEdit, "move_position_input").setText("12.5.1")

        sent = []
        window.command_client.send_command = lambda *args: sent.append(args)
        window._send_teaching_point()

        self.assertEqual(sent, [])
        self.assertIn("Z 위치는 mm 숫자로 입력하세요.", window.communication_log.toPlainText())

    def test_teaching_point_includes_rpos_readback_controls(self) -> None:
        window = MainWindow()

        command_label = window.findChild(QLabel, "rpos_command_label")
        position_label = window.findChild(QLabel, "current_z_position_label")
        read_button = window.findChild(QPushButton, "rpos_read_button")

        self.assertIsNotNone(command_label)
        self.assertEqual(command_label.text(), "RPOS")
        self.assertIsNotNone(position_label)
        self.assertEqual(position_label.text(), "Current Z Position")
        self.assertIsNotNone(read_button)
        self.assertEqual(read_button.text(), "Read")
        self.assertFalse(read_button.isEnabled())

    def test_rpos_read_sends_command_and_updates_position_from_rx(self) -> None:
        window = MainWindow()
        window.command_client.is_connected = lambda: True
        sent = []
        window.command_client.send_command = lambda *args: sent.append(args) or b"sent"

        ready(window)
        sent.clear()
        window._send_rpos_command()
        window._log_received(b"RPOS 12345\r\n")

        self.assertEqual(sent, [("RPOS", True, True)])
        self.assertEqual(window.current_z_position_label.text(), "Current Z Position")
        self.assertEqual(window.current_z_position_value.text(), "12345 mm")

    def test_received_log_removes_terminal_echo_and_ansi_sequences(self) -> None:
        window = MainWindow()

        payload = b"\x1b[2K\r     g\r\nRND> g\x1b[2K\r\nRND> [2K\r\nGSTA 0,0,0,0,E0000,\r\n"
        window._log_received(payload)

        log_text = window.communication_log.toPlainText()
        self.assertIn("RX: GSTA 0,0,0,0,E0000,", log_text)
        self.assertNotIn("RND>", log_text)
        self.assertNotIn("[2K", log_text)

    def test_command_area_has_compact_input_and_read_only_communication_log(self) -> None:
        window = MainWindow()
        window.resize(1000, 700)
        window.show()
        self.application.processEvents()

        right_splitter = window.findChild(QSplitter, "right_splitter")
        input_area = window.findChild(QGroupBox, "input_area")
        command_area = window.findChild(QGroupBox, "command_area")
        command_input = window.findChild(QLineEdit, "command_input")
        communication_log = window.findChild(QPlainTextEdit, "communication_log")

        self.assertIsNotNone(command_input)
        self.assertLessEqual(command_input.height(), 40)
        self.assertIsNotNone(communication_log)
        self.assertTrue(communication_log.isReadOnly())
        self.assertGreater(input_area.height(), command_area.height())
        self.assertEqual(right_splitter.orientation(), Qt.Orientation.Vertical)

    def test_workspace_uses_equal_columns_with_labeled_boundaries(self) -> None:
        window = MainWindow()
        window.resize(1000, 700)
        window.show()
        self.application.processEvents()

        visual_area = window.findChild(QGroupBox, "visual_area")
        input_area = window.findChild(QGroupBox, "input_area")
        command_area = window.findChild(QGroupBox, "command_area")
        right_splitter = window.findChild(QSplitter, "right_splitter")

        self.assertIsNotNone(visual_area)
        self.assertIsNotNone(input_area)
        self.assertIsNotNone(command_area)
        self.assertEqual(visual_area.title(), "Vial Decapper Image")
        self.assertEqual(input_area.title(), "Teaching && Motion")
        self.assertEqual(command_area.title(), "Command")
        self.assertLessEqual(abs(visual_area.width() - right_splitter.width()), 30)

    def test_connection_bar_has_prominent_product_title(self) -> None:
        window = MainWindow()

        title_label = window.findChild(QLabel, "app_title")
        brand_mark = window.findChild(QLabel, "brand_mark")
        model_view = window.findChild(QWidget, "device_model_view")

        self.assertIsNotNone(title_label)
        self.assertEqual(title_label.text(), "Vial Decapper")
        self.assertGreaterEqual(title_label.font().pointSize(), 20)
        self.assertIsNotNone(brand_mark)
        self.assertFalse(brand_mark.pixmap().isNull())  # 앱 아이콘 로고
        self.assertIsNotNone(model_view)
