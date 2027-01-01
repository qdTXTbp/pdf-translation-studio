"""A Qt Widgets desktop shell. No HTTP interface, browser or embedded web view."""

from __future__ import annotations

import ctypes
import json
import os
import sys
import time
import traceback
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QLockFile,
    QPropertyAnimation,
    Qt,
    QTimer,
)
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsOpacityEffect,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QStackedWidget,
    QWidget,
)

from . import VERSION, settings, store, theme
from .engine_page import EnginePage
from .history_page import History
from .new_job import Home
from .paths import HOME, PRIVATE, fingerprint, init_dirs, save
from .preferences_page import Preferences
from .review import Review
from .tasks import Process, Queue
from .term_page import TermsPage
from .ui import (
    Dialog,
    Elided,
    art,
    ask,
    box,
    button,
    entry,
    frame,
    ib,
    label,
    line,
    menu,
    role,
    row,
    short,
    warn,
)

NAV = {
    "home": ("文献与新建", "new"),
    "history": ("任务队列", "jobs"),
    "review": ("阅读与校对", "review"),
    "terms": ("术语与记忆", "terms"),
    "engines": ("引擎与资源", "engine"),
    "settings": ("设置", "settings"),
}


def motion_permitted():
    if os.name != "nt":
        return True
    v = ctypes.c_int(0)
    return bool(ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(v), 0) and v.value)


class Palette(Dialog):
    def __init__(self, parent):
        super().__init__(parent, "快速操作", 545, 515)
        self.query = entry("搜索页面或操作")
        self.layout_box.addWidget(self.query)
        self.items = QListWidget()
        self.items.setAccessibleName("匹配的命令")
        self.layout_box.addWidget(self.items, 1)
        self.keys = [(name, lambda k=k: parent.go(k)) for k, (name, icon) in NAV.items()]
        self.keys.extend(
            [
                ("导入 PDF    Ctrl+O", parent.open_files),
                ("切换明暗主题", parent.toggle_theme),
                ("打开数据目录", lambda: parent.open_dir(HOME)),
            ]
        )
        self.action = None
        self.query.textChanged.connect(self.update_entries)
        self.query.returnPressed.connect(self.run_action)
        self.items.itemActivated.connect(self.run_action)
        short(
            self,
            "Down",
            lambda: self.items.setCurrentRow(min(self.items.count() - 1, self.items.currentRow() + 1)),
        )
        short(self, "Up", lambda: self.items.setCurrentRow(max(0, self.items.currentRow() - 1)))
        self.update_entries()
        self.query.setFocus()

    def update_entries(self, *_):
        self.items.clear()
        for i, (name, func) in enumerate(self.keys):
            if self.query.text().strip().casefold() not in name.casefold():
                continue
            w = QListWidgetItem(name)
            w.setData(Qt.ItemDataRole.UserRole, i)
            self.items.addItem(w)
        if self.items.count():
            self.items.setCurrentRow(0)

    def run_action(self, *_):
        if w := self.items.currentItem():
            self.action = self.keys[w.data(Qt.ItemDataRole.UserRole)][1]
            self.accept()


