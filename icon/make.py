"""Draws edit-pdf.png and, on a Mac, edit-pdf.icns from edit-pdf.svg: python icon/make.py"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

here = Path(__file__).parent
app = QGuiApplication([])
drawing = QSvgRenderer(str(here / "edit-pdf.svg"))


def draw(path, size, edge=0.0):
    """`edge` is how much of the empty border to cut off, as a part of the whole width."""
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    whole = size / (1 - 2 * edge)
    drawing.render(painter, QRectF(-whole * edge, -whole * edge, whole, whole))
    painter.end()
    image.save(str(path))


draw(here / "edit-pdf.png", 512, 0.07)   # Linux icons fill their square
if sys.platform == "darwin":
    with tempfile.TemporaryDirectory(suffix=".iconset") as folder:
        for size in (16, 32, 128, 256, 512):
            draw(f"{folder}/icon_{size}x{size}.png", size)
            draw(f"{folder}/icon_{size}x{size}@2x.png", size * 2)
        subprocess.run(["iconutil", "-c", "icns", "-o", str(here / "edit-pdf.icns"), folder], check=True)
