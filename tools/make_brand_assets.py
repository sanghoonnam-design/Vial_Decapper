"""앱 아이콘(app_icon.png/.ico)과 시작 화면(splash.png)을 그려 assets 폴더에 저장한다.

실행: .venv\\Scripts\\python.exe tools\\make_brand_assets.py
디자인을 바꾸면 이 스크립트를 다시 실행한 뒤 EXE를 다시 빌드한다.
"""
from pathlib import Path
import struct
import sys

# 오프스크린 모드는 글꼴이 없어 글자가 네모로 그려지므로 Windows 기본 플랫폼으로 그린다(창은 띄우지 않음).
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QGuiApplication, QImage, QLinearGradient,
                           QPainter, QPainterPath, QPen, QRadialGradient)

from ui.branding import APP_DESCRIPTION, APP_NAME, APP_VERSION

ASSETS = ROOT / "assets"
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)

NAVY_TOP, NAVY_BOTTOM = QColor("#1d4157"), QColor("#0b1620")
TEAL, TEAL_LIGHT, GOLD, GOLD_DARK = QColor("#4fb8a8"), QColor("#a8e8dd"), QColor("#e3b544"), QColor("#a87a1c")


def draw_icon(painter, size):
    """size×size 영역에 아이콘을 그린다. 기준 좌표 256을 비율로 줄여 쓴다.

    청록→남색 둥근 사각형 위에 흰 유리 바이알(민트 용액)과, 살짝 기울어 들린 호박색 캡,
    캡 옆의 짧은 회전 화살표(DECAP)를 둔다. 작은 크기에서도 읽히도록 굵은 면 위주로 그린다."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 256, size / 256)

    # 바탕: 테두리 없는 둥근 사각형과 대각선 그라데이션, 위쪽 은은한 하이라이트
    tile = QRectF(12, 12, 232, 232)
    background = QLinearGradient(tile.topLeft(), tile.bottomRight())
    background.setColorAt(0, QColor("#1fb3a1"))
    background.setColorAt(0.55, QColor("#13607a"))
    background.setColorAt(1, QColor("#0b2a40"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(background)
    painter.drawRoundedRect(tile, 54, 54)
    shine = QLinearGradient(0, 12, 0, 128)
    shine.setColorAt(0, QColor(255, 255, 255, 46))
    shine.setColorAt(1, QColor(255, 255, 255, 0))
    painter.setBrush(shine)
    painter.drawRoundedRect(tile, 54, 54)
    painter.setPen(QPen(QColor(255, 255, 255, 40), 2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(tile.adjusted(1, 1, -1, -1), 53, 53)

    # 바이알 그림자
    painter.setPen(Qt.PenStyle.NoPen)
    shadow = QRadialGradient(QPointF(128, 214), 58)
    shadow.setColorAt(0, QColor(0, 0, 0, 90))
    shadow.setColorAt(1, QColor(0, 0, 0, 0))
    painter.setBrush(shadow)
    painter.drawEllipse(QPointF(128, 214), 58, 14)

    # 유리 몸체(굵은 흰 윤곽 + 옅은 유리면)와 목
    painter.setBrush(QColor(255, 255, 255, 46))
    painter.setPen(QPen(QColor("#f4fbfd"), 9))
    painter.drawRoundedRect(QRectF(88, 104, 80, 108), 20, 20)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#f4fbfd"))
    painter.drawRoundedRect(QRectF(98, 90, 60, 18), 7, 7)

    # 민트 용액과 유리 반사광
    liquid = QLinearGradient(0, 146, 0, 206)
    liquid.setColorAt(0, QColor("#8ff5e3"))
    liquid.setColorAt(1, QColor("#22c3ab"))
    painter.setBrush(liquid)
    painter.drawRoundedRect(QRectF(97, 146, 62, 58), 12, 12)
    painter.setBrush(QColor(255, 255, 255, 120))
    painter.drawEllipse(QRectF(104, 144, 48, 8))                # 액면
    painter.setBrush(QColor(255, 255, 255, 170))
    painter.drawRoundedRect(QRectF(101, 116, 9, 70), 4.5, 4.5)  # 반사광

    # 살짝 기울어 들린 호박색 캡
    painter.save()
    painter.translate(134, 62)
    painter.rotate(-14)
    cap_rect = QRectF(-42, -19, 84, 38)
    cap = QLinearGradient(0, -19, 0, 19)
    cap.setColorAt(0, QColor("#ffd166"))
    cap.setColorAt(1, QColor("#e08a00"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(0, 0, 0, 60))
    painter.drawRoundedRect(cap_rect.translated(0, 5), 11, 11)  # 캡 그림자
    painter.setBrush(cap)
    painter.drawRoundedRect(cap_rect, 11, 11)
    painter.setBrush(QColor(255, 255, 255, 90))
    painter.drawRoundedRect(QRectF(-34, -14, 68, 7), 3.5, 3.5)  # 캡 윗면 광택
    painter.setPen(QPen(QColor(150, 80, 0, 150), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for x in (-22, -7, 8, 23):                                  # 캡 홈
        painter.drawLine(QPointF(x, -2), QPointF(x, 12))
    painter.restore()

    # 캡 왼쪽의 회전 화살표(풀리는 방향)
    painter.setPen(QPen(QColor("#ffffff"), 10, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawArc(QRectF(44, 40, 76, 76), 110 * 16, 95 * 16)
    head = QPainterPath()
    head.moveTo(84, 26)
    head.lineTo(104, 42)
    head.lineTo(80, 50)
    head.closeSubpath()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#ffffff"))
    painter.drawPath(head)
    painter.restore()


def icon_image(size):
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    draw_icon(painter, size)
    painter.end()
    return image


def png_bytes(image):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def write_ico(path, sizes):
    """PNG 압축 항목으로 된 다중 해상도 ICO(Windows Vista 이후 표준)를 직접 쓴다."""
    images = [png_bytes(icon_image(size)) for size in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, payload = b"", b""
    for size, data in zip(sizes, images):
        edge = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", edge, edge, 0, 0, 1, 32, len(data), offset + len(payload))
        payload += data
    path.write_bytes(header + entries + payload)


def draw_splash(width=560, height=320):
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

    background = QLinearGradient(0, 0, width, height)
    background.setColorAt(0, QColor("#16324a"))
    background.setColorAt(1, QColor("#08121a"))
    painter.fillRect(image.rect(), background)
    painter.setPen(QPen(QColor(77, 147, 135, 34), 1))          # 3D 화면과 같은 바닥 격자 느낌
    for x in range(0, width, 28):
        painter.drawLine(x, 0, x, height)
    for y in range(0, height, 28):
        painter.drawLine(0, y, width, y)
    glow = QRadialGradient(QPointF(140, 150), 190)
    glow.setColorAt(0, QColor(79, 184, 168, 60))
    glow.setColorAt(1, QColor(79, 184, 168, 0))
    painter.fillRect(image.rect(), QBrush(glow))

    painter.translate(46, 62)
    draw_icon(painter, 168)
    painter.resetTransform()

    painter.setPen(QColor("#f4f8fb"))
    painter.setFont(QFont("Segoe UI", 30, QFont.Weight.Bold))
    painter.drawText(QRectF(242, 92, 300, 50), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, APP_NAME)
    painter.setPen(QColor("#9ad3ce"))
    painter.setFont(QFont("Segoe UI", 12))
    painter.drawText(QRectF(244, 142, 300, 24), Qt.AlignmentFlag.AlignLeft, APP_DESCRIPTION)
    painter.setPen(QColor("#6f8a99"))
    painter.setFont(QFont("Segoe UI", 10))
    painter.drawText(QRectF(244, 170, 300, 20), Qt.AlignmentFlag.AlignLeft, f"Version {APP_VERSION}")

    accent = QLinearGradient(0, 0, width, 0)
    accent.setColorAt(0, TEAL)
    accent.setColorAt(0.7, TEAL_LIGHT)
    accent.setColorAt(1, GOLD)
    painter.fillRect(QRectF(0, height - 4, width, 4), accent)  # 아래쪽 강조선
    painter.setPen(QPen(QColor("#2f4656"), 1))
    painter.drawLine(24, height - 44, width - 24, height - 44)  # 진행 문구 구분선
    painter.setPen(QPen(QColor("#4d9387"), 2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(QRectF(1, 1, width - 2, height - 2))
    painter.end()
    return image


def main():
    QGuiApplication.instance() or QGuiApplication([])
    ASSETS.mkdir(exist_ok=True)
    icon_image(256).save(str(ASSETS / "app_icon.png"))
    write_ico(ASSETS / "app_icon.ico", ICON_SIZES)
    draw_splash().save(str(ASSETS / "splash.png"))
    for name in ("app_icon.png", "app_icon.ico", "splash.png"):
        print(f"{name}: {(ASSETS / name).stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