class Window(QMainWindow):
    def __init__(self, prefs):
        super().__init__()
        preview = os.environ.get("PTS_QUALITY_PREVIEW") == "1"
        self.setWindowTitle("PDF 翻译工作台  ·  " + ("翻译质量预览" if preview else "PDF Translation Studio"))
        self.setWindowIcon(QApplication.windowIcon())
        self.setAcceptDrops(True)
        self.prefs = prefs
        self.queue = Queue(self)
        self.current = ""
        self.pages = {}
        self.nav = {}
        self.shutting = False
        self.anim = None
        self.first_open = not settings.FILE.exists()
        self.side_folded = False
        self._build()
        self.queue_status()
        self.home = Home(self)
        self.pages["home"] = self.home
        self.stack.addWidget(self.home)
        self.queue.completed.connect(self.finish)
        self.queue.changed.connect(self.queue_status)
        self.queue.idle.connect(self.quit_when_ready)
        self.queue.progress.connect(self.event_progress)
        self.toast_timer = QTimer(self)
        self.toast_timer.setSingleShot(True)
        self.toast_timer.timeout.connect(self.notice.hide)
        self.setMinimumSize(500, 480)
        area = self.screen().availableGeometry()
        self.resize(min(1370, max(500, area.width() - 96)), min(855, max(480, area.height() - 80)))
        self.go("home")
        self._shortcuts()
        if self.first_open and not PRIVATE:
            from .migration import suggest

            if suggest():
                self.toast("检测到旧版目录。可在偏好设置中预览并选择迁移内容，旧文件会保留。")

    def _build(self):
        root = QWidget()
        root.setObjectName("workspace")
        main = box(root, "h", gap=0)
        self.setCentralWidget(root)
        self.sidebar, nav = frame("sidebar", pad=(14, 24, 14, 15), gap=6)
        self.sidebar.setFixedWidth(213)
        intro = box(gap=1)
        intro.addWidget(label("PDF 翻译工作台", "title"))
        intro.addWidget(
            label(
                "翻译质量预览" if os.environ.get("PTS_QUALITY_PREVIEW") == "1" else "Translation Studio",
                "micro",
            )
        )
        nav.addLayout(row(art("book", 40), intro, gap=9))
        nav.addSpacing(18)
        self.quick = button("快速操作   Ctrl K", self.command, "flat", "search")
        nav.addWidget(self.quick)
        nav.addSpacing(11)
        for key, (name, symbol) in NAV.items():
            if key == "home":
                nav.addWidget(label("   工作区", "kicker"))
            if key == "terms":
                nav.addSpacing(14)
                nav.addWidget(label("   资源", "kicker"))
            if key == "settings":
                nav.addStretch()
                self.live = Elided("", "sub")
                nav.addWidget(self.live)
                nav.addWidget(line())
            self.nav[key] = button(name, lambda k=key: self.go(k), "nav", symbol)
            self.nav[key].setCheckable(True)
            nav.addWidget(self.nav[key])
        self.theme_btn = ib("moon", "切换明暗主题", self.toggle_theme)
        self.version = label(
            ("  预览 · 基于 v" if os.environ.get("PTS_QUALITY_PREVIEW") == "1" else "  v") + VERSION, "micro"
        )
        nav.addLayout(row(self.version, None, self.theme_btn))
        main.addWidget(self.sidebar)
        surface = QWidget()
        content = box(surface, gap=0)
        self.mini, mini = frame("bar", pad=(11, 4, 11, 4), gap=7, axis="h")
        self.nav_menu = ib("menu", "打开导航", self.pop_nav)
        mini.addWidget(self.nav_menu)
        mini.addWidget(art("book", 31))
        mini.addWidget(Elided("PDF 翻译工作台", "lead"), 1)
        mini.addWidget(ib("search", "快速操作  Ctrl+K", self.command))
        mini.addWidget(ib("sun", "切换明暗主题", self.toggle_theme))
        content.addWidget(self.mini)
        if PRIVATE:
            self.setWindowTitle("PDF 翻译工作台  ·  临时离线窗口")
            content.addWidget(
                label(
                    "  临时工作区   ·   严格离线   ·   关闭后清除窗口内资料，请先导出需要的内容。",
                    "warning",
                    True,
                )
            )
        self.compute_bar, actions = frame("bar", pad=(12, 3, 12, 3), gap=8, axis="h")
        self.compute_label = Elided("", "sub")
        actions.addWidget(self.compute_label, 1)
        self.pause_compute = button("暂停全部翻译", self.queue.pause_compute, "flat", "pause")
        self.pause_compute.setToolTip("暂停当前和排队中的文档任务、试译与测速，保留进度。Ctrl+Shift+P")
        actions.addWidget(self.pause_compute)
        self.compute_bar.hide()
        content.addWidget(self.compute_bar)
        self.notice, nb = frame("bar", pad=(12, 5, 12, 5), gap=8, axis="h")
        self.notice_text = label("", "sub", True)
        nb.addWidget(self.notice_text, 1)
        nb.addWidget(ib("close", "关闭提示", self.notice.hide))
        self.notice.hide()
        content.addWidget(self.notice)
        self.stack = QStackedWidget()
        self.stack.setMinimumSize(1, 1)
        content.addWidget(self.stack, 1)
        main.addWidget(surface, 1)

    def _shortcuts(self):
        short(self, "Ctrl+O", self.open_files)
        short(self, "Ctrl+K", self.command)
        short(self, "Ctrl+Shift+P", self.queue.pause_compute)
        short(self, "Ctrl+,", lambda: self.go("settings"))
        short(self.home, "Ctrl+Return", self.home.start)
        for i, k in enumerate(NAV):
            short(self, f"Ctrl+{i + 1}", lambda k=k: self.go(k))

    def persist(self):
        settings.remember(self.prefs)

    def style_nav(self):
        if not hasattr(self, "mini"):
            return
        compact = self.width() < 1040
        wide_review = self.current == "review" and getattr(self.pages.get("review"), "uid", None)
        self.sidebar.setVisible(not compact and not wide_review)
        self.mini.setVisible(bool(compact and not wide_review))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.style_nav()

    def apply_theme(self):
        theme.apply(self.prefs["theme"], self.prefs["scale"])
        self.sidebar.setFixedWidth(round(213 * max(1, self.prefs["scale"] / 100)))
        self.theme_btn.setProperty("symbol", "sun" if theme.is_dark(self.prefs["theme"]) else "moon")
        theme.style_icon(self.theme_btn)
        if page := self.pages.get("review"):
            for h in page.highlights:
                h.rehighlight()

    def toggle_theme(self):
        self.prefs["theme"] = "light" if theme.is_dark(self.prefs["theme"]) else "dark"
        self.apply_theme()
        self.persist()
        if "settings" in self.pages:
            self.pages["settings"].refresh()

    def get_page(self, k):
        if k not in self.pages:
            cls = {
                "history": History,
                "review": Review,
                "engines": EnginePage,
                "terms": TermsPage,
                "settings": Preferences,
            }[k]
            self.pages[k] = cls(self)
            self.stack.addWidget(self.pages[k])
        return self.pages[k]

    def go(self, k):
        if self.current == "review" and k != "review" and self.pages["review"].dirty:
            if not self.pages["review"].can_leave():
                k = "review"
            else:
                self.pages["review"].update_editor()
        page = self.get_page(k)
        animate = bool(
            self.current
            and k != self.current
            and self.prefs["motion"]
            and motion_permitted()
            and not theme.contrast()
        )
        self.current = k
        for name, b in self.nav.items():
            b.setChecked(name == k)
            theme.style_icon(b)
        self.stack.setCurrentWidget(page)
        self.style_nav()
        if hasattr(page, "refresh"):
            page.refresh()
        if animate:
            if self.anim:
                self.anim.stop()
                self.anim.deleteLater()
            effect = QGraphicsOpacityEffect(self.stack)
            effect.setOpacity(0.88)
            self.stack.setGraphicsEffect(effect)
            self.anim = QPropertyAnimation(effect, b"opacity", self)
            self.anim.setDuration(145)
            self.anim.setStartValue(0.88)
            self.anim.setEndValue(1.0)
            self.anim.setEasingCurve(QEasingCurve.Type.OutQuad)
            self.anim.finished.connect(lambda: self.stack.setGraphicsEffect(None))
            self.anim.start()
        return self.current == k

    def review_job(self, uid):
        page = self.get_page("review")
        if self.current == "review" and not page.can_leave():
            return
        try:
            page.load(uid)
            self.go("review")
        except (ValueError, OSError) as exc:
            self.toast(str(exc), True)

    def show_task(self, uid):
        if self.go("history"):
            self.pages["history"].select_job(uid)

    def toast(self, text, problem=False):
        self.notice_text.setText(text)
        role(self.notice_text, "warning" if problem else "sub")
        self.notice.show()
        self.toast_timer.stop()
        if not problem:
            self.toast_timer.start(8500)

    def event_progress(self, data, evt):
        self.live.setText(evt["label"])
        self.compute_label.setText(self.compute_mode + " · " + evt["label"])

    def queue_status(self):
        from .performance import MODES, current

        active = self.queue.active
        if active is not getattr(self, "_shown_process", None) or not hasattr(self, "compute_mode"):
            self._shown_process = active
            self.compute_mode = MODES[current(self.prefs).name]
            self.compute_label.setText(self.compute_mode + " · 正在准备")
        self.compute_bar.setVisible(self.queue.computing())
        self.live.setText("后台运行中" if self.queue.active else "")
        self.live.setVisible(bool(self.queue.active))

    def finish(self, data, reply):
        if self.shutting:
            return
        if data.get("op") == "software":
            info = reply.get("data") or {}
            if reply["ok"] and info.get("version"):
                self.toast(info["status"] + "  前往设置 → 关于与更新")
            elif not data.get("automatic"):
                self.toast(info.get("status") or reply.get("message", "检查结束"), not reply["ok"])
            return
        if not reply["ok"]:
            self.toast(reply.get("message", "当前操作未完成。"), not reply.get("canceled"))
        elif data["op"] == "docx":
            self.toast("已保存双语阅读版至 " + reply["data"]["saved_docx"])
        elif data["op"] in ("export", "snapshot", "translate", "copy_saved") and reply.get("data", {}).get(
            "saved_to"
        ):
            path = Path(reply["data"]["saved_to"])
            self.prefs["output"] = str(path.parent)
            self.persist()
            warning = reply["data"].get("coverage_warning", "")
            status = reply["data"].get("status") or "未校对"
            count = reply["data"].get("missing_count", 0)
            detail = f"，{count} 段未译" if count else ""
            self.toast(f"已保存（{status}{detail}） {path}  {warning}", bool(warning or count))
        elif data["op"] in ("translate", "export") and reply.get("data", {}).get("save_error"):
            from PySide6.QtWidgets import QFileDialog

            self.toast(reply["data"]["save_error"], True)
            if edition := reply["data"].get("edition"):
                folder = QFileDialog.getExistingDirectory(
                    self, "另存位置不可写，选择新目录保存原试排版本", str(Path.home() / "Documents")
                )
                if folder:
                    try:
                        self.queue.append(
                            dict(op="copy_saved", source_job=data["job"], edition=edition, save_to=folder)
                        )
                    except ValueError as exc:
                        self.toast(str(exc), True)
        elif (
            data["op"] == "read"
            and self.current == "history"
            and self.pages["history"].current()
            and self.pages["history"].current()["id"] == data["job"]
        ):
            self.review_job(data["job"])
        elif data.get("job"):
            value = store.job(data["job"])
            self.toast(value["name"] + "  ·  " + value["message"])
        elif data["op"] in ("download", "install", "register"):
            self.toast("资源准备完成，可在引擎中心选择用于翻译。")
            if self.current == "home":
                self.home.refresh()

    def command(self):
        dialog = Palette(self)
        if dialog.exec() and dialog.action:
            dialog.action()

    def pop_nav(self):
        menu(self.nav_menu, [(v[0], lambda k=k: self.go(k)) for k, v in NAV.items()])

    def open_files(self):
        if self.go("home"):
            self.home.browse()

    def open_dir(self, path):
        if Path(path).is_dir():
            os.startfile(str(Path(path).resolve()))

    def copy_text(self, text):
        QApplication.clipboard().setText(text)
        self.toast("已复制任务编号。")

    def activate(self, files=()):
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        if files and self.go("home"):
            self.home.add(files)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.activate([v.toLocalFile() for v in event.mimeData().urls() if v.isLocalFile()])
        event.acceptProposedAction()

    def closeEvent(self, event):
        if not self.shutting and self.current == "review" and not self.pages["review"].can_leave():
            event.ignore()
            return
        if self.queue.active or self.queue.snapshot_run:
            event.ignore()
            if not self.shutting and ask(
                self,
                "仍有后台任务",
                "保存进度并停止后，未完成的文档可从历史中继续。",
                "保存进度并退出",
                "继续运行",
            ):
                self.shutting = True
                self.queue.stop_all()
            return
        self.persist()
        for run in QApplication.instance().findChildren(Process):
            if not run.ended:
                run.kill()
                run.proc.waitForFinished(2500)
        event.accept()

    def quit_when_ready(self):
        if self.shutting:
            self.close()


