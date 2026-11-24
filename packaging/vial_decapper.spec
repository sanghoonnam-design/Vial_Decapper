# -*- mode: python ; coding: utf-8 -*-
# Vial Decapper 제어 프로그램 단일 EXE 빌드 설정(PyInstaller).
# 빌드: .venv\Scripts\python.exe -m PyInstaller packaging\vial_decapper.spec --noconfirm --clean
# 결과: dist\Vial Decapper.exe  (아이콘·시작 화면 이미지는 tools\make_brand_assets.py 로 만든다)
import sys
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct,
                                                 StringTable, VarFileInfo, VarStruct, VSVersionInfo)

ROOT = Path(SPECPATH).resolve().parent
sys.path.insert(0, str(ROOT))
from ui.branding import APP_DESCRIPTION, APP_NAME, APP_VERSION  # 버전은 branding.py 한곳에서 관리

ASSETS = ROOT / "assets"
numbers = tuple(int(part) for part in APP_VERSION.split(".")) + (0,) * (4 - len(APP_VERSION.split(".")))
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, mask=0x3F, flags=0x0,
                      OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable("041204B0", [
            StringStruct("FileDescription", APP_DESCRIPTION),
            StringStruct("FileVersion", APP_VERSION),
            StringStruct("InternalName", APP_NAME),
            StringStruct("OriginalFilename", f"{APP_NAME}.exe"),
            StringStruct("ProductName", APP_NAME),
            StringStruct("ProductVersion", APP_VERSION),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0412, 1200])]),
    ],
)

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    datas=[(str(ASSETS / "app_icon.ico"), "assets"), (str(ASSETS / "app_icon.png"), "assets"),
           (str(ASSETS / "splash.png"), "assets")],
    excludes=["tkinter"],  # 앱은 tkinter를 쓰지 않는다(시작 화면용 Tcl/Tk는 Splash가 따로 넣는다)
)
# 앱은 Qt 번역 파일(.qm)을 불러오지 않으므로 빼서 EXE 크기와 시작 시 압축 해제량을 줄인다.
a.datas = [entry for entry in a.datas if "translations" not in entry[0].replace("\\", "/").split("/")]
pyz = PYZ(a.pure)

# 더블클릭 직후 압축을 푸는 동안 보이는 시작 화면. 문구는 구분선 아래 왼쪽에 표시된다.
splash = Splash(
    str(ASSETS / "splash.png"),
    binaries=a.binaries,
    datas=a.datas,
    text_pos=(26, 304),
    text_size=10,
    # PyInstaller는 글꼴 이름을 Tcl 스크립트에 따옴표 없이 넣으므로, 띄어쓰기 있는 이름은
    # Tcl 중괄호로 감싼다. 감싸지 않으면 스크립트가 실패해 빈 'tk' 창만 뜬다.
    text_font="{Malgun Gothic}",
    text_color="#9ad3ce",
    always_on_top=True,
)

exe = EXE(
    pyz,
    a.scripts,
    splash,
    splash.binaries,
    a.binaries,
    a.datas,
    [],
    name=APP_NAME,
    console=False,
    upx=False,
    icon=str(ASSETS / "app_icon.ico"),
    version=version_info,
)
