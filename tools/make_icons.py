#!/usr/bin/env python3
"""Make the Windows .ico, macOS .icns and a large PNG from pymedia/static/icon.svg.
Run from the project root:  python tools/make_icons.py   (needs PySide6 and Pillow)"""
import io
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image  # noqa: E402
from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "packaging", "icons")


def render(size: int) -> Image.Image:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 0))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(os.path.join(ROOT, "pymedia", "static", "icon.svg")).render(p)
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA")


def main() -> None:
    globals()["_qt_app"] = QGuiApplication(sys.argv)  # Qt needs an application object
    os.makedirs(OUT, exist_ok=True)
    big = render(1024)
    big.save(os.path.join(OUT, "pymedia.png"))
    big.save(os.path.join(OUT, "pymedia.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    big.save(os.path.join(OUT, "pymedia.icns"))
    print("icons written to", OUT)


if __name__ == "__main__":
    main()