class Instance:
    def __init__(self):
        self.name = "PDFTranslationStudio-v2-" + fingerprint(str(HOME).casefold())[:18]
        self.lock = QLockFile(str(HOME / "studio.lock"))
        self.lock.setStaleLockTime(0)
        self.server = QLocalServer()
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.queue = []
        self.sockets = []
        self.window = None

    def start(self, files):
        if self.lock.tryLock(0):
            if not self.server.listen(self.name):
                self.lock.unlock()
                raise OSError("无法建立桌面实例通道。")
            self.server.newConnection.connect(self.consume)
            return True
        for _ in range(35):
            channel = QLocalSocket()
            channel.connectToServer(self.name)
            if channel.waitForConnected(160):
                channel.write(json.dumps(files).encode("utf8") + b"\n")
                channel.flush()
                if channel.bytesToWrite():
                    channel.waitForBytesWritten(1700)
                channel.disconnectFromServer()
                return False
            time.sleep(0.08)
        raise OSError("工作台可能仍在退出。请稍候重试。")

    def consume(self):
        while self.server.hasPendingConnections():
            ch = self.server.nextPendingConnection()
            self.sockets.append(ch)
            ch.readyRead.connect(lambda c=ch: self.receive(c))
            ch.disconnected.connect(lambda c=ch: self.release(c))
            self.receive(ch)

    def release(self, ch):
        if ch in self.sockets:
            self.sockets.remove(ch)
        ch.deleteLater()

    def receive(self, ch):
        if ch.bytesAvailable() > 1024 * 1024:
            ch.abort()
            return
        if ch.canReadLine():
            try:
                data = json.loads(bytes(ch.readLine()))
                files = [s for s in data if isinstance(s, str) and s.lower().endswith(".pdf")]
            except (ValueError, TypeError):
                return
            if self.window:
                self.window.activate(files)
            else:
                self.queue.extend(files)

    def close(self):
        self.server.close()
        self.lock.unlock()


