"""Device controls shared by the main window's transport and teaching pages."""
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QTableWidgetItem
from ui.device_faults import fault_summary, fault_tooltip
from ui.live_status import live_status_rows
from ui.device_session import (AUTOMATIC, MOTIONS, EXTENDED, PARAMETERS, R_TURN_OFFSET,
                               parameter_text)
from ui.device_telemetry import (PHASE_NAMES, RESULT_NAMES, SENSOR_NAMES, axis_value_text,
                                 decimal_input, pulse_value_text)
from ui.model_pose import pose_from_session
from ui.pl_road import DEFAULT_PL_FILE, PlRoadError, PlRoadRun, read_pl_workbook
from ui.pl_road_dialog import PlRoadDialog
from ui.xlsx_writer import Sheet, write_xlsx


def _phase_name(phase):
    return PHASE_NAMES[phase] if 0 <= phase < len(PHASE_NAMES) else str(phase)


class DeviceControls:
    def _selected_session(self):
        return self.sessions[self.transport_combo.currentData()]

    def _send_to_route(self, source, command):
        client = self.command_client if source == "TCP" else self.serial_client
        return bool(client.send_command(command, self.cr_checkbox.isChecked(), self.lf_checkbox.isChecked()))

    def _prime_device_parameters(self, source):
        session = self.sessions[source]
        if session.extended and source not in self._primed_routes:
            self._primed_routes.add(source)
            session.enqueue_queries(["PL"])

    def _model_follow_session(self):
        """3D가 따라갈 세션: 상단에서 연결한 장비 한 대. Longrun 탭·LR 추적 중에는 없음."""
        if not self.live_model_check.isChecked() or self.motion_tabs.currentWidget() is self.longrun_panel:
            return None
        session = self._selected_session()
        if not (session.responding and session.extended) or session.track_longrun:
            return None
        return session

    def _tick_sessions(self):
        selected = self.transport_combo.currentData()
        live = self._live_status_visible()   # 상태 조회 탭: 센서·위치도 계속 읽어 표를 실시간으로
        monitor = (self.motion_tabs.tabText(self.motion_tabs.currentIndex()) == "Test"
                   or self.live_model_check.isChecked() or live)
        followed = self._model_follow_session()
        for source,session in self.sessions.items():
            self._send_deferred_command(source)   # 응답 시간 초과 등으로 대기가 끝난 경우
            self.position_actions[source].flush()  # 보류한 위치 이동 첫 명령을 다음 자동 조회보다 먼저
            self._tick_pl_road(source)             # PL ROAD 다음 항목도 자동 조회보다 먼저
            self._tick_rel_move_after_read(source, session)   # 위치를 읽은 뒤 이어서 보낼 REL MOVE
            self._tick_move_auto_read(source, session)   # HOME·MOVE 등 완료 후 위치 읽기도 자동 조회보다 먼저
            session.tick(poll=source == selected or session.motion_wait or session.stop_wait or session.track_longrun,
                         sensors=source == selected and monitor,
                         follow=session is followed or (live and source == selected))
            self.position_actions[source].tick()
        self.longrun_panel.tick()
        self._refresh_device_controls()

    def _refresh_device_controls(self, *_):
        # Construction connects combo signals before all pages exist.
        if not hasattr(self,"transport_combo") or not hasattr(self,"command_send_button"):
            return
        source = self.transport_combo.currentData()
        session = self.sessions[source]
        connected = session.connected
        batch = self.motion_tabs.currentWidget() is self.longrun_panel
        state = session.state
        action = self.position_actions[source]
        idle = (session.fresh and state.idle and not state.busy and not session.motion_wait
                and not session.uncertain and not session.stop_wait and not session.disconnected_during_motion)
        auto_block = session.automatic_block()
        road = self.pl_road_runs.get(source)
        road = road if road is not None and road.active else None
        self.command_send_button.setEnabled(connected and not batch)
        for button in self.motion_buttons:
            command = button.property("device_command") or ""
            name = command.split()[0] if command else ""
            enabled = connected
            if name in MOTIONS or button is self.move_send_button:
                enabled = session.can_move
                if name in AUTOMATIC:
                    enabled = enabled and not auto_block
                    button.setToolTip(auto_block or command)
            elif button.property("position_action"):
                enabled = action.ready()
            elif button.property("caplr"):
                enabled = action.ready() or action.cap_grip_running
                caption = "CAPLR 중지" if action.cap_grip_running else "CAPLR"
                if button.text() != caption:
                    button.setText(caption)
            elif name in {"PAUSE","RESUME"}:
                enabled = session.can_pause(resume=name == "RESUME")
            elif button.objectName() in {"speed_apply_button","device_clear","teach_save_all"}:
                enabled = idle
            elif button.property("save_teaching_axis"):
                axis = button.property("save_teaching_axis")
                target = "Z CAP UP" if axis == "Z" else "R DECAP"
                value = session.captured_targets.get(axis)
                enabled = session.can_capture_teaching and value is not None
                caption = f"SAVE {axis}" if value is None else f"SAVE {axis} · {axis_value_text(axis, value)}"
                if button.text() != caption:
                    button.setText(caption)
                note = " (장비 조회 값은 0.1바퀴로 반올림 표시)" if axis == "R" else ""
                button.setToolTip(f"{target} 저장 · HOME 완료 후 Read를 누르세요." if value is None
                                  else f"{target}에 캡처값 {axis_value_text(axis, value)}을 저장합니다.{note}")
            elif button.objectName() in {"teach_apply","parameter_apply","pl_road"}:
                enabled = idle and session.extended and not state.error
            elif button.objectName() in {"parameter_read","motion_lr"} or name in EXTENDED:
                enabled = connected and session.extended
                if button.objectName()=="motion_lr": enabled = enabled and session.can_move
            if action.active and name != "STOP" and not (button.property("caplr") and action.cap_grip_running):
                enabled = False
            if road is not None and name != "STOP":
                enabled = False
            if batch:
                enabled = name == "STOP" and (any(m.client.is_connected() for m in self.longrun_panel.modules)
                    or any(self._session_needs_stop(s) for s in self.sessions.values()))
            button.setEnabled(enabled)
        tone = "waiting"
        if not connected:
            status, tone = (("연결 끊김 · 정지 여부 미확인", "fault") if session.disconnected_during_motion
                            else ("연결 안 됨", "offline"))
        elif session.stop_wait:
            status = session.operation_text
        elif session.disconnected_during_motion:
            status, tone = "재연결 · 이전 정지 여부 미확인", "fault"
        elif not session.version:
            status = "포트 연결 · F/W 응답 대기"
        elif not session.fresh or session.uncertain:
            status = "상태 확인 필요 · 모션 대기"
        elif session.completion_unknown:
            status = "완료 확인 필요 · STOP으로 대기 복구"
        else:
            if state.error:
                status, tone = f"오류 {state.error_code}", "fault"
            elif state.paused:
                status = "일시정지"
            elif state.busy or not state.idle or session.motion_wait:
                status, tone = "동작 중", "active"
            else:
                status, tone = "대기", "ready" if state.homed and session.can_move else "waiting"
            status += f" · HOME {'완료' if state.homed else '필요'}"
            if state.phase:
                status += f" · {_phase_name(state.phase)}"
            elif session.gsta_only and session.active_motion and state.busy:
                status += f" · {session.active_motion}"   # GSTA에는 단계가 없어 보낸 동작 이름을 보인다
        capability = "확장 API" if session.extended else "기존 API" if session.schema==0 else "API 확인 중"
        status_line = f"{source} · {status} · F/W {session.version or '--'} · {capability}"
        if batch:
            online = sum(m.client.is_connected() for m in self.longrun_panel.modules)
            status_line = f"Longrun · 선택 {len(self.longrun_panel.selected())}대 · TCP 연결 {online}대 · 상단 STOP = 전체"
            tone = "active" if online else "offline"
        badge = self.device_state_label
        self._show_text(badge, status_line)
        if badge.property("tone") != tone:
            badge.setProperty("tone", tone)
            badge.style().unpolish(badge)
            badge.style().polish(badge)
            badge.update()
        error = ""
        if session.fresh and state.error:
            error = fault_summary(state.error_code, session.error_detail)
        elif session.error_detail:
            error = session.error_detail
        self._show_text(self.device_detail_label, error)
        tooltip = fault_tooltip(error, session.error_detail) if session.fresh and state.error else error
        if self.device_detail_label.toolTip() != tooltip:
            self.device_detail_label.setToolTip(tooltip)
        self.device_detail_label.setVisible(bool(error))
        conditions = auto_block or ("HOME 완료 · CT 감지" if session.can_move else "장비 대기 필요")
        self._show_text(self.auto_condition_label, f"자동 운전 조건: {conditions}")
        operation = session.operation_text or "--"
        if action.active and not operation.startswith(action.label):
            operation = f"{action.label} · {operation}"
        self._show_text(self.operation_label, f"최근 동작: {operation}")
        setting = session.setting_text or "Read 후 저장할 축을 선택하세요."
        if session.verified_settings:
            setting += f" · 미저장 {len(session.verified_settings)}개"
        if session.setting_unverified:
            setting += f" · 검증 미완료 {len(session.setting_unverified)}개"
        if road is not None:
            setting = f"PL ROAD {road.label} · {len(road.applied)}/{road.total} 적용 중 · {setting}"
        self._show_text(self.setting_status_label, f"설정: {setting}")
        r_index = self.teach_target_combo.findData(21)
        r_title = "R DECAP 목표 위치" if session.paired_rpos else "R DECAP 설정값"
        if self.teach_target_combo.itemText(r_index) != r_title:
            self.teach_target_combo.setItemText(r_index, r_title)
        axis = self.move_axis_combo.currentData()
        self.current_z_position_label.setText(f"Current {axis} Position")
        position_command = "RPOS" if session.teaching_read_captures or not session.extended else "GPOS"
        self.findChild(type(self.current_z_position_label), "rpos_command_label").setText(position_command)
        self.current_z_position_value.setText(axis_value_text(axis, session.positions[axis])
                                              if axis in session.positions else "--")
        self.current_z_position_value.setToolTip(f"최근 읽기: {self._position_display(session, axis)}")
        # 입력 단위는 장비 명령과 같다: Z mm, R 바퀴(F/W 2026-11-26)
        move_hint = "Z (mm)" if axis == "Z" else "R (바퀴)"
        if self.move_position_input.placeholderText() != move_hint:
            self.move_position_input.setPlaceholderText(move_hint)
            self.move_position_input.setToolTip("Z는 mm, R은 회전수(바퀴)로 입력합니다. 소수 입력 가능.")
        teach_hint = "바퀴 (0.1 단위)" if self.teach_target_combo.currentData() == R_TURN_OFFSET else "mm"
        if self.teach_value_input.placeholderText() != teach_hint:
            self.teach_value_input.setPlaceholderText(teach_hint)
        parameter_offset = self.parameter_combo.currentData()
        parameter_unit = PARAMETERS[parameter_offset][1] if parameter_offset is not None else ""
        parameter_hint = f"설정값 ({parameter_unit})" if parameter_unit else "설정값"
        if self.parameter_value_input.placeholderText() != parameter_hint:
            self.parameter_value_input.setPlaceholderText(parameter_hint)
        speed_key = (source,session.speed)
        if session.speed is not None and speed_key != self._displayed_speed:
            self.speed_input.setValue(session.speed)
            self._displayed_speed = speed_key
        if session.extended:
            index = session.parameter_base+self.parameter_combo.currentData()
            parameter_key = (source,index,session.parameters.get(index))
            if parameter_key != self._displayed_parameter:
                value = session.parameters.get(index)
                self.parameter_value_input.setText(parameter_text(self.parameter_combo.currentData(), value)
                                                   if value is not None else "")
                self._displayed_parameter = parameter_key
        self._refresh_debug(session)
        self._refresh_diagnostic_table(session, source)
        if self._live_status_visible():
            self._refresh_live_status(session, source)

    def _live_status_visible(self):
        return self.motion_tabs.currentWidget() is getattr(self, "live_status_page", None)

    def _refresh_live_status(self, session, source):
        """상태 조회 탭 표: 행 구성은 늘 같으므로 처음에 만들고 이후에는 바뀐 글자만 고친다."""
        table = self.live_status_table
        rows = live_status_rows(session, "TCP/IP" if source == "TCP" else "UART")
        if table.rowCount() != len(rows):
            table.clearSpans()
            table.setRowCount(len(rows))
            bold = QFont()
            bold.setBold(True)
            for index, entry in enumerate(rows):
                for column in range(3):
                    table.setItem(index, column, QTableWidgetItem(""))
                if entry[0] == "group":
                    table.setSpan(index, 0, 1, 3)
                    item = table.item(index, 0)
                    item.setFont(bold)
                    item.setForeground(QColor("#91d9ce"))
                    item.setBackground(QColor("#1d3340"))
        for index, entry in enumerate(rows):
            texts = (entry[1],) if entry[0] == "group" else entry[1:4]
            color = None if entry[0] == "group" else QColor("#e4edf3" if entry[4] else "#728895")
            for column, text in enumerate(texts):
                item = table.item(index, column)
                if item.text() != text:
                    item.setText(text)
                    item.setToolTip(text)
                if color is not None and item.foreground().color() != color:
                    item.setForeground(color)

    @staticmethod
    def _show_text(label, text):
        if label.text() != text:
            label.setText(text)
            label.setToolTip(text)

    @staticmethod
    def _position_display(session, axis):
        if axis not in session.positions:
            return "--"
        suffix = "" if session.fresh_position(axis) is not None else " (이전)"
        return f"{axis_value_text(axis, session.positions[axis])}{suffix}"

    def _refresh_debug(self, session):
        sensors = session.fresh_sensors
        position = session.y_position
        if sensors is not None:
            self.sensor_status_label.setText(f"Y: {position} · CT: {'감지' if sensors[0] else '미감지'}")
            self.sensor_status_label.setToolTip("원시 값: " + " · ".join(
                f"{name}={bit}" for name, bit in zip(SENSOR_NAMES, sensors)))
        else:
            self._show_text(self.sensor_status_label, "Y / CT: 확인 안 됨")
        grip = session.fresh_grip
        cap, vial = grip if grip is not None else (None, None)
        cap_text = "보유" if cap else "미보유" if cap is not None else "확인 안 됨"
        vial_text = "감지" if vial else "미감지" if vial is not None else "확인 안 됨"
        # F/W 2026-12-03부터 GSTA [07]은 바디 보유(Body Open/Close 둘 다 꺼짐). 이전 F/W는 표시하지 않는다.
        body = session.body_grip if grip is not None else None
        body_text = "" if body is None else f" · 바디: {'잡음' if body else '안 잡음'}"
        self._show_text(self.grip_status_label,
                        f"캡: {cap_text}{body_text} · 바이알(Forward 마지막 감지): {vial_text}")
        following = self._model_follow_session() is session
        for control in self.model_preview_controls:
            control.setEnabled(not following)
        self.live_model_label.setVisible(following)
        if not following:
            self.device_model_view.set_device_pose(None)
            if self.z_limit_preview_status.text().endswith("(장비)"):
                self._set_z_preview(self.z_preview_slider.value())
            return
        pose = pose_from_session(session)
        z, r = session.live_position("Z"), session.live_position("R")
        r_text = f"{pose.r_degrees % 360:.0f}°" if pose.r_degrees is not None else "--"
        self._show_text(self.live_model_label,
                        f"Y: {position or '확인 안 됨'} · 캡: {cap_text} · "
                        f"Z: {axis_value_text('Z', z) if z is not None else '--'} · "
                        f"R: {axis_value_text('R', r) if r is not None else '--'} ({r_text})")
        if sensors is not None:
            limit = "상한" if pose.z_upper_limit else "하한" if pose.z_lower_limit else "미감지"
            self._show_text(self.z_limit_preview_status, f"Z 리미트 · {limit} (장비)")
        self.device_model_view.set_device_pose(pose)

    def _refresh_diagnostic_table(self, session, source):
        name = session.diagnostic_name
        data = session.diagnostics.get(name)
        rows = self._diagnostic_rows(session, name)
        key = (source, name, rows)
        if key != getattr(self, "_diagnostic_display", None):
            self._diagnostic_display = key
            self.diagnostic_table.setRowCount(len(rows))
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    self.diagnostic_table.setItem(i, j, QTableWidgetItem(value))
        if name and data:
            age = int(session.clock() - session.diagnostic_at[name])
            caption = f"{name} · 조회 당시 값 · {age}초 전"
        elif name:
            caption = f"{name} · 확인된 데이터 없음"
        else:
            caption = "SL 상태 · CD 제어값 · PL 설정"
        self._show_text(self.diagnostic_label, caption)
        if name == "CD" and data:
            self.diagnostic_label.setToolTip(caption + "\n이동 요청값: ABS는 절대 좌표, REL은 이동량입니다.")
        saved = [query for query in ("SL", "CD", "PL") if session.diagnostics.get(query)]
        self.status_excel_button.setEnabled(bool(saved))
        tip = (f"{' · '.join(saved)} 마지막 조회 값을 엑셀(.xlsx)로 저장합니다. 조회하지 않은 항목은 '조회 안 됨'으로 남깁니다."
               if saved else "SL · CD · PL 중 하나 이상 조회한 뒤 저장할 수 있습니다.")
        if self.status_excel_button.toolTip() != tip:
            self.status_excel_button.setToolTip(tip)

    def _diagnostic_rows(self, session, name):
        """Status 표에 보여줄 (항목, 값) 행. 엑셀 저장도 같은 값을 쓴다."""
        data = session.diagnostics.get(name)
        rows = []
        if data and name == "SL":
            state = data["STATE"]
            rows = [
                ("상태", "일시정지" if state.paused else "대기" if state.idle else "동작 중"),
                ("HOME", "완료" if state.homed else "필요"),
                ("오류", state.error_code if state.error else "없음"),
                ("단계", _phase_name(state.phase)),
                ("동작 번호 / 결과", f"{state.operation} / {RESULT_NAMES[state.result]}" if state.has_operation else "--"),
                *[(f"{sensor} (원시)", str(bit)) for sensor, bit in zip(SENSOR_NAMES, data["SENSOR"])],
            ]
        elif data and name == "CD":
            count, limit, phase, paused, busy = data["LR"]
            rows = [
                # CD의 TARGET_Z/R은 F/W 내부 pulse라 화면에서만 mm·바퀴로 바꾼다.
                ("Z 이동 요청값 (mm)", pulse_value_text("Z", data["TARGET_Z"])),
                ("R 이동 요청값 (바퀴)", pulse_value_text("R", data["TARGET_R"])),
                ("Z 최근 읽기 (mm)", self._position_display(session, "Z")),
                ("R 최근 읽기 (바퀴)", self._position_display(session, "R")),
                ("속도", f"{data['SPEED']} %"),
                ("Longrun 완료", f"{count} / {limit or '무제한'}"),
                ("Longrun 구간", ("DECAP" if phase == 0 else "CAP") + (" · 일시정지" if paused else "")),
            ]
        elif data and name == "PL":
            for index, value in sorted(data.items()):
                offset = index - session.parameter_base if session.parameter_base is not None else -1
                title, unit = PARAMETERS[offset] if 0 <= offset < len(PARAMETERS) else ("", "")
                rows.append((f"{index} {title}", f"{parameter_text(offset, value)} {unit}".strip()))
        return rows

    def _diagnostic_time(self, session, name):
        """조회 응답을 받은 실제 시각(세션 시계는 monotonic이라 현재 시각에서 경과 시간을 뺀다)."""
        elapsed = session.clock() - session.diagnostic_at[name]
        return datetime.now() - timedelta(seconds=max(elapsed, 0))

    def _status_sheets(self, session, source, saved_at):
        """EXCEL SAVE 시트 구성: 정보 · SL · CD · PL."""
        titles = {"SL": "SL 상태", "CD": "CD 제어값", "PL": "PL 모션 설정"}
        times = {name: self._diagnostic_time(session, name) for name in titles if session.diagnostics.get(name)}
        stamp = lambda moment: f"{moment:%Y-%m-%d %H:%M:%S}"
        info = [("저장 시각", stamp(saved_at)), ("연결 경로", source),
                ("F/W 버전", session.version or "--"),
                ("API", "확장 API" if session.extended else "기존 API" if session.schema == 0 else "확인 중"),
                ("PL 시작 번호", session.parameter_base if session.parameter_base is not None else "--"),
                ("단위", "Z = mm, R = 바퀴(1바퀴 = 230400 pulse)")]
        info += [(f"{titles[name]} 조회 시각", stamp(times[name]) if name in times else "조회 안 됨")
                 for name in titles]
        sheets = [Sheet("정보", f"Vial Decapper 상태 기록 · {stamp(saved_at)}", ("항목", "값"), info, (24, 48))]
        missing = lambda name: [(f"조회 안 됨 · Status 탭의 {name} 버튼으로 먼저 조회하세요.",)]
        for name in ("SL", "CD"):
            title = f"{titles[name]} · " + (f"조회 {stamp(times[name])}" if name in times else "조회 안 됨")
            rows = self._diagnostic_rows(session, name) if name in times else missing(name)
            sheets.append(Sheet(name, title, ("항목", "값"), rows, (28, 28)))
        rows = missing("PL")
        if "PL" in times:
            rows = []
            for index, value in sorted(session.diagnostics["PL"].items()):
                offset = index - session.parameter_base if session.parameter_base is not None else -1
                title, unit = PARAMETERS[offset] if 0 <= offset < len(PARAMETERS) else ("", "")
                text = parameter_text(offset, value)
                try:  # 화면과 같은 자릿수로 반올림한 값을 엑셀 숫자로 저장
                    number = float(text)
                    shown = int(number) if number.is_integer() and "." not in text else number
                except ValueError:
                    shown = text
                rows.append((index, title or "(알 수 없는 항목)", shown, unit))
        title = f"{titles['PL']} · " + (f"조회 {stamp(times['PL'])}" if "PL" in times else "조회 안 됨")
        sheets.append(Sheet("PL", title, ("번호", "항목", "값", "단위"), rows, (8, 28, 16, 12)))
        return sheets

    def _save_status_excel(self):
        source = self.transport_combo.currentData()
        session = self.sessions[source]
        if not any(session.diagnostics.get(name) for name in ("SL", "CD", "PL")):
            return
        saved_at = datetime.now()
        default = f"vial_decapper_status_{source}_{saved_at:%Y%m%d_%H%M%S}.xlsx"
        path, _ = QFileDialog.getSaveFileName(self, "SL · CD · PL 엑셀 저장", default, "Excel (*.xlsx)")
        if not path:
            return
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            write_xlsx(path, self._status_sheets(session, source, saved_at))
        except OSError as error:
            self._log_error(f"EXCEL SAVE 실패: {error} (파일이 엑셀에서 열려 있으면 닫고 다시 저장하세요)")
            return
        self._append_log(f"EXCEL SAVE: {path}")

    def _apply_teach(self):
        session = self._selected_session()
        offset = self.teach_target_combo.currentData()
        parsed = decimal_input(self.teach_value_input.text())
        if parsed is None:
            self._log_error("티칭 값은 Z는 mm, R DECAP은 0.1바퀴 단위 숫자로 입력하세요.")
            return
        value, wire = parsed
        issue = session.parameter_issue(offset, value)
        if issue:
            self._log_error(f"TEACH 적용 안 함: {issue}")
            return
        self._send_motion_command(f"TEACH {session.parameter_base+offset},{wire}")

    def _save_all_settings(self):
        """Teaching 'EEPROM 저장' 버튼: 확인 후 SAVE 1(RAM 설정 전체를 EEPROM에)."""
        session = self._selected_session()
        answer = QMessageBox.question(
            self, "EEPROM 저장",
            "장비 RAM의 설정 전체(적용한 티칭 위치·모션 설정)를 EEPROM에 저장할까요?\n\n"
            "저장하지 않은 SAVE Z 캡처값은 지워집니다.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self._selected_session() is not session or not session.connected:
            self._log_error("연결/경로가 바뀌어 EEPROM 저장(SAVE 1)을 보내지 않았습니다.")
            return
        self._send_motion_command("SAVE 1")

    def _save_captured_axis(self, axis):
        session = self._selected_session()
        value = session.captured_targets.get(axis)
        if value is None or not session.can_capture_teaching:
            return
        target = "Z CAP UP" if axis == "Z" else "R DECAP"
        note = ("\n장비는 캡처한 위치를 그대로 저장하며, 이후 설정 조회(PGET)는 0.1바퀴로 반올림해 보여줍니다."
                if axis == "R" else "")
        answer = QMessageBox.question(self, "EEPROM 축별 저장",
                                      f"{target}에 {axis_value_text(axis, value)}을 저장할까요?{note}",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if (self._selected_session() is not session or not session.can_capture_teaching
                or session.captured_targets.get(axis) != value):
            self._log_error("장비 상태 또는 캡처값이 바뀌었습니다. 다시 캡처하세요.")
            return
        self._send_motion_command(f"SAVE {axis}")

    def _read_parameter(self):
        session = self._selected_session()
        if session.extended:
            self._send_motion_command(f"PGET {session.parameter_base+self.parameter_combo.currentData()}")

    def _apply_parameter(self):
        session = self._selected_session()
        offset = self.parameter_combo.currentData()
        parsed = decimal_input(self.parameter_value_input.text())
        if parsed is None:
            self._log_error("설정값을 숫자로 입력하세요(Z 항목은 mm, R 리미트는 바퀴 단위 소수 가능).")
            return
        value, wire = parsed   # 장비 명령 단위 그대로(Z mm, R 바퀴)
        reason = session.parameter_issue(offset, value)
        if reason:
            self._log_error(reason)
            self._show_text(self.setting_status_label, reason)
            return
        self._send_motion_command(f"PL {session.parameter_base+offset},{wire}")

    def _open_pl_road(self):
        source = self.transport_combo.currentData()
        session = self.sessions[source]
        if not session.extended or session.parameter_base is None:
            return
        if session.missing_parameters():
            self._log_error("PL ROAD · 장비 설정을 아직 모두 읽지 못했습니다. PL 조회 후 다시 누르세요.")
            return
        start = self.pl_road_path or next((p for p in (DEFAULT_PL_FILE, DEFAULT_PL_FILE.parent) if p.exists()),
                                          Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "PL ROAD · 엑셀 PL 파일 선택", str(start), "Excel (*.xlsx)")
        if not path:
            return
        try:
            workbook = read_pl_workbook(path)
        except PlRoadError as error:
            self._log_error(f"PL ROAD · {error}")
            QMessageBox.warning(self, "PL ROAD", str(error))
            return
        self.pl_road_path = Path(path)
        dialog = PlRoadDialog(self, session, workbook)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changes():
            return
        run = PlRoadRun(session, dialog.preset.label, dialog.changes())
        self.pl_road_runs[source] = run
        self._append_log(f"PL ROAD 시작 · {workbook.path.name} · {run.label} · {run.total}개: " + ", ".join(
            f"{session.parameter_base + offset} {PARAMETERS[offset][0]}={wire}" for offset, _, wire in run.items))
        self._tick_pl_road(source)
        self._refresh_device_controls()

    def _tick_rel_move_after_read(self, source, session):
        """REL Send 때 최근 위치가 없어 먼저 보낸 읽기의 응답이 오면, 그 위치를 기준으로 REL MOVE를 이어서 보낸다."""
        pending = self._rel_move_after_read
        if pending is None or pending[1] is not session:
            return
        if source != pending[0] or source != self.transport_combo.currentData() or not session.connected:
            self._rel_move_after_read = None
            return
        if session.pending or session.queue or source in self._deferred_commands:
            return   # 읽기 응답을 아직 기다리는 중
        self._rel_move_after_read = None
        _, _, axis, value, wire = pending
        if session.fresh_position(axis) is None:
            self._log_error(f"현재 {axis} 위치를 읽지 못해 MOVE R {axis} {wire}를 보내지 않았습니다.")
            return
        self._teaching_move("R", axis, value, wire, read_first=False)

    def _tick_move_auto_read(self, source, session):
        """HOME·ORG·READY·MOVE가 끝나면(완료·STOP·오류) Read 버튼과 같은 위치 읽기(RPOS 또는 GPOS 축)를 한 번 보낸다."""
        if self._move_auto_read is None or self._move_auto_read[1] is not session:
            return
        if (source != self._move_auto_read[0] or source != self.transport_combo.currentData()
                or not session.connected or session.disconnected_during_motion):
            self._move_auto_read = None
            return
        if (session.motion_wait or session.stop_wait or session.pending or session.queue
                or source in self._deferred_commands):
            return   # 아직 움직이는 중이거나, 다른 응답을 기다리거나, MOVE가 보류돼 아직 안 나간 경우
        self._move_auto_read = None
        self._send_rpos_command()

    def _tick_pl_road(self, source):
        run = self.pl_road_runs.get(source)
        if run is None:
            return
        run.step()
        if not run.finished:
            return
        del self.pl_road_runs[source]
        done = ", ".join(f"{index} {PARAMETERS[offset][0]} "
                         f"{parameter_text(offset, before) if before is not None else '미조회'}→{parameter_text(offset, after)}"
                         for index, offset, before, after in run.applied)
        if run.error:
            run.session.setting_text = f"PL ROAD 중지 · {len(run.applied)}/{run.total} 적용 후: {run.error}"
            self._log_error(f"PL ROAD 중지 · {run.label} · {len(run.applied)}/{run.total} 적용 후 실패: {run.error}"
                            + (f" · 적용된 항목: {done}" if done else ""))
            QMessageBox.warning(self, "PL ROAD 중지",
                                f"{run.label}\n{len(run.applied)}/{run.total}개 적용 후 중지했습니다.\n\n{run.error}\n\n"
                                "이미 적용된 항목은 RAM에만 바뀌어 있습니다(EEPROM 저장 안 함).")
            return
        run.session.setting_text = f"PL ROAD 완료 · {run.label} · {run.total}개 RAM 적용 확인"
        self._append_log(f"PL ROAD 완료 · {run.label} · {run.total}개 RAM 적용 확인: {done}")
        answer = QMessageBox.question(
            self, "PL ROAD · EEPROM 저장",
            f"{run.label} 값 {run.total}개를 RAM에 적용하고 확인했습니다.\n\nEEPROM에도 저장할까요?\n"
            "저장하지 않으면 전원을 껐다 켜면 이전 값으로 돌아갑니다.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.transport_combo.currentData() != source or not run.session.connected:
            self._log_error("PL ROAD · 연결/경로가 바뀌어 EEPROM 저장(SAVE)을 보내지 않았습니다.")
            return
        # F/W 2026-12-01부터는 SAVE도 SAVE 1과 같지만, 이전 F/W는 인자 없는 SAVE를 INVALID로 거부하므로 SAVE 1을 보낸다
        self._send_motion_command("SAVE 1")
