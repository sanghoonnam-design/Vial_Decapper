"""앱 이름·버전과 아이콘/시작 화면 파일 경로(소스 실행과 PyInstaller EXE 모두 지원)."""
from pathlib import Path
import sys

APP_NAME = "Vial Decapper"
APP_DESCRIPTION = "Vial Decapper Control Software"
APP_VERSION = "1.0.0"


def asset_path(name):
    """assets 폴더의 파일 경로. EXE에서는 PyInstaller가 풀어 둔 임시 폴더를 쓴다."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / name
