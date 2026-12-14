"""PL ROAD 비교 화면: 엑셀 값 열을 골라 장비 현재 값과 비교하고, 체크한 항목만 RAM에 적용한다."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ui.device_session import PARAMETERS, parameter_text, same_setting
from ui.pl_road import entry_value, plan_order

CHECK, NUMBER, ITEM, CURRENT, EXCEL, UNIT, STATE = range(7)
HEADERS = ("적용", "번호", "항목", "장비 현재값", "엑셀 값", "단위", "상태")
ERROR_COLOR = QColor("#c62828")
CHANGE_COLOR = QColor("#1565c0")


class PlRoadDialog(QDialog):
    def __init__(self, parent, session, workbook):
        super().__init__(parent)
        self.session, self.workbook = session, workbook
        self.setWindowTitle("PL ROAD · 엑셀 PL 불러오기")
        self.resize(820, 640)
        layout = QVBoxLayout(self)
        source = QLabel(f"파일: {workbook.path.name} · 시트 '{workbook.sheet}'")
        source.setToolTip(str(workbook.path))
        layout.addWidget(source)
        notes = list(workbook.notes)
        if workbook.base is not None and workbook.base != session.parameter_base:
            notes.append(f"엑셀 PL 시작 번호 {workbook.base} → 이 장비 {session.parameter_base}: 항목 이름으로 맞춥니다.")
        self.notes_label = QLabel("\n".join(notes))
        self.notes_label.setWordWrap(True)
        self.notes_label.setVisible(bool(notes))
        layout.addWidget(self.notes_label)

        row = QHBoxLayout()
        row.addWidget(QLabel("불러올 값 열"))
        self.preset_combo = QComboBox()
        self.preset_combo.setObjectName("pl_road_preset")
        for preset in workbook.presets:
            self.preset_combo.addItem(f"{preset.label} · 값 {len(preset.entries)}개")
        row.addWidget(self.preset_combo, 1)
        layout.addLayout(row)

        self.table = QTableWidget(len(PARAMETERS), len(HEADERS))
        self.table.setObjectName("pl_road_table")
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        header = self.table.horizontalHeader()
        for column in (CHECK, NUMBER, CURRENT, EXCEL, UNIT):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(ITEM, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(STATE, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)

        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)
        guide = QLabel("엑셀 값 칸은 더블클릭해 고칠 수 있습니다(엑셀 파일은 바뀌지 않음). "
                       "적용은 RAM에만 하고, 모두 확인되면 EEPROM 저장 여부를 묻습니다.")
        guide.setWordWrap(True)
        guide.setStyleSheet("font-size: 11px;")
        layout.addWidget(guide)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.apply_button = QPushButton("RAM 적용")
        self.apply_button.setObjectName("pl_road_apply")
        self.apply_button.clicked.connect(self.accept)
        close = QPushButton("닫기")
        close.clicked.connect(self.reject)
        buttons.addWidget(self.apply_button)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self._order = []
        self._updating = False
        self.preset_combo.currentIndexChanged.connect(self._load_preset)
        self.table.itemChanged.connect(self._item_changed)
        filled = next((i for i, preset in enumerate(workbook.presets) if preset.entries), 0)
        self.preset_combo.setCurrentIndex(filled)
        self._load_preset()

    @property
    def preset(self):
        return self.workbook.presets[self.preset_combo.currentIndex()]

    def changes(self):
        """적용 순서대로 [(offset, value, wire)]."""
        return list(self._order)

    def _set(self, row, column, text, editable=False):
        item = QTableWidgetItem(text)
        flags = Qt.ItemFlag.ItemIsEnabled
        if editable:
            flags |= Qt.ItemFlag.ItemIsEditable
        item.setFlags(flags)
        self.table.setItem(row, column, item)
        return item

    def _load_preset(self, *_):
        self._updating = True
        base = self.session.parameter_base
        for offset, (title, unit) in enumerate(PARAMETERS):
            entry = self.preset.entries.get(offset)
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            check.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(offset, CHECK, check)
            self._set(offset, NUMBER, str(base + offset))
            self._set(offset, ITEM, title)
            current = self.session.parameters.get(base + offset)
            self._set(offset, CURRENT, parameter_text(offset, current) if current is not None
                      else "미조회" if self.session.parameter_supported(offset) else "F/W 미지원")
            excel = self._set(offset, EXCEL, entry.text if entry else "", editable=True)
            if entry:
                excel.setToolTip(f"엑셀 {entry.row}행 {self.preset.column}열")
            self._set(offset, UNIT, unit)
        self._updating = False
        self._revalidate(default_check=True)

    def _item_changed(self, item):
        if self._updating:
            return
        if item.column() == EXCEL:
            self._revalidate(default_check=True, rows={item.row()})
        elif item.column() == CHECK:
            self._revalidate()

    def _row_value(self, offset):
        """(값, 명령 문자열, 문제) · 빈 칸이면 값 None."""
        text = self.table.item(offset, EXCEL).text().strip()
        entry = self.preset.entries.get(offset)
        if not text:
            return None, "", ""
        if entry and entry.issue and text == entry.text:
            return None, "", entry.issue   # 고치지 않은 엑셀 원본 문제
        return entry_value(text)

    def _revalidate(self, default_check=False, rows=None):
        self._updating = True
        base = self.session.parameter_base
        candidates, states = [], {}
        for offset in range(len(PARAMETERS)):
            check = self.table.item(offset, CHECK)
            value, wire, issue = self._row_value(offset)
            current = self.session.parameters.get(base + offset)
            if not self.session.parameter_supported(offset):
                state, kind = "장비 F/W 미지원 · 적용 안 함", "skip"
            elif issue:
                state, kind = f"오류 · {issue}", "error"
            elif value is None:
                state, kind = "빈 칸 · 적용 안 함", "skip"
            elif current is None:
                state, kind = "장비 값 미조회 · PL 조회 후 다시 여세요", "error"
            elif same_setting(offset, current, value):
                state, kind = "같음", "skip"
            else:
                state, kind = "변경", "change"
            if kind == "change":
                if default_check and (rows is None or offset in rows):
                    check.setCheckState(Qt.CheckState.Checked)
                check.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                if check.checkState() == Qt.CheckState.Checked:
                    candidates.append((offset, value, wire))
            else:
                check.setCheckState(Qt.CheckState.Unchecked)
                check.setFlags(Qt.ItemFlag.NoItemFlags)
            states[offset] = (state, kind)
        order, blocked = plan_order(self.session, candidates)
        position = {item[0]: number for number, item in enumerate(order, 1)}
        for offset, (state, kind) in states.items():
            if offset in blocked:
                state, kind = f"적용 불가 · {blocked[offset]}", "error"
            elif offset in position:
                current = self.session.parameters.get(base + offset)
                state = f"변경 {parameter_text(offset, current)} → {parameter_text(offset, order[position[offset] - 1][1])}"
                state += f" · 순서 {position[offset]}"
            item = self._set(offset, STATE, state)
            item.setToolTip(state)
            color = ERROR_COLOR if kind == "error" else CHANGE_COLOR if kind == "change" else None
            if color is not None:
                item.setForeground(QBrush(color))
        self._order = [] if blocked else order
        self.apply_button.setEnabled(bool(order) and not blocked)
        self.apply_button.setText(f"RAM 적용 ({len(order)}개)" if order and not blocked else "RAM 적용")
        if blocked:
            summary = f"체크한 항목 중 {len(blocked)}개가 입력 검사를 통과하지 못했습니다. 값을 고치거나 체크를 해제하세요."
        elif order:
            summary = f"{self.preset.label}: {len(order)}개 항목을 표시된 순서로 RAM에 적용합니다."
        else:
            summary = f"{self.preset.label}: 장비와 다른 값이 없습니다(빈 칸은 적용하지 않음)."
        self.summary_label.setText(summary)
        self._updating = False
