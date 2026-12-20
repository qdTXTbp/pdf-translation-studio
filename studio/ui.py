"""Shared native widgets and standard dialog flows."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QLineEdit,
    QListView,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .tasks import Process


def box(parent=None, axis="v", pad=0, gap=10):
    c = QVBoxLayout if axis == "v" else QHBoxLayout
    layout = c(parent) if parent else c()
    layout.setContentsMargins(*((pad,) * 4 if isinstance(pad, int) else pad))
    layout.setSpacing(gap)
    return layout


def row(*widgets, gap=10):
    layout = box(axis="h", gap=gap)
    for item in widgets:
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, tuple) and isinstance(item[0], QLayout):
            layout.addLayout(*item)
        elif isinstance(item, tuple):
            layout.addWidget(*item)
        elif isinstance(item, QLayout):
            layout.addLayout(item)
        else:
            layout.addWidget(item)
    return layout


def frame(role="panel", pad=18, gap=10, axis="v"):
    widget = QFrame()
    widget.setProperty("role", role)
    return widget, box(widget, axis, pad, gap)


def line():
    rule = QFrame()
    rule.setProperty("role", "line")
    rule.setFixedHeight(1)
    return rule


def role(w, t):
    w.setProperty("role", t)
    theme.polish(w)


def label(s="", tone="", wrap=False):
    w = QLabel()
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setText(s)
    if tone:
        w.setProperty("role", tone)
    if wrap:
        w.setWordWrap(True)
        w.setMinimumWidth(1)
        w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return w


class Elided(QLabel):
    def __init__(self, text="", tone=""):
        super().__init__()
        self._full = text
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setProperty("role", tone)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(25)
        self.setText(text)

    def setText(self, s):
        self._full = s
        self.setToolTip(s)
        self.setAccessibleName(s)
        self.cut()

    def cut(self):
        super().setText(
            self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideMiddle, max(10, self.width() - 3))
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.cut()


def art(name, size):
    w = label()
    p = QIcon(str(theme.ASSETS / (name + ".svg"))).pixmap(QSize(size, size), 3.0)
    p.setDevicePixelRatio(3)
    w.setPixmap(p)
    w.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return w


def button(text, func=None, tone="", symbol="", hint=""):
    b = QPushButton(("  " if symbol and text else "") + text)
    b.setAutoDefault(False)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setProperty("tone", tone)
    b.setProperty("symbol", symbol)
    if hint:
        b.setToolTip(hint)
    b.setAccessibleName(hint or text)
    if tone == "icon":
        b.setFixedSize(44, 44)
    if symbol:
        theme.style_icon(b)
    if func:
        b.clicked.connect(lambda checked=False: func())
    return b


def ib(symbol, title, func=None):
    return button("", func, "icon", symbol, title)


class Combo(QComboBox):
    def __init__(self, values, selected=None, name=""):
        super().__init__()
        self.setAccessibleName(name)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(84)
        self.setMaxVisibleItems(12)
        self.setView(QListView(self))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.fill(values, selected)
        self.currentTextChanged.connect(self.setToolTip)

    def minimumSizeHint(self):
        return QSize(80, max(44, super().minimumSizeHint().height()))

    def sizeHint(self):
        return QSize(128, max(44, super().sizeHint().height()))

    def fill(self, values, selected=None):
        old = self.blockSignals(True)
        self.clear()
        for v in values:
            self.addItem(values[v] if isinstance(values, dict) else str(v), v)
        if selected is not None:
            self.choose(selected)
        self.setToolTip(self.currentText())
        self.blockSignals(old)

    def wheelEvent(self, event):
        if not self.view().isVisible():
            event.ignore()
        else:
            super().wheelEvent(event)

    def choose(self, key):
        i = self.findData(key)
        if i >= 0:
            self.setCurrentIndex(i)

    def value(self):
        return self.currentData()

    def showPopup(self):
        w = max(
            (self.fontMetrics().horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0
        )
        self.view().setMinimumWidth(min(620, max(self.width(), w + 48)))
        super().showPopup()


def entry(placeholder="", value="", secret=False):
    w = QLineEdit()
    w.setClearButtonEnabled(True)
    w.setPlaceholderText(placeholder)
    w.setAccessibleName(placeholder)
    w.setText(value)
    if secret:
        w.setEchoMode(QLineEdit.EchoMode.Password)
    return w


def field(title, control):
    layout = box(gap=5)
    cap = label(title, "smalltitle")
    cap.setBuddy(control)
    control.setAccessibleName(title)
    layout.addWidget(cap)
    layout.addWidget(control)
    return layout


def scroll(contents):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(contents)
    return area


def table(titles):
    w = QTableWidget(0, len(titles))
    w.setHorizontalHeaderLabels(titles)
    w.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    w.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    w.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    w.setShowGrid(False)
    w.setAlternatingRowColors(True)
    w.setWordWrap(False)
    w.verticalHeader().hide()
    w.verticalHeader().setDefaultSectionSize(50)
    w.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    w.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return w


def cells(view, idx, values):
    for col, v in enumerate(values):
        cell = QTableWidgetItem(str(v))
        cell.setToolTip(str(v))
        view.setItem(idx, col, cell)


def short(parent, key, func):
    s = QShortcut(QKeySequence(key), parent)
    s.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    s.activated.connect(func)
    return s


def ask(parent, title, body, action="确认", cancel="取消"):
    box = QMessageBox(parent)
    box.setWindowTitle("PDF 翻译工作台")
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(title)
    box.setInformativeText(body)
    yes = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    no = box.addButton(cancel, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(no)
    box.setEscapeButton(no)
    box.exec()
    return box.clickedButton() == yes


def warn(parent, body, title="暂时无法完成"):
    box = QMessageBox(parent)
    box.setWindowTitle("PDF 翻译工作台")
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(title)
    box.setInformativeText(str(body)[:800])
    box.addButton("知道了", QMessageBox.ButtonRole.AcceptRole)
    box.exec()


def menu(parent, actions, position=None):
    m = QMenu(parent)
    for item in actions:
        if item is None:
            m.addSeparator()
        else:
            action = m.addAction(item[0])
            if len(item) > 2:
                action.setEnabled(item[2])
            action.triggered.connect(lambda checked=False, f=item[1]: f())
    m.exec(position if position is not None else parent.mapToGlobal(parent.rect().bottomLeft()))
    m.deleteLater()


def auxiliary(parent, data, callback, progress=None):
    """Read-only processes outlive their pages; Qt disconnects a deleted receiver."""
    app = QApplication.instance()
    proc = Process(data, app)

    def finish(reply):
        import shiboken6

        if shiboken6.isValid(parent):
            callback(reply)

    proc.done.connect(finish)
    if progress:
        proc.progress.connect(progress)
    proc.launch()
    return proc


class Dialog(QDialog):
    def __init__(self, parent, title, width=590, height=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(QIcon(str(theme.ASSETS / "book.ico")))
        self.outer = box(self, pad=20, gap=14)
        self.outer.addWidget(label(title, "h2"))
        self.body = QWidget()
        self.layout_box = box(self.body, gap=12)
        self.scroller = scroll(self.body)
        self.outer.addWidget(self.scroller, 1)
        avail = parent.screen().availableGeometry()
        self.resize(min(width, avail.width() - 40), min(height or 480, avail.height() - 80))
        self.setMinimumSize(min(380, avail.width() - 40), min(280, avail.height() - 80))

    def actions(self, main="保存", callback=None, extra=None, cancel="取消"):
        self.ok = button(main, callback or self.accept, "primary")
        self.back = button(cancel, self.reject, "flat")
        self.bottom = row(*([extra] if extra else []), None, self.back, self.ok)
        self.outer.addLayout(self.bottom)
