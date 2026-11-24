import sys

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QSplashScreen

from ui.branding import APP_NAME, APP_VERSION, asset_path

try:  # PyInstaller EXE: 더블클릭 직후 부트로더가 띄운 시작 화면
    import pyi_splash
except ImportError:
    pyi_splash = None


class StartupSplash:
    """EXE에서는 PyInstaller 시작 화면을, 소스 실행에서는 같은 이미지의 Qt 시작 화면을 쓴다."""

    def __init__(self):
        self.qt_splash = None
        if pyi_splash is None:
            pixmap = QPixmap(str(asset_path("splash.png")))
            if not pixmap.isNull():
                self.qt_splash = QSplashScreen(pixmap, Qt.WindowType.WindowStaysOnTopHint)
                self.qt_splash.show()
        self.message("프로그램을 시작하는 중…")

    def message(self, text):
        if pyi_splash is not None:
            try:
                pyi_splash.update_text(text)
            except Exception:
                pass  # 시작 화면이 이미 닫혔으면 무시
        elif self.qt_splash is not None:
            self.qt_splash.showMessage(f"  {text}", Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
                                       QColor("#9ad3ce"))
            QApplication.processEvents()

    def finish(self, window):
        if pyi_splash is not None:
            try:
                pyi_splash.close()
            except Exception:
                pass
        elif self.qt_splash is not None:
            self.qt_splash.finish(window)


def _set_windows_app_id():
    """작업 표시줄이 python.exe 아이콘 대신 앱 아이콘을 쓰도록 Windows 앱 ID를 지정한다."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"VialDecapper.Control.{APP_VERSION}")
        except (AttributeError, OSError):
            pass


def main() -> int:
    _set_windows_app_id()
    application = QApplication(sys.argv)
    application.setApplicationName(APP_NAME)
    application.setApplicationVersion(APP_VERSION)
    application.setWindowIcon(QIcon(str(asset_path("app_icon.ico"))))

    splash = StartupSplash()
    splash.message("화면 구성 중…")
    from ui.main_window import MainWindow  # 시작 화면을 먼저 띄운 뒤 무거운 UI 모듈을 불러온다
    window = MainWindow()
    splash.message("통신 준비 완료")

    # 메인 창을 0.3초 동안 서서히 나타낸다.
    window.setWindowOpacity(0.0)
    window.show()
    splash.finish(window)
    fade = QPropertyAnimation(window, b"windowOpacity", window)
    fade.setDuration(300)
    fade.setStartValue(0.0)
    fade.setEndValue(1.0)
    fade.setEasingCurve(QEasingCurve.Type.OutCubic)
    fade.start()
    return application.exec()


if __name__ == "__main__":
    sys.exit(main())
