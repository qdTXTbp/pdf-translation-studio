"""Persistent job library and queue controls."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QHeaderView, QProgressBar, QStackedWidget, QWidget

from . import library, recycle, store, theme
from .engines import PROVIDERS, options, remote
from .outputs import DirectExport, Editions, save_progress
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
    warn,
)
from .viewer import Reader


class History(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.jobs = []
        self.in_trash = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.setInterval(1200)
        layout = box(self, pad=(26, 24, 26, 19), gap=15)
        title = box(gap=4)
        self.heading = label("任务与历史", "h1")
        title.addWidget(self.heading)
        self.summary = label("", "sub", True)
        title.addWidget(self.summary)
        self.bin_btn = button("回收站", self.toggle_bin, "flat", "trash")
        self.new_btn = button("新建翻译", lambda: host.go("home"), "", "add")
        layout.addLayout(row((title, 1), self.bin_btn, self.new_btn))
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
        self.query = entry("搜索题名、DOI、文件名、路径或 SHA")
        self.filter = Combo(
            ["全部任务", "运行中", "待校对", "待补译", "疑似漏译", "已完成", "可继续", "历史成品"],
            name="筛选任务",
        )
        self.filter.setMaximumWidth(158)
        self.query.textChanged.connect(self.refresh)
        self.filter.currentIndexChanged.connect(self.refresh)
        body.addLayout(row((self.query, 1), self.filter, ib("retry", "刷新", self.refresh)))
        self.list = table(["文件名", "状态", "可见 / 应译", "修订", "更新时间"])
        self.list.setAccessibleName("已导入的文档及任务状态")
        for i, w in ((1, 108), (2, 110), (3, 76), (4, 140)):
            self.list.horizontalHeader().setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
            self.list.setColumnWidth(i, w)
        self.list.setMinimumHeight(110)
        self.list.itemSelectionChanged.connect(self.inspect)
        self.list.itemDoubleClicked.connect(lambda *_: self.open())
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.context_menu)
        self.list.installEventFilter(self)
        body.addWidget(self.list, 1)
        self.path = Elided("", "sub")
        self.detail = label("", "sub", True)
        self.alert = label("", "warning", True)
        body.addWidget(self.path)
        body.addWidget(self.detail)
        self.rescan = button("重新识别原件", self.rescan_job, "flat", "retry")
        self.fill_gaps = button("仅补译缺项", lambda: self.retry_pages(missing=True), "flat", "retry")
        body.addLayout(row((self.alert, 1), self.fill_gaps, self.rescan))
        self.more = ib("more", "其他任务操作", self.actions)
        self.remove_btn = button("删除任务", self.remove_task, "flat", "trash")
        self.remove_btn.setMinimumWidth(44)
        self.restore_btn = button("还原任务", self.restore_task, "primary", "undo")
        self.resume = button("继续", self.proceed, "flat", "play")
        self.skip_btn = button("跳过校对", self.skip_review, "link")
        self.export_btn = button("预览与导出", self.export, "", "download")
        self.proof = button("进入校对", self.open, "primary", "review")
        body.addLayout(
            row(
                self.more,
                self.remove_btn,
                self.resume,
                None,
                self.skip_btn,
                self.export_btn,
                self.proof,
                self.restore_btn,
                gap=6,
            )
        )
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
        self.export_btn.setText("  导出" if self.width() < 745 else "  预览与导出")
        self.adjust_actions()

    def adjust_actions(self):
        narrow = self.width() < 715
        title = "永久删除" if self.in_trash else "删除任务"
        self.remove_btn.setText("" if narrow and not self.in_trash else "  " + title)
        self.remove_btn.setAccessibleName(title)
        self.new_btn.setVisible(not self.in_trash and self.width() >= 590)
        selected = self.current()
        self.proof.setText(
            "  预览" if selected and selected["readonly"] else "  校对" if narrow else "  进入校对"
        )

    def toggle_bin(self):
        self.in_trash = not self.in_trash
        self.query.clear()
        self.filter.setCurrentIndex(0)
        self.refresh()

    def current(self):
        i = self.list.currentRow()
        return self.jobs[i] if 0 <= i < len(self.jobs) else None

    def select_job(self, uid):
        self.in_trash = False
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
        values = store.all_jobs(self.in_trash)
        library.index_jobs(values)
        for job in values:
            job["display_state"] = job["state"]
            if self.in_trash or job["readonly"] or job["state"] not in ("已完成", "待校对", "已修订"):
                continue
            if "段未译" in job["message"]:
                job["display_state"] = "未翻译" if "未翻译 ·" in job["message"] else "部分已译"
            elif "页面可见译文" not in job["message"] and store.legacy_scan(job["id"], job["revision"]):
                job["display_state"] = "疑似漏译"
        old = self.current()
        count = len(values) if self.in_trash else recycle.count()
        self.heading.setText("回收站" if self.in_trash else "任务与历史")
        self.bin_btn.setText("  返回任务" if self.in_trash else f"  回收站 ({count})")
        self.bin_btn.setAccessibleName("返回任务" if self.in_trash else "回收站")
        self.bin_btn.setProperty("symbol", "left" if self.in_trash else "trash")
        theme.style_icon(self.bin_btn)
        self.list.horizontalHeaderItem(4).setText("删除时间" if self.in_trash else "更新时间")
        self.filter.setVisible(not self.in_trash)
        for control in (self.more, self.export_btn, self.proof):
            control.setVisible(not self.in_trash)
        self.restore_btn.setVisible(self.in_trash)
        self.summary.setText(
            f"{count} 条已删除任务   ·   可还原或永久删除"
            if self.in_trash
            else f"{len(values)} 份文档   ·   "
            + str(sum(v["display_state"] in ("已修订", "待校对", "疑似漏译") for v in values))
            + " 份待校对"
            + (
                f"   ·   {missing} 份待补译"
                if (missing := sum(v["display_state"] in ("部分已译", "未翻译") for v in values))
                else ""
            )
        )
        running = self.host.queue.active
        self.active.setVisible(bool(running))
        if running:
            key = running.data.get("job")
            self.running.setText(next((v["name"] for v in values if v["id"] == key), "引擎管理"))
            self.progress(running.data, self.host.queue.last_progress)
        self.stack.setCurrentIndex(int(bool(values) or self.in_trash))
        query = self.query.text().strip().casefold()
        f = self.filter.value()
        filters = {
            "运行中": store.BUSY | {"排队"},
            "待补译": {"部分已译", "未翻译"},
            "可继续": {"已暂停", "失败", "已中断", "部分已译", "未翻译"},
            "待校对": {"待校对", "已修订", "疑似漏译", "部分已译", "未翻译"},
        }
        self.jobs = [
            v
            for v in values
            if any(query in v[k].casefold() for k in ("source", "name", "title", "doi", "sha"))
            and (f == "全部任务" or v["display_state"] in filters.get(f, {f}))
        ]
        self.list.blockSignals(True)
        self.list.setRowCount(len(self.jobs))
        selected = 0
        for i, v in enumerate(self.jobs):
            if old and old["id"] == v["id"]:
                selected = i
            numbers = re.match(r"页面可见译文 (\d+)/(\d+) 段", v["message"])
            progress = f"{numbers[1]} / {numbers[2]}" if numbers else "未检查" if v["latest"] else "—"
            cells(
                self.list,
                i,
                [
                    v["name"],
                    v["display_state"],
                    progress,
                    v["revision"] or "—",
                    datetime.fromtimestamp(v.get("removed", v["updated"])).strftime("%m-%d %H:%M"),
                ],
            )
            self.list.item(i, 0).setToolTip(
                "\n".join(filter(None, (v["title"], v["doi"], v["source"], v["sha"] or v["id"][:10])))
            )
            self.list.item(i, 2).setToolTip(
                f"单语版页面可见译文 / 应译片段。已处理 {v['done']}/{v['total']} 个内容块，含原样保留的图表和数字。"
            )
        if self.jobs:
            self.list.selectRow(selected)
        self.list.blockSignals(False)
        self.inspect()

    def inspect(self):
        j = self.current()
        self.alert.hide()
        self.fill_gaps.hide()
        self.rescan.hide()
        self.adjust_actions()
        self.skip_btn.hide()
        self.remove_btn.setEnabled(bool(j))
        self.restore_btn.setEnabled(bool(j and not j.get("purging")))
        for w in (self.more, self.export_btn, self.proof):
            w.setEnabled(bool(j))
        self.resume.hide()
        if not j:
            self.path.setText(
                "回收站为空。" if self.in_trash and not self.query.text() else "未找到匹配的任务。"
            )
            self.detail.clear()
            return
        busy = self.host.queue.busy(j["id"])
        reason = self.delete_blocker(j)
        self.remove_btn.setToolTip(reason or ("永久删除" if self.in_trash else "移至回收站  Delete"))
        self.remove_btn.setEnabled(not reason)
        self.path.setText(j["source"])
        if self.in_trash:
            self.detail.setText(
                "任务编号 "
                + j["id"][:10]
                + "   ·   "
                + (
                    "清理未完成。请关闭占用文件的程序，再点永久删除。"
                    if j["purging"]
                    else "还原后可继续使用原来的进度、译稿和修订记录。"
                )
            )
            return
        s = j["settings"]
        engine = options().get(s.get("engine"), "旧版文档")
        interrupted = j["state"] in ("失败", "已中断", "已暂停")
        pages = f"{j['page_count']} 页" if j["page_count"] else "待解析"
        detail = f"{engine}   ·   {pages}   ·   {j['calls']} 次调用  /  {j['tokens']} tokens"
        if s.get("engine") in PROVIDERS:
            from .usage import summary

            receipt = summary(j["id"], j["calls"])
            detail += "  ·  " + receipt["price"]
            if receipt["token_unknown"]:
                detail += f"  ·  {receipt['token_unknown']} 次未报告用量"
        if not interrupted and j["message"]:
            detail += "   ·   " + j["message"]
        if j["sha"]:
            detail += f" · {j['sha'][:8]} · r{j['revision']}"
        if s.get("backend_label"):
            detail += " · " + s["backend_label"]
        if j.get("exported"):
            detail += f" · 已试排 r{j['exported']}"
        if j.get("pending"):
            detail += f" · 待核对 {j['pending']} 段"
        if j.get("doi"):
            detail += " · DOI " + j["doi"]
        if s.get("call_limit"):
            detail += f" · 限额 {s['call_limit']} 次"
        self.detail.setText(detail if not j["readonly"] else "从旧版导入的只读成品。")
        self.fill_gaps.setVisible(
            bool(
                j["revision"] and not busy and not j["readonly"] and (interrupted or "段未译" in j["message"])
            )
        )
        if interrupted:
            self.alert.setText(j["message"])
            self.alert.show()
        elif not busy and j["display_state"] in ("部分已译", "未翻译"):
            self.alert.setText("已有内容可以保存。仅补译缺项会跳过人工修订和已有可用译文。")
            self.alert.show()
        elif not busy and j["display_state"] == "疑似漏译":
            self.alert.setText("旧版可能将扫描正文误判为插图。重新识别会新建任务，原记录保留。")
            self.alert.show()
            self.rescan.show()
        elif not busy and any(word in j["message"] for word in ("未见有效译文", "部分正文未显示译文")):
            self.alert.setText("请在校对中检查缺项和原页译区。若漏识别扫描正文，可重新识别原件。")
            self.alert.show()
            self.rescan.setVisible(bool(j["sha"]) and not j["readonly"])
        self.resume.setVisible(
            busy or j["state"] in ("已暂停", "已中断", "失败") or bool(j["total"] and j["done"] < j["total"])
        )
        self.resume.setText("  暂停" if busy else "  继续")
        self.resume.setAccessibleName("暂停" if busy else "继续")
        self.proof.setEnabled(not busy and (j["revision"] > 0 or bool(j["readonly"] and j["sha"])))
        self.export_btn.setEnabled(bool(j["revision"]) and not busy and not j["readonly"])
        self.early = bool(busy or not j["revision"] or interrupted or j["done"] < j["total"])
        self.skip_btn.setText("立即导出当前进度" if self.early else "跳过校对")
        self.skip_btn.setVisible(not j["readonly"])
        self.skip_btn.setEnabled(not self.host.queue.snapshot_run and not self.host.queue.after_pause)

    def proceed(self):
        j = self.current()
        if not j or self.in_trash:
            return
        if self.host.queue.busy(j["id"]):
            self.host.queue.cancel(j["id"])
            return
        self.enqueue_translation(j)

    def enqueue_translation(self, j, failed=None, *, missing=False):
        if j["settings"].get("engine") and remote(j["settings"]):
            if self.host.prefs["local_only"]:
                self.host.toast("已启用仅本机翻译，无法恢复在线任务。请检查隐私设置。", True)
                return
            if not ask(
                self,
                "仅补译缺项？" if missing else "重试失败段落？" if failed else "恢复在线翻译？",
                (
                    f"仅补译所选 {len(failed)} 页的缺项。"
                    if missing
                    else f"仅重试所选 {len(failed)} 页的失败段落。"
                    if failed
                    else "只继续所选的这一条任务。"
                )
                + "待译文字、相关语境和命中术语将发送到以下服务，可能产生费用。\n"
                + j["settings"]["endpoint"]
                + "   ·   "
                + j["settings"].get("model", ""),
                "继续",
            ):
                return
        self.host.notice.hide()
        item = dict(op="translate", job=j["id"])
        if failed:
            item["missing_pages" if missing else "failed_pages"] = sorted(failed)
        self.host.queue.append(item)

    def retry_pages(self, *, missing=False):
        from PySide6.QtWidgets import QInputDialog

        from .pipeline import page_range

        j = self.current()
        if not j or self.in_trash or j["readonly"] or self.host.queue.busy(j["id"]):
            return
        failed = store.missing_pages(j["id"]) if missing else store.failed_pages(j["id"])
        if not failed:
            self.host.toast(
                "没有缺少可用译文的段落。来源不清请重新识别，显示异常请重新试排。"
                if missing
                else "当前没有可重试的失败段落。尚未翻译的正文可用「继续」处理。"
            )
            return
        pages = ", ".join(str(n + 1) for n in list(failed)[:12])
        spec, ok = QInputDialog.getText(
            self,
            "仅补译缺项" if missing else "仅重试失败段落",
            f"{len(failed)} 页共 {sum(failed.values())} 段{'缺少可用译文' if missing else '失败'}  ·  页码 {pages}"
            + (" …" if len(failed) > 12 else "")
            + (
                "\n输入页码，如 1-3,5。留空补译所有缺项。跳过人工修订和已有完整译文。"
                if missing
                else "\n输入页码，如 1-3,5。留空重试全部失败段，不改动已完成和未开始的段落。"
            ),
        )
        if not ok:
            return
        try:
            selected = set(failed).intersection(page_range(spec, j["page_count"]))
            if not selected:
                raise ValueError("所选页无可补译缺项。" if missing else "所选页没有可重试的失败段落。")
            self.enqueue_translation(j, selected, missing=missing)
        except ValueError as exc:
            self.host.toast(str(exc), True)

    def open(self):
        j = self.current()
        if not j or self.in_trash or not self.proof.isEnabled():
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
        if j and not self.in_trash and j["revision"]:
            Editions(self, self.host, j["id"]).exec()

    def skip_review(self):
        if (j := self.current()) and not self.in_trash and not j["readonly"]:
            if self.early:
                save_progress(self, self.host, j["id"])
            else:
                DirectExport(self, self.host, j["id"]).exec()

    def eventFilter(self, obj, event):
        if (
            obj is self.list
            and event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Delete
            and not event.modifiers()
        ):
            if not event.isAutoRepeat():
                self.remove_task()
            return True
        return super().eventFilter(obj, event)

    def context_menu(self, pos):
        i = self.list.rowAt(pos.y())
        if i >= 0:
            self.list.selectRow(i)
            self.actions(self.list.viewport().mapToGlobal(pos))

    def actions(self, position=None):
        j = self.current()
        if not j:
            return
        if self.in_trash:
            menu(
                self.list,
                [
                    ("还原任务", self.restore_task, self.restore_btn.isEnabled()),
                    ("永久删除…", self.remove_task, self.remove_btn.isEnabled()),
                ],
                position,
            )
            return
        menu(
            self.more,
            [
                ("查看任务原件", self.original, bool(j["sha"])),
                ("立即导出当前进度", lambda: save_progress(self, self.host, j["id"]), not j["readonly"]),
                (
                    "跳过剩余翻译并导出",
                    lambda: save_progress(self, self.host, j["id"], pause=True),
                    not j["readonly"] and self.host.queue.busy(j["id"]),
                ),
                ("查看同一原件的所有译稿", lambda: self.query.setText(j["sha"]), bool(j["sha"])),
                (
                    "仅补译缺项…",
                    lambda: self.retry_pages(missing=True),
                    bool(j["revision"]) and not self.host.queue.busy(j["id"]) and not j["readonly"],
                ),
                (
                    "仅重试失败段落…",
                    self.retry_pages,
                    bool(j["revision"]) and not self.host.queue.busy(j["id"]) and not j["readonly"],
                ),
                ("调整请求预算", self.change_budget, not self.host.queue.busy(j["id"]) and not j["readonly"]),
                (
                    "优先处理",
                    lambda: self.host.queue.promote(j["id"]),
                    any(x.get("job") == j["id"] for x in self.host.queue.waiting),
                ),
                ("用新设置重新导入", self.reuse, bool(j["sha"])),
                ("重新识别原件…", self.rescan_job, bool(j["sha"]) and not self.host.queue.busy(j["id"])),
                ("定位本地目录", lambda: self.host.open_dir(taskdir(j["id"]))),
                ("复制任务编号", lambda: self.host.copy_text(j["id"])),
                None,
                ("删除任务…", self.remove_task, self.remove_btn.isEnabled()),
            ],
            position,
        )

    def change_budget(self):
        from PySide6.QtWidgets import QInputDialog

        j = self.current()
        from .usage import summary

        receipt = summary(j["id"], j["calls"])
        limit, ok = QInputDialog.getInt(
            self,
            "API 请求总上限",
            f"已请求 {receipt['count']} 次。含重试，0 表示无限制。\n{receipt['price']}。以服务方账单为准。",
            j["settings"].get("call_limit", 0),
            0,
            1000000,
        )
        if ok:
            try:
                store.set_limit(j["id"], limit)
                self.refresh()
            except ValueError as e:
                self.host.toast(str(e), True)

    def reuse(self):
        j = self.current()
        if not j:
            return
        if self.host.go("home"):
            self.host.home.add([str(store.original(j["id"]))], original_name=j["name"])

    def rescan_job(self):
        j = self.current()
        if not j or self.in_trash or not j["sha"] or self.host.queue.busy(j["id"]):
            return
        if self.host.go("home"):
            self.host.home.add([str(store.original(j["id"]))], rescan=True, original_name=j["name"])

    def delete_blocker(self, job):
        queue = self.host.queue
        if queue.snapshot_run and queue.snapshot_run.data["source_job"] == job["id"]:
            return "正在另存当前进度，请稍后再删除。"
        if queue.busy(job["id"]) or job["state"] in store.BUSY | {"排队"}:
            return "请先暂停此任务，待后台处理结束后再删除。"
        if queue.active and queue.active.data["op"] in ("migration", "backup"):
            return "正在备份或迁移，请稍后再试。"
        review = self.host.pages.get("review")
        if review and review.uid == job["id"] and review.dirty:
            return "请先保存校对工作台中的修改。"
        return ""

    def remove_task(self):
        job = self.current()
        if not job:
            return
        if reason := self.delete_blocker(job):
            self.host.toast(reason, True)
            return
        uid = job["id"]
        purge = self.in_trash
        stamp = datetime.fromtimestamp(job["created"]).strftime("%Y-%m-%d %H:%M:%S")
        action = "永久删除" if purge else "移至回收站"
        explanation = (
            "将永久清理该任务的工作副本、修订记录和内部 PDF，无法还原。"
            if purge
            else "可以在回收站中还原译稿、修订记录和进度。"
        )
        if not ask(
            self,
            "永久删除此任务？" if purge else "删除这条任务？",
            f"{job['name']}\n创建于 {stamp}    ·    编号 {uid[:10]}\n\n"
            + explanation
            + "源文件和已另存的 PDF 会保留。",
            action,
        ):
            return
        try:
            if reason := self.delete_blocker(job):
                raise ValueError(reason)
            (recycle.purge if purge else recycle.move)(uid)
            page = self.host.pages.get("review")
            if page and page.uid == uid:
                self.host.pages.pop("review")
                self.host.stack.removeWidget(page)
                page.deleteLater()
            self.host.toast("已永久删除所选任务。" if purge else "已移至回收站，可在右上角打开回收站还原。")
        except (OSError, ValueError, sqlite3.Error) as exc:
            warn(
                self, str(exc) if isinstance(exc, ValueError) else "清理未完成，请关闭占用文件的程序后重试。"
            )
        self.refresh()

    def restore_task(self):
        job = self.current()
        if not self.in_trash or not job:
            return
        try:
            recycle.restore(job["id"])
        except (ValueError, sqlite3.Error) as exc:
            warn(self, exc)
            self.refresh()
            return
        self.select_job(job["id"])
        self.host.toast("已还原所选任务，不会自动启动翻译。")