def _handle_crash(kind, exc, tb):
    stack = [f"{Path(t.filename).name}:{t.lineno} {t.name}" for t in traceback.extract_tb(tb)]
    try:
        save(HOME / "logs" / "desktop.json", dict(error=kind.__name__, stack=stack))
    except OSError:
        pass
    if QApplication.instance():
        warn(
            QApplication.activeWindow(),
            f"操作未完成（{kind.__name__}）。重启后可从历史继续。诊断记录在工作目录的 logs 文件夹。",
        )


def run(args):
    init_dirs()
    app = QApplication(args)
    app.setStyle("Fusion")
    app.setApplicationName("PDF Translation Studio")
    app.setApplicationVersion(VERSION)
    app.setOrganizationName("PDF Translation Studio")
    app.setWindowIcon(QIcon(str(theme.ASSETS / "book.ico")))
    files = [
        str(Path(path).resolve())
        for path in args[1:]
        if path.lower().endswith(".pdf") and Path(path).is_file()
    ]
    primary = Instance()
    try:
        if not primary.start(files):
            return 0
    except OSError as e:
        warn(None, e)
        return 1
    try:
        sys.excepthook = _handle_crash
        try:
            interrupted = store.initialize(recover=True)
        except ValueError as exc:
            warn(None, exc, "未打开工作库")
            return 1
        prefs = settings.preferences()
        theme.apply(prefs["theme"], prefs["scale"])
        window = Window(prefs)
        primary.window = window
        window.apply_theme()
        app.styleHints().colorSchemeChanged.connect(
            lambda *_: window.apply_theme() if prefs["theme"] == "system" else None
        )
        window.show()
        from .update_page import scheduled

        QTimer.singleShot(7500, window, lambda: scheduled(window))
        if files or primary.queue:
            window.activate(files + primary.queue)
        elif interrupted:
            window.show_task(interrupted)
        elif "--history" in args:
            window.go("history")
        return app.exec()
    finally:
        primary.close()
