"""사용 가이드(docs/user-guide) 그림을 실제 메인 창 + 시뮬레이터(TCP)로 다시 찍는다.

실행: .venv\\Scripts\\python.exe tools\\capture_user_guide.py
그 다음 PDF: .venv\\Scripts\\python.exe tools\\build_user_guide_pdf.py

- 장비에 연결하지 않는다. 시뮬레이터를 127.0.0.1의 빈 포트에 띄워 연결한다.
- 창은 화면 밖 좌표에 잠깐 뜬다(일반 Windows 모드여야 실제와 같은 한글 글꼴로 그려진다).
- 그림마다 빨간 테두리와 번호를 덧그려 docs/user-guide/img/*.png로 저장한다.
  번호 순서는 guide.html의 설명과 맞춰 두었으므로, 번호를 바꾸면 guide.html도 고친다.
- 2~3분 걸린다(HOME·DECAP·CAP·LR을 시뮬레이터에서 실제로 돌린다).
- PL ROAD 대화상자는 실제 PL 엑셀(ui/pl_road.DEFAULT_PL_FILE)의 임시 복사본으로 연다(원본은 읽기만).
- 확인창·대화상자는 잠깐 띄워 찍은 뒤 '아니요/취소'로 닫는다(장비 설정을 바꾸지 않는다).
- 툴팁 문구는 그림 대신 화면에 출력하므로, guide.html의 예시 문구와 비교할 때 쓴다.
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
IMG = ROOT / "docs" / "user-guide" / "img"
IMG.mkdir(parents=True, exist_ok=True)
DATA = Path(tempfile.mkdtemp(prefix="vial_guide_")) / "DATA"   # LR 기록 파일은 임시 폴더로
os.environ["VIAL_DECAPPER_DATA_DIR"] = str(DATA)

from PySide6.QtCore import QElapsedTimer, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtNetwork import QHostAddress
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QGroupBox, QLineEdit, QPushButton, QTabWidget

app = QApplication([])
from simulator.window import SimulatorWindow  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.pl_road import DEFAULT_PL_FILE  # noqa: E402

W, H = 1600, 950
sim = SimulatorWindow()
w = MainWindow()
w.resize(W, H)
w.move(-4000, 40)
w.show()
sim.move(-3000, 900)
sim.show()
sim.server.listen(QHostAddress("127.0.0.1"), 0)
dev = sim.device
sim.vial_checkbox.setChecked(True)
QTest.qWait(300)


def wait(pred, ms=20000):
    timer = QElapsedTimer()
    timer.start()
    while not pred() and timer.elapsed() < ms:
        QTest.qWait(20)
    return pred()


def button(text, root=None):
    timer = QElapsedTimer()
    timer.start()
    while timer.elapsed() < 3000:   # 화면 갱신 중 잠깐 안 보일 수 있어 3초까지 기다린다
        for b in (root or w).findChildren(QPushButton):
            if b.text() == text and b.isVisible():
                return b
        QTest.qWait(50)
    near = [(b.text(), b.isVisible()) for b in (root or w).findChildren(QPushButton) if text in b.text()]
    raise LookupError(f"{text} · 비슷한 버튼(글자, 보임): {near} · 현재 탭: {w.motion_tabs.currentIndex()}")


def rect_of(widget, pad=3):
    top = widget.mapTo(w, QPoint(0, 0))
    return QRect(top.x() - pad, top.y() - pad, widget.width() + 2 * pad, widget.height() + 2 * pad)


def union(*widgets, pad=3):
    r = rect_of(widgets[0], pad)
    for x in widgets[1:]:
        r = r.united(rect_of(x, pad))
    return r


def group(title):
    return [g for g in w.findChildren(QGroupBox) if g.title().replace("&&", "&").startswith(title)][0]


def motion_rect():
    """'Teaching & Motion' 상자 + 왼쪽 번호가 들어갈 여백."""
    r = rect_of(group("Teaching"), 0)
    return QRect(r.x() - 26, r.y() - 16, r.width() + 32, r.height() + 22)


def cell_rect(table, row, column, pad=2):
    r = table.visualItemRect(table.item(row, column))
    top = table.viewport().mapTo(w, r.topLeft())
    return QRect(top.x() - pad, top.y() - pad, r.width() + 2 * pad, r.height() + 2 * pad)


def grab_dialog(name, delay=1200):
    """곧 열릴 모달 대화상자를 찍고 '아니요/취소'로 닫는다(누르기 전에 호출)."""
    def run():
        box = QApplication.activeModalWidget()
        if box is None:
            print("대화상자 없음:", name)
            return
        box.grab().save(str(IMG / f"{name}.png"))
        print("저장:", name, "(대화상자)", box.width(), "x", box.height())
        box.reject()
    QTimer.singleShot(delay, run)


def shot(name, marks=(), crop=None):
    """marks: [(번호, QRect[, "top"])] — 번호는 기본 왼쪽 가운데, "top"/"bottom"이면 위/아래 가운데.
    crop: None(창 전체), "motion", 또는 QRect(창 좌표)."""
    QTest.qWait(250)
    img = w.grab().toImage()
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    font = QFont("Malgun Gothic")
    font.setPixelSize(16)
    font.setBold(True)
    for mark in marks:
        number, r = mark[0], mark[1]
        p.setPen(QPen(QColor("#e5322d"), 3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 5, 5)
        d = 26
        where = mark[2] if len(mark) > 2 else "left"
        if where == "top":
            cx, cy = r.center().x(), r.top() - 2
        elif where == "bottom":
            cx, cy = r.center().x(), r.bottom() + 2
        else:
            cx, cy = max(15, r.left() - 15), r.center().y()
        badge = QRect(cx - d // 2, cy - d // 2, d, d)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#e5322d"))
        p.drawEllipse(badge)
        p.setFont(font)
        p.setPen(QColor("white"))
        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(number))
    p.end()
    if crop == "motion":
        crop = motion_rect()
    if crop is not None:   # 창 좌표 → 장치 픽셀(화면 배율 125% 등)
        k = img.devicePixelRatio()
        crop = QRect(int(crop.x() * k), int(crop.y() * k), int(crop.width() * k), int(crop.height() * k))
        img = img.copy(crop.intersected(QRect(0, 0, img.width(), img.height())))
    img.save(str(IMG / f"{name}.png"))
    print("저장:", name, img.width(), "x", img.height())


# 1. 첫 화면(연결 전) — 표지
w.motion_tabs.setCurrentIndex(0)
ip, port, conn = w.ip_address_input, w.port_input, w.connect_button
shot("01_overview")

# 2. 연결 막대(3장) · 연결 직후 전체 화면(2장)
ip.setText("127.0.0.1")
port.setText(str(sim.server.serverPort()))
# 막대 위쪽에 여백이 없어 번호는 칸 아래 가운데에 둔다(왼쪽에 두면 "TCP/IP"·"Renode" 글자를 가림).
shot("02_connect_bar", [(1, rect_of(ip), "bottom"), (2, rect_of(port), "bottom"), (4, rect_of(conn), "bottom"),
                        (3, union(w.cr_checkbox, w.lf_checkbox), "bottom")],
     crop=QRect(rect_of(ip).left() - 70, 0, W - rect_of(ip).left() + 70, rect_of(conn).bottom() + 18))
conn.click()
wait(lambda: "Disconnect" in conn.text())
QTest.qWait(1500)
shot("03_connected", [(1, rect_of(conn.parentWidget(), -2)),
                      (2, rect_of(group("Vial Decapper Image"), -4)),
                      (3, rect_of(group("Teaching"), -4)),
                      (4, rect_of(group("자동 조회"), -4)),
                      (5, rect_of(group("Command"), -4))])

# 3. HOME 후 Test 탭(4장)
button("HOME").click()
wait(lambda: dev.homed and not dev.busy, 30000)
QTest.qWait(1500)
shot("04_test_tab", [(1, rect_of(w.device_state_label)),
                     (2, union(button("정지 · STOP"), button("오류 해제"))),
                     (3, rect_of(w.motion_tabs.tabBar())),
                     (4, union(button("DECAP"), button("ORG")))], crop="motion")

# 3-1. 3D 미리보기 영역(2장) · 로그 영역(11장)
shot("14_preview_panel", [(1, rect_of(w.device_model_view, -6)),
                          (2, rect_of(w.carriage_slider)),
                          (3, union(w.z_preview_slider, w.r_preview_slider,
                                    w.findChild(QCheckBox, "cap_gripper_preview_check"),
                                    w.findChild(QCheckBox, "body_gripper_preview_check"))),
                          (4, rect_of(w.live_model_check))],
     crop=rect_of(group("Vial Decapper Image"), 4))
poll, command = group("자동 조회"), group("Command")
shot("15_logs", [(1, rect_of(poll.findChild(QTabWidget).tabBar())),
                 (2, union(*[b for b in poll.findChildren(QPushButton)]), "top"),
                 (3, rect_of(w.transport_combo)),
                 (4, union(w.command_input, button("Send", command)))],
     crop=union(poll, command, pad=8))

# 4. DECAP 동작 중(5장), 이어서 CAP
button("DECAP").click()
wait(lambda: dev.busy, 5000)
QTest.qWait(600)
shot("05_decap_running", crop="motion")
wait(lambda: not dev.busy, 40000)
QTest.qWait(1200)
button("CAP").click()
wait(lambda: dev.busy, 5000)
wait(lambda: not dev.busy, 40000)
QTest.qWait(1500)

# 5. Teaching 탭(6장)
w.motion_tabs.setCurrentIndex(1)
QTest.qWait(300)
w.rpos_read_button.click()
QTest.qWait(1200)
shot("07_teaching", [(1, union(w.move_mode_combo, w.move_send_button)),
                     (2, union(w.current_z_position_label, w.rpos_read_button)),
                     (3, union(w.teach_target_combo, w.teach_value_input)),
                     (4, union(w.findChild(QPushButton, "teach_save_z"), w.findChild(QPushButton, "teach_save_all"))),
                     (5, union(w.parameter_combo, w.parameter_value_input))], crop="motion")

grab_dialog("16_eeprom_dialog")
w.findChild(QPushButton, "teach_save_all").click()   # 확인창에서 '아니요' → SAVE 1을 보내지 않음

# 6. Status 탭 PL 조회(7장)
w.motion_tabs.setCurrentIndex(2)
page = w.motion_tabs.currentWidget()
button("PL", page).click()
wait(lambda: w.diagnostic_table.rowCount() > 3, 8000)
QTest.qWait(800)
shot("08_status", [(1, union(button("SL", page), button("PL", page)), "top"),
                   (2, rect_of(w.status_excel_button), "top"), (3, rect_of(button("PL ROAD", page)), "top"),
                   (4, rect_of(w.diagnostic_table))], crop="motion")

if DEFAULT_PL_FILE.exists():
    pl_copy = Path(tempfile.mkdtemp(prefix="vial_guide_pl_")) / DEFAULT_PL_FILE.name
    shutil.copy(DEFAULT_PL_FILE, pl_copy)
    QFileDialog.getOpenFileName = staticmethod(lambda *args, **kwargs: (str(pl_copy), ""))
    grab_dialog("17_pl_road_dialog", 1500)
    button("PL ROAD", page).click()   # 대화상자에서 '취소' → 아무것도 적용하지 않음
else:
    print("PL 엑셀이 없어 17_pl_road_dialog는 건너뜀:", DEFAULT_PL_FILE)

# 7. 상태 조회 탭(9장)
w.motion_tabs.setCurrentIndex(4)
QTest.qWait(2500)
shot("09_live_status", crop="motion")

# 8. 오류 표시(10장): 시뮬레이터에 E2871 주입 후 오류 해제
w.motion_tabs.setCurrentIndex(0)
sim.fault_choice.setCurrentIndex(sim.fault_choice.findData("E2871"))
sim.fault_button.click()
wait(lambda: "조치" in w.device_detail_label.text(), 8000)
QTest.qWait(800)
shot("10_error", [(1, union(w.device_state_label, w.device_detail_label)),
                  (2, rect_of(button("오류 상세")), "top"), (3, rect_of(button("오류 해제")), "top")], crop="motion")
button("오류 해제").click()
QTest.qWait(1500)

# 단일 연결 해제(같은 장비를 Longrun 탭에서 연결하기 위해)
conn.click()
wait(lambda: conn.text() == "Connect")
QTest.qWait(500)

# 9. Longrun 탭(8장): 준비 · 진행 중 · 3회 완료
panel = w.longrun_panel
w.motion_tabs.setCurrentWidget(panel)
panel.add_module("127.0.0.1")
panel.port_input.setValue(sim.server.serverPort())
panel.count_input.setValue(3)
panel.data_dir = lambda: DATA
panel.connect_selected()
module = panel.modules[0]
wait(lambda: module.session.ct_supported and panel.finite_button.isEnabled(), 20000)
QTest.qWait(600)
panel.table.scrollToBottom()
shot("11_longrun_ready", [(1, union(panel.select_all, button("선택 해제", panel))),
                          (2, rect_of(panel.table)),
                          (3, union(panel.port_input, panel.ct_reset_button)),
                          (4, union(panel.finite_button, panel.export_button))], crop="motion")
panel.finite_button.click()
QTest.qWait(2500)
panel.table.scrollToBottom()
shot("12_longrun_running", crop="motion")
wait(lambda: module.session.longrun_history and not module.recorder.active, 60000)
QTest.qWait(800)
panel.table.scrollToBottom()
panel.refresh()
shot("13_longrun_done", crop="motion")
row = len(panel.rows) - 1
print("진행 칸 툴팁:", panel.table.item(row, 5).toolTip().replace("\n", " / "))

# 10. CT 무시 켜고 바이알 없이 LR 3(8장)
sim.vial_checkbox.setChecked(False)
panel.ct_reset_button.click()
wait(lambda: module.session.ct_counts == (0, 0), 6000)
panel.ct_ignore_check.setChecked(True)
wait(lambda: module.session.ct_ignore is True and panel.finite_button.isEnabled(), 10000)
done = len(module.session.longrun_history)
panel.finite_button.click()
wait(lambda: len(module.session.longrun_history) > done and not module.recorder.active, 60000)
QTest.qWait(2500)
panel.table.scrollToBottom()
panel.refresh()
shot("18_longrun_ct_ignore", [(1, union(panel.ct_ignore_check, panel.ct_reset_button)),
                              (2, cell_rect(panel.table, row, 6), "top"), (3, cell_rect(panel.table, row, 5), "top")], crop="motion")
print("CT 칸 툴팁:", panel.table.item(row, 6).toolTip().replace("\n", " / "))

# 11. CT 무시 끄고 바이알 없이 LR → E2820(8장·10장)
panel.ct_ignore_check.setChecked(False)
wait(lambda: module.session.ct_ignore is False and panel.finite_button.isEnabled(), 10000)
panel.finite_button.click()
wait(lambda: module.session.state is not None and module.session.state.error, 30000)
wait(lambda: not module.recorder.active, 10000)
QTest.qWait(1500)
panel.table.scrollToBottom()
panel.refresh()
shot("19_longrun_error", [(1, cell_rect(panel.table, row, 4), "top"), (2, cell_rect(panel.table, row, 5), "top")], crop="motion")
print("상태 칸 툴팁:", panel.table.item(row, 4).toolTip().replace("\n", " / "))
print("진행 칸 툴팁:", panel.table.item(row, 5).toolTip().replace("\n", " / "))

# 12. 복구 확인: Longrun 연결 해제 → 상단 단독 연결 → 오류 해제
panel.disconnect_selected()
wait(lambda: not module.client.is_connected(), 5000)
QTest.qWait(500)
conn.click()
wait(lambda: "Disconnect" in conn.text())
w.motion_tabs.setCurrentIndex(0)
# 연결 직후 자동 조회가 줄지어 있을 때 누르면 앱이 "이전 명령의 응답을 기다리는 중입니다"로
# 거절한다(가이드 3장 안내와 같이). 사람이 하듯 1초 쉬고 다시 누른다(최대 5번).
cleared, tries = False, 0
while not cleared and tries < 5:
    tries += 1
    wait(lambda: w.findChild(QPushButton, "device_clear").isEnabled()
         and "확인 중" not in w.device_state_label.text(), 10000)
    QTest.qWait(1000)
    w.findChild(QPushButton, "device_clear").click()
    cleared = wait(lambda: not dev.fault_detail and "오류" not in w.device_state_label.text(), 3000)
print(f"복구 확인(단독 연결 → 오류 해제, {tries}번 누름):", "성공" if cleared else "실패", "|", w.device_state_label.text())

for path in sorted(DATA.glob("*.txt")):   # 가이드 8장 기록 예시와 비교용으로 끝 3줄만 보여 준다
    print("LR 기록 파일", path.name, "끝부분:")
    for line in path.read_text(encoding="utf-8").splitlines()[-3:]:
        print("   ", line)

sim.close()
w.close()
QTest.qWait(300)
# 이번 실행이 만든 임시 폴더(LR 기록, PL 엑셀 사본)를 지운다.
for folder in [DATA.parent] + ([pl_copy.parent] if "pl_copy" in globals() else []):
    shutil.rmtree(folder, ignore_errors=True)
