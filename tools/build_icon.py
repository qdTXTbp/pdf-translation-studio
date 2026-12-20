"""Render the application's own vector mark into a multi-resolution Windows icon."""

import io
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

root = Path(__file__).resolve().parents[1] / "studio" / "assets"
source = QSvgRenderer(str(root / "book.svg"))
q = QImage(1024, 1024, QImage.Format.Format_ARGB32)
q.fill(Qt.GlobalColor.transparent)
p = QPainter(q)
p.setRenderHint(QPainter.RenderHint.Antialiasing)
source.render(p)
p.end()
b = QBuffer()
b.open(QIODevice.OpenModeFlag.WriteOnly)
q.save(b, "PNG")
img = Image.open(io.BytesIO(b.data().data()))
img.save(root / "book.ico", format="ICO", sizes=[(i, i) for i in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)])
