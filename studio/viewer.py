"""Independent PDF page canvases with bidirectional source location links."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (
    QDialog,
    QGraphicsScene,
    QGraphicsView,
    QSpinBox,
)

from . import theme
from .ui import Elided, auxiliary, box, ib, label, row, short


class Canvas(QGraphicsView):
    picked = Signal(str)
    region = Signal(list)
    scrolled = Signal(str, float)
    pageInfo = Signal(int, int)
    magnified = Signal(float)

    def __init__(self, name):
        super().__init__()
        self.setAccessibleName(name)
        self.setScene(QGraphicsScene(self))
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setMinimumSize(120, 120)
        self.path = None
        self.boxes = {}
        self.selection = None
        self.scale_factor = 1.0
        self.page_no = 0
        self.loaded = None
        self.token = 0
        self.proc = None
        self.highlight = None
        self.press_pos = None
        self.later = QTimer(self)
        self.later.setSingleShot(True)
        self.later.timeout.connect(self.request)
        self.verticalScrollBar().sliderMoved.connect(lambda *_: self.map_scroll())

    def message(self, text):
        self.highlight = None
        self.scene().clear()
        self.resetTransform()
        self.loaded = None
        item = self.scene().addText(text)
        item.setDefaultTextColor(QColor(theme.CURRENT["sub"]))
        item.setTextWidth(max(115, min(280, self.viewport().width() - 24)))
        self.setSceneRect(self.scene().itemsBoundingRect())

    def display(self, file, index, boxes=None, selected=None):
        path = str(file) if file else ""
        same = path == self.path and index == self.page_no
        self.boxes = boxes or {}
        self.selection = selected
        if same and self.loaded:
            self.mark()
            return
        self.token += 1
        self.path = path
        self.page_no = index
        if self.proc and not self.proc.ended:
            self.proc.cancel(100)
        self.message("正在渲染…" if path else "试排完成后在这里预览译文")
        self.later.stop()
        if path:
            self.later.start(55)

    def request(self):
        current = self.token
        request = dict(
            op="preview",
            file=self.path,
            page=self.page_no,
            width=1700 if self.viewport().width() < 900 else 2300,
        )

        def finish(response):
            if current != self.token:
                return
            if not response["ok"]:
                self.message(response.get("message", "页面预览失败。"))
                return
            result = response["data"]
            pix = QPixmap(result["path"])
            if pix.isNull():
                self.message("未能读取预览，请重试。")
                return
            self.loaded = result
            self.scene().clear()
            r = QRectF(*result["rect"])
            self.setSceneRect(0, 0, r.width(), r.height())
            item = self.scene().addPixmap(pix)
            item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
            item.setTransform(QTransform.fromScale(r.width() / pix.width(), r.height() / pix.height()))
            self.fit()
            self.mark()
            self.pageInfo.emit(self.page_no, result["pages"])

        self.proc = auxiliary(self, request, finish)

    def transformed(self, rect):
        a, b, c, d = rect
        return QTransform(*self.loaded["matrix"]).mapRect(QRectF(a, b, c - a, d - b))

    def mark(self):
        if not self.loaded:
            return
        if self.highlight:
            self.scene().removeItem(self.highlight)
            self.highlight = None
        if self.selection in self.boxes:
            r = self.transformed(self.boxes[self.selection]).adjusted(-1.5, -1.5, 1.5, 1.5)
            stroke = QPen(QColor("#B45028"), 2)
            stroke.setCosmetic(True)
            self.highlight = self.scene().addRect(r, stroke, QBrush(QColor(239, 176, 71, 48)))
            self.highlight.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self.ensureVisible(r, 20, 34)

    def fit(self):
        if not self.loaded:
            return
        width = max(1, self.viewport().width() - 5)
        sc = width / max(1, self.sceneRect().width()) * self.scale_factor
        self.setTransform(QTransform.fromScale(sc, sc))
        if self.highlight:
            self.ensureVisible(self.highlight.sceneBoundingRect(), 15, 24)

    def zoom(self, amount):
        self.scale_factor = 1.0 if amount == 0 else min(6, max(0.5, self.scale_factor * amount))
        self.fit()
        self.magnified.emit(self.scale_factor)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "loaded"):
            self.fit()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.2 if event.angleDelta().y() > 0 else 1 / 1.2)
            event.accept()
        else:
            super().wheelEvent(event)
            self.map_scroll()

    def map_scroll(self):
        if (
            not self.loaded
            or not self.boxes
            or not self.isVisible()
            or self.receivers("2scrolled(QString,double)") == 0
        ):
            return
        center = self.mapToScene(self.viewport().rect().center())
        bounds = {k: self.transformed(r) for k, r in self.boxes.items()}
        key = min(
            bounds,
            key=lambda k: (
                abs(bounds[k].center().y() - center.y()),
                abs(bounds[k].center().x() - center.x()),
            ),
        )
        hit = bounds[key]
        self.scrolled.emit(key, max(0, min(1, (center.y() - hit.top()) / max(1, hit.height()))))

    def align_block(self, key, ratio):
        if self.loaded and self.isVisible() and key in self.boxes:
            box = self.transformed(self.boxes[key])
            self.centerOn(box.center().x(), box.top() + box.height() * ratio)

    def mousePressEvent(self, event):
        self.press_pos = event.position()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self.press_pos and (event.position() - self.press_pos).manhattanLength() > 6:
            self.map_scroll()
        if not self.press_pos or not self.loaded:
            return
        if self.dragMode() == QGraphicsView.DragMode.RubberBandDrag:
            a = self.mapToScene(self.press_pos.toPoint())
            b = self.mapToScene(event.position().toPoint())
            rect = QRectF(a, b).normalized().intersected(self.sceneRect())
            inv, valid = QTransform(*self.loaded["matrix"]).inverted()
            if valid and rect.width() > 4 and rect.height() > 4:
                self.region.emit(list(inv.mapRect(rect).getCoords()))
            return
        if (self.press_pos - event.position()).manhattanLength() > 5:
            return
        p = self.mapToScene(event.position().toPoint())
        matches = [
            (self.transformed(rect), k)
            for k, rect in self.boxes.items()
            if self.transformed(rect).adjusted(-2, -2, 2, 2).contains(p)
        ]
        if matches:
            self.picked.emit(min(matches, key=lambda pair: pair[0].width() * pair[0].height())[1])


class Reader(QDialog):
    def __init__(self, parent, file, title, page=0, count=1):
        super().__init__(parent)
        self.setWindowTitle(title + "  ·  PDF 翻译工作台")
        self.file = file
        layout = box(self, pad=14, gap=10)
        self.canvas = Canvas("PDF 阅读区")
        self.page = QSpinBox()
        self.page.setAccessibleName("当前页码")
        self.page.setRange(1, max(page + 1, count))
        self.page.setValue(page + 1)
        self.page.setKeyboardTracking(False)
        self.page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page.setMinimumWidth(62)
        self.total = label(" / " + str(count), "sub")
        self.prev = ib("left", "上一页", lambda: self.page.stepDown())
        self.next = ib("right", "下一页", lambda: self.page.stepUp())
        self.page.valueChanged.connect(self.show_page)
        self.canvas.pageInfo.connect(self.info)
        layout.addLayout(
            row(
                (Elided(title, "title"), 1),
                self.prev,
                self.page,
                self.total,
                self.next,
                ib("minus", "缩小", lambda: self.canvas.zoom(0.8)),
                ib("fit", "适合页宽", lambda: self.canvas.zoom(0)),
                ib("add", "放大", lambda: self.canvas.zoom(1.25)),
                ib("close", "退出预览", self.reject),
                gap=5,
            )
        )
        layout.addWidget(self.canvas, 1)
        short(self, "PgDown", self.page.stepUp)
        short(self, "PgUp", self.page.stepDown)
        avail = parent.screen().availableGeometry()
        self.resize(min(1250, avail.width() - 60), min(850, avail.height() - 80))
        self.show_page()

    def show_page(self):
        self.canvas.display(self.file, self.page.value() - 1)

    def info(self, index, total):
        self.page.setMaximum(total)
        self.total.setText(" / " + str(total))
        self.prev.setEnabled(index > 0)
        self.next.setEnabled(index + 1 < total)
