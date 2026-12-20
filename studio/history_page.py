"""Persistent job library and queue controls."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHeaderView, QProgressBar, QStackedWidget, QWidget

from . import store
from .engines import options, remote
from .outputs import Editions
from .paths import taskdir
from .ui import (
    Combo,
    Elided,
    art,
    ask,
    box,
    button,
    cells,
    entry,
    frame,
    ib,
    label,
    menu,
    row,
    table,
)
from .viewer import Reader


class History(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.jobs = []
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.setInterval(1200)
        layout = box(self, pad=(26, 24, 26, 19), gap=15)
        title = box(gap=4)
        title.addWidget(label("任务与历史", "h1"))
        self.summary = label("", "sub", True)
        title.addWidget(self.summary)
        layout.addLayout(row((title, 1), button("新建翻译", lambda: host.go("home"), "", "add")))
        self.active, t = frame("panel", pad=(18, 12, 18, 17), gap=8)
        self.running = Elided("", "title")
        self.stage = Elided("", "sub")
        self.cancel = button("暂停当前任务", lambda: self.host.queue.cancel(), "flat", "pause")
        t.addLayout(row((self.running, 1), self.cancel))
        t.addWidget(self.stage)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        t.addWidget(self.bar)
        layout.addWidget(self.active)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.empty, self.no = frame("panel", pad=20, gap=14)
        self.no.addStretch()
        self.no.addWidget(art("openbook", 135))
        for text, tone in [
            ("这里将保存你的译稿", "serif"),
            ("翻译完成后，可从这里继续校对、查看历史版本或导出文件。", "sub"),
        ]:
            note = label(text, tone, True)
            note.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.no.addWidget(note)
        self.no.addLayout(row(None, button("导入第一份文档", host.open_files, "primary", "add"), None))
        self.no.addStretch()
        self.stack.addWidget(self.empty)
        full, body = frame("panel", pad=16, gap=12)
        self.stack.addWidget(full)
        self.query = entry("按文件名或路径搜索")
        self.filter = Combo(["全部任务", "运行中", "待校对", "已完成", "可继续", "历史成品"], name="筛选任务")
        self.filter.setMaximumWidth(158)
        self.query.textChanged.connect(self.refresh)
        self.filter.currentIndexChanged.connect(self.refresh)
        body.addLayout(row((self.query, 1), self.filter, ib("retry", "刷新", self.refresh)))
        self.list = table(["文件名", "状态", "段落进度", "修订", "更新时间"])
        self.list.setAccessibleName("已导入的文档及任务状态")
        for i, w in ((1, 108), (2, 110), (3, 76), (4, 140)):
            self.list.horizontalHeader().setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
            self.list.setColumnWidth(i, w)
        self.list.setMinimumHeight(110)
        self.list.itemSelectionChanged.connect(self.inspect)
        self.list.itemDoubleClicked.connect(lambda *_: self.open())
        body.addWidget(self.list, 1)
        self.path = Elided("", "sub")
        self.detail = label("", "sub", True)
        self.alert = label("", "warning", True)
        body.addWidget(self.path)
        body.addWidget(self.detail)
        body.addWidget(self.alert)
        self.more = ib("more", "其他任务操作", self.actions)
        self.resume = button("继续", self.proceed, "flat", "play")
        self.export_btn = button("预览与导出", self.export, "", "download")
        self.proof = button("进入校对", self.open, "primary", "review")
        body.addLayout(row(self.more, self.resume, None, self.export_btn, self.proof, gap=7))
        host.queue.changed.connect(self.refresh)
        host.queue.progress.connect(self.progress)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()
        self.refresh()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def tick(self):
        if self.host.queue.active:
            self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.list.setColumnHidden(4, self.width() < 815)
        self.list.setColumnHidden(3, self.width() < 710)
        self.list.setColumnHidden(2, self.width() < 580)
        self.export_btn.setText("  导出" if self.width() < 645 else "  预览与导出")

    def current(self):
        i = self.list.currentRow()
        return self.jobs[i] if 0 <= i < len(self.jobs) else None

    def select_job(self, uid):
        self.query.clear()
        self.filter.setCurrentIndex(0)
        self.refresh()
        for i, job in enumerate(self.jobs):
            if job["id"] == uid:
                self.list.selectRow(i)
                self.list.scrollToItem(self.list.item(i, 0))
                break

    def progress(self, data, event):
        n = event.get("total", 0)
        percent = min(100, round(100 * event.get("done", 0) / n)) if n else 0
        self.stage.setText(
            event.get("label", "准备")
            + "     "
            + (f"{percent}%   ·   " if n > 1 else "")
            + f"等待 {len(self.host.queue.waiting)} 项"
        )
        self.bar.setRange(0, 100 if n else 0)
        self.bar.setValue(percent)

    def refresh(self, *_):
        values = store.all_jobs()
        old = self.current()
        self.summary.setText(
            f"{len(values)} 份文档   ·   "
            + str(sum(v["state"] in ("已修订", "待校对") for v in values))
            + " 份待校对"
        )
        running = self.host.queue.active
        self.active.setVisible(bool(running))
        if running:
            key = running.data.get("job")
            self.running.setText(next((v["name"] for v in values if v["id"] == key), "引擎管理"))
            self.progress(running.data, self.host.queue.last_progress)
        self.stack.setCurrentIndex(int(bool(values)))
        query = self.query.text().strip().casefold()
        f = self.filter.value()
        filters = {
            "运行中": store.BUSY | {"排队"},
            "可继续": {"已暂停", "失败", "已中断"},
            "待校对": {"待校对", "已修订"},
        }
        self.jobs = [
            v
            for v in values
            if query in v["source"].casefold() and (f == "全部任务" or v["state"] in filters.get(f, {f}))
        ]
        self.list.blockSignals(True)
        self.list.setRowCount(len(self.jobs))
        selected = 0
        for i, v in enumerate(self.jobs):
            if old and old["id"] == v["id"]:
                selected = i
            cells(
                self.list,
                i,
                [
                    v["name"],
                    v["state"],
                    f"{v['done']} / {v['total']}" if v["total"] else "—",
                    v["revision"] or "—",
                    datetime.fromtimestamp(v["updated"]).strftime("%m-%d %H:%M"),
                ],
            )
            self.list.item(i, 0).setToolTip(v["source"] + "\n" + v["id"][:10])
        if self.jobs:
            self.list.selectRow(selected)
        self.list.blockSignals(False)
        self.inspect()

    def inspect(self):
        j = self.current()
        self.alert.hide()
        for w in (self.more, self.export_btn, self.proof):
            w.setEnabled(bool(j))
        self.resume.hide()
        if not j:
            self.path.setText("未找到匹配的任务。")
            self.detail.clear()
            return
        busy = self.host.queue.busy(j["id"])
        self.path.setText(j["source"])
        s = j["settings"]
        engine = options().get(s.get("engine"), "旧版文档")
        interrupted = j["state"] in ("失败", "已中断", "已暂停")
        pages = f"{j['page_count']} 页" if j["page_count"] else "待解析"
        detail = f"{engine}   ·   {pages}   ·   {j['calls']} 次调用  /  {j['tokens']} tokens"
        if not interrupted and j["message"]:
            detail += "   ·   " + j["message"]
        self.detail.setText(detail if not j["readonly"] else "从旧版导入的只读成品。")
        if interrupted:
            self.alert.setText(j["message"])
            self.alert.show()
        self.resume.setVisible(
            busy or j["state"] in ("已暂停", "已中断", "失败") or bool(j["total"] and j["done"] < j["total"])
        )
        self.resume.setText("  暂停" if busy else "  继续")
        self.resume.setAccessibleName("暂停" if busy else "继续")
        self.proof.setText("  预览" if j["readonly"] else "  进入校对")
        self.proof.setEnabled(not busy and (j["revision"] > 0 or bool(j["readonly"] and j["sha"])))
        self.export_btn.setEnabled(bool(j["revision"]) and not busy and not j["readonly"])

    def proceed(self):
        j = self.current()
        if not j:
            return
        if self.host.queue.busy(j["id"]):
            self.host.queue.cancel(j["id"])
            return
        if j["settings"].get("engine") and remote(j["settings"]):
            if self.host.prefs["local_only"]:
                self.host.toast("已启用仅本机翻译，无法恢复在线任务。请检查隐私设置。", True)
                return
            if not ask(
                self,
                "恢复在线翻译？",
                "只继续所选的这一条任务。待译文本、表格上下文及命中术语将发送到以下服务，可能产生费用。\n"
                + j["settings"]["endpoint"]
                + "   ·   "
                + j["settings"].get("model", ""),
                "继续",
            ):
                return
        self.host.notice.hide()
        self.host.queue.append(dict(op="translate", job=j["id"]))

    def open(self):
        j = self.current()
        if not j or not self.proof.isEnabled():
            return
        if j["readonly"]:
            self.original()
        else:
            self.host.review_job(j["id"])

    def original(self):
        j = self.current()
        if not j:
            return
        path = store.original(j["id"])
        if path.is_file():
            Reader(self, path, j["name"], count=j["page_count"] or 1).exec()
        else:
            self.host.toast("原件尚未复制完成。", True)

    def export(self):
        j = self.current()
        if j and j["revision"]:
            Editions(self, self.host, j["id"]).exec()

    def actions(self):
        j = self.current()
        if not j:
            return
        menu(
            self.more,
            [
                ("查看任务原件", self.original, bool(j["sha"])),
                ("用新设置重新导入", self.reuse, bool(j["sha"])),
                ("定位本地目录", lambda: self.host.open_dir(taskdir(j["id"]))),
                ("复制任务编号", lambda: self.host.copy_text(j["id"])),
            ],
        )

    def reuse(self):
        j = self.current()
        if not j:
            return
        self.host.go("home")
        self.host.home.add([str(store.original(j["id"]))])
