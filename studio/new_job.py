"""Import a batch, inspect locally, then override individual documents."""

from __future__ import annotations

import base64
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QFileDialog,
    QFrame,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QWidget,
)

from . import credentials, settings, store, theme
from .engines import PROVIDERS, options, remote, validate_endpoint
from .layout import LAYOUTS, PAGE_LAYOUTS
from .pipeline import page_range
from .quality import TARGETS
from .resources import CATALOG, pretty, status
from .ui import (
    Combo,
    Dialog,
    Elided,
    art,
    ask,
    auxiliary,
    box,
    button,
    entry,
    field,
    frame,
    ib,
    label,
    line,
    role,
    row,
    scroll,
    warn,
)
from .vocabulary import GENRES, MODES, libraries

OCR = {"auto": "逐页自动识别", "always": "强制 OCR", "off": "关闭 OCR"}
SOURCES = {"auto": "自动识别", **TARGETS}


class PickLibraries(Dialog):
    def __init__(self, parent, prefs, recommended):
        super().__init__(parent, "选择专业与术语库", 680, 690)
        self.prefs = prefs
        self.rec = list(recommended)
        self.libs = libraries()
        self.lst = QListWidget()
        self.lst.setAccessibleName("可选术语库，空格键切换，列表靠前的库优先")
        self.lst.setMinimumHeight(204)
        self.mode = Combo(MODES, prefs["vocabulary"])
        self.previous = self.mode.value()
        self.selections = {k: list(prefs.get(k, [])) for k in ("manual", "selected", "excluded")}
        self.desc = label("", "sub", True)
        self.search = entry("查找专业或自建术语库")
        self.search.textChanged.connect(self.filter)
        self.info = label("", "brand")
        self.clear = button("全部清空", self.clear_all, "flat")
        self.up = ib("up", "提高优先级", lambda: self.move(-1))
        self.down = ib("down", "降低优先级", lambda: self.move(1))
        lay = self.layout_box
        lay.addLayout(field("选库模式", self.mode))
        lay.addWidget(self.desc)
        lay.addLayout(row((self.search, 1), self.up, self.down, self.clear))
        lay.addWidget(self.lst, 1)
        lay.addWidget(self.info)
        self.actions("应用", self.submit)
        self.mode.currentIndexChanged.connect(self.switch)
        self.lst.itemChanged.connect(self.count_items)
        self.populate()

    def collect(self):
        if self.previous == "auto":
            return
        manual = self.previous == "manual"
        picked = []
        removed = []
        for i in range(self.lst.count()):
            item = self.lst.item(i)
            name = item.data(Qt.ItemDataRole.UserRole)
            if item.checkState() == Qt.CheckState.Checked:
                picked.append(name)
            elif not manual and (name in self.rec or name in self.selections["excluded"]):
                removed.append(name)
        self.selections["manual" if manual else "selected"] = picked
        if not manual:
            self.selections["excluded"] = removed

    def switch(self):
        self.collect()
        self.previous = self.mode.value()
        self.populate()

    def populate(self):
        mode = self.previous
        self.desc.setText(
            {
                "auto": "按全文、章节和段落选择相关专业。无法判断的同词异义会列入校对清单。",
                "manual": "只使用勾选的词库。上方优先，清空后保持零张，切换模式也会记住。",
                "assist": "自动识别相关专业。勾选可优先采用，取消推荐项可排除该库。半选表示采用智能推荐。",
            }[mode]
        )
        self.lst.blockSignals(True)
        self.lst.clear()
        selected = self.selections["manual" if mode == "manual" else "selected"]
        keys = list(dict.fromkeys([*selected, *self.rec, *self.libs]))
        if mode == "auto":
            keys = self.rec or list(self.libs)
        for key in keys:
            if key not in self.libs:
                continue
            lib = self.libs[key]
            prefix = "推荐  ·  " if key in self.rec else ""
            item = QListWidgetItem(prefix + lib["name"] + f"     {len(lib['terms'])} 条")
            item.setData(Qt.ItemDataRole.UserRole, key)
            if mode != "auto":
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                state = Qt.CheckState.Unchecked
                if key in selected:
                    state = Qt.CheckState.Checked
                elif mode == "assist" and key in self.rec and key not in self.selections["excluded"]:
                    state = Qt.CheckState.PartiallyChecked
                item.setCheckState(state)
            self.lst.addItem(item)
        self.lst.blockSignals(False)
        for w in (self.up, self.down, self.clear):
            w.setEnabled(mode != "auto")
        self.filter()
        self.count_items()

    def move(self, delta):
        n = self.lst.currentRow()
        if n < 0 or not 0 <= n + delta < self.lst.count():
            return
        self.lst.insertItem(n + delta, self.lst.takeItem(n))
        self.lst.setCurrentRow(n + delta)
        self.count_items()

    def filter(self):
        key = self.search.text().strip().casefold()
        for i in range(self.lst.count()):
            item = self.lst.item(i)
            item.setHidden(key not in (item.text() + item.data(Qt.ItemDataRole.UserRole)).casefold())

    def clear_all(self):
        if self.mode.value() == "assist":
            self.mode.choose("manual")
        for i in range(self.lst.count()):
            self.lst.item(i).setCheckState(Qt.CheckState.Unchecked)

    def count_items(self):
        v = sum(self.lst.item(i).checkState() == Qt.CheckState.Checked for i in range(self.lst.count()))
        self.info.setText(
            "由文档内容决定"
            if self.previous == "auto"
            else "未启用术语库"
            if self.previous == "manual" and v == 0
            else f"手选 {v} 张   ·   共 {len(self.libs)} 张可用"
        )

    def submit(self):
        self.collect()
        self.prefs.update(self.selections)
        self.prefs["vocabulary"] = self.previous
        self.accept()


class Advanced(Dialog):
    def __init__(self, parent, prefs, spec):
        super().__init__(parent, "页码与文字识别", 520, 440)
        self.pages = entry("留空翻译全文，例如 1-3, 5, 9", spec)
        self.ocr = Combo(OCR, prefs["ocr"])
        self.layout_box.addLayout(field("翻译页码", self.pages))
        self.layout_box.addWidget(label("未选中的页面保留原文。", "sub", True))
        self.layout_box.addLayout(field("扫描页处理", self.ocr))
        self.layout_box.addWidget(
            label(
                "自动模式会在缺字、乱码或含隐藏文字层的扫描页上运行本机 OCR。复杂图表建议核对。", "sub", True
            )
        )
        self.layout_box.addStretch()
        self.actions("应用")


class Fields(QFrame):
    changed = Signal()

    def __init__(self, prefs, host):
        super().__init__()
        self.setProperty("role", "panel")
        self.host = host
        self.prefs = prefs
        self.rec = []
        self.pages = ""
        lay = box(self, pad=(20, 18, 20, 18), gap=11)
        self.manage = button("管理引擎", lambda: host.go("engines"), "link")
        lay.addLayout(row(label("翻译设置", "h2"), None, self.manage))
        self.source = Combo(SOURCES, prefs["source"], "源语言")
        self.target = Combo(TARGETS, prefs["target"], "译入语言")
        lay.addLayout(row((self.source, 1), label("→", "sub"), (self.target, 1), gap=6))
        self.profile = Combo(
            {"custom": "指定引擎", "fast": "快速离线初译", "study": "科研精读"}, prefs["profile"], "任务档"
        )
        self.profile.activated.connect(self.apply_profile)
        lay.addWidget(self.profile)
        self.engine = Combo(options(), prefs["engine"])
        self.engine.activated.connect(lambda *_: self.profile.choose("custom"))
        lay.addLayout(field("翻译引擎", self.engine))
        self.engine_note = label("", "sub", True)
        lay.addWidget(self.engine_note)
        self.genre = Combo(GENRES, prefs["genre"])
        self.mode = Combo(PAGE_LAYOUTS, prefs["mode"] if prefs["mode"] in PAGE_LAYOUTS else "smart")
        lay.addLayout(row(field("文档类型", self.genre), field("排版策略", self.mode), gap=10))
        self.mode_tip = label("", "sub", True)
        lay.addWidget(self.mode_tip)
        self.journal = QCheckBox("论文精排 · 双栏、横表和图签")
        self.journal.setToolTip(
            "英译中论文可在原页内调整分栏、转正表格并原位翻译图中标签。图线和数据优先保留。"
        )
        self.journal.setChecked(prefs.get("journal", True))
        self.journal.toggled.connect(self.sync)
        lay.addWidget(self.journal)
        lay.addWidget(line())
        self.choose = button("选择专业", self.pick, "flat", "terms")
        self.vocab = Elided("", "sub")
        lay.addLayout(row(label("专业术语", "lead"), None, self.choose))
        lay.addWidget(self.vocab)
        lay.addStretch()
        self.more = button("页码与文字识别", self.advanced, "flat", "settings")
        lay.addWidget(self.more)
        for w in (self.source, self.target, self.mode, self.genre):
            w.currentIndexChanged.connect(self.sync)
        self.engine.currentIndexChanged.connect(self.engine_change)
        self.sync()

    def pick(self):
        dialog = PickLibraries(self, self.prefs, self.rec)
        if dialog.exec():
            self.sync()

    def advanced(self):
        d = Advanced(self, self.prefs, self.pages)
        if d.exec():
            self.prefs["ocr"] = d.ocr.value()
            self.pages = d.pages.text().strip()
            self.sync()

    def apply_profile(self, *_):
        mode = self.profile.value()
        if mode != "custom":
            choices = (
                ("hy-3-7-q8", "hy-3-7", "hy-7", "hy-3-18-q8", "hy-3-18", "hy-18")
                if mode == "study"
                else ("hy-3-18", "hy-18", "hy-3-18-q8")
            )
            key = next((k for k in choices if status(k) == "已安装"), choices[1])
            if mode == "study":
                self.genre.choose("学术论文")
                self.journal.setChecked(True)
            if (
                mode == "fast"
                and status(key) != "已安装"
                and self.source.value() in ("en", "auto")
                and self.target.value() == "zh"
                and status("argos-en-zh") == "已安装"
            ):
                key = "argos-en-zh"
            self.engine.choose(key)
        self.sync()

    def engine_change(self):
        if self.engine.value() in ("argos-en-zh", "argos-zh-en"):
            self.source.choose("auto")
            self.target.choose(self.engine.value().split("-")[-1])
        self.sync()

    def sync(self, *args):
        for k in ("source", "target", "engine", "genre", "mode"):
            self.prefs[k] = getattr(self, k).value()
        self.prefs["profile"] = self.profile.value()
        self.prefs["continuation"] = self.mode.value() == "complete"
        self.prefs["dual"] = "repeat"
        self.prefs["journal"] = self.journal.isChecked()
        self.journal.setVisible(
            self.mode.value() in ("smart", "complete")
            and self.prefs["target"] == "zh"
            and self.prefs["genre"] in ("学术论文", "自动识别")
        )
        key = self.engine.value()
        if key in PROVIDERS:
            p = self.prefs["providers"][key]
            msg = p["model"] or "请先选择服务模型"
            note = (
                "文本将发给 " + p["endpoint"]
                if remote({**p, "engine": key})
                else "本机外部服务可能转发，需单独限速 · " + p["endpoint"]
            )
            limit = self.prefs.get("call_limit", 0)
            if limit:
                note += f"。每份文档限 {limit} 次请求，含重试。达到上限会暂停，可在设置中调整。"
            self.engine_note.setText(msg + "  ·  " + note)
        else:
            state = status(key) if key in CATALOG else "已登记"
            if (
                not key.startswith("argos-")
                and state in ("已安装", "已登记")
                and status(self.prefs["runtime"]) != "已安装"
            ):
                state = "还需安装对应的 llama.cpp 运行程序"
            from . import performance
            from .trial import brief

            mode = performance.current(self.prefs).name
            note = performance.MODES[mode] + (" · 仅 CPU" if mode == "quiet" else "")
            if key.startswith("hy-") and mode == "full":
                note += " " + brief(self.prefs)
            self.engine_note.setText(
                "本机离线运行，文档内容留在本机。" + note
                if state in ("已安装", "已登记")
                else state + "  ·  可在引擎中心下载或从本地安装。"
            )
        self.mode_tip.setText(
            {
                "complete": "先在原页精排，放不下的完整段落接在该页后。双语续页左侧重复对应原文。",
                "smart": "单语保持原页数，双语左原文、右译文。"
                + (" 轻量包适合初读，科研精读可选已安装的 Hy-MT3。" if key == "argos-en-zh" else ""),
                "strict": "限定原文字框，放不下会提示，不增页。",
            }[self.mode.value()]
        )
        m = self.prefs["vocabulary"]
        count = len(self.prefs.get("manual" if m == "manual" else "selected", []))
        t = (
            "未启用术语库"
            if m == "manual" and count == 0
            else MODES[m] + (f"  ·  已选 {count} 张" if count and m != "auto" else "")
        )
        self.vocab.setText(t)
        self.more.setText("  " + (self.pages or "全部页") + "   ·   " + OCR[self.prefs["ocr"]])
        self.changed.emit()

    def data(self):
        self.sync()
        return dict(settings.snapshot(self.prefs), pages=self.pages)

    def refresh(self):
        self.engine.fill(options(), self.prefs["engine"])
        with QSignalBlocker(self.journal):
            self.journal.setChecked(self.prefs.get("journal", True))
        with QSignalBlocker(self.profile):
            self.profile.choose(self.prefs["profile"])
        for k in ("source", "target", "genre", "mode"):
            with QSignalBlocker(getattr(self, k)):
                getattr(self, k).choose(
                    "smart" if k == "mode" and self.prefs[k] == "reading" else self.prefs[k]
                )
        self.sync()


class Drop(QFrame):
    files = Signal(list)

    def __init__(self):
        super().__init__()
        self.setProperty("role", "drop")
        self.setAcceptDrops(True)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self.setProperty("dragging", True)
            theme.polish(self)

    def dragLeaveEvent(self, e):
        self.setProperty("dragging", False)
        theme.polish(self)

    def dropEvent(self, e):
        self.dragLeaveEvent(e)
        self.files.emit([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])
        e.acceptProposedAction()


class Home(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.records = []
        self.pending = 0
        self.tasks = []
        self.overrides = {}
        self.last_compact = None
        self._init_layout()
        self.fields.changed.connect(self.options_changed)
        self.refresh()

    def _init_layout(self):
        outer = box(self, pad=0, gap=0)
        surface = QWidget()
        lay = box(surface, pad=(30, 24, 30, 18), gap=19)
        head = box(gap=5)
        head.addWidget(label("文献与新建", "h1"))
        head.addWidget(label("导入 PDF，选择翻译引擎和排版方式。", "sub", True))
        self.shortcut = button("历史任务", lambda: self.host.go("history"), "flat", "history")
        lay.addLayout(row((head, 1), self.shortcut))
        self.columns = box(axis="h", gap=20)
        self.contents = box(gap=14)
        self.drop = Drop()
        self.drop.files.connect(self.add)
        drop = box(self.drop, pad=22, gap=10)
        self.stack = QStackedWidget()
        self.blank = QWidget()
        blank = box(self.blank, gap=9)
        blank.addStretch(2)
        blank.addWidget(art("openbook", 148))
        blank.addSpacing(4)
        for text, tone in (
            ("将 PDF 拖到这里", "serif"),
            ("论文、书籍、技术手册或扫描件，可一次导入多份。", "sub"),
        ):
            w = label(text, tone, True)
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            blank.addWidget(w)
        blank.addSpacing(12)
        self.pick = button("选择 PDF", self.browse, "primary", "add", "选择 PDF 文件  Ctrl+O")
        self.pick.setMinimumWidth(158)
        blank.addLayout(row(None, self.pick, None))
        blank.addStretch(2)
        self.stack.addWidget(self.blank)
        loaded = QWidget()
        full = box(loaded, gap=9)
        self.summary = label("待译文档", "h2")
        self.plus = ib("add", "添加文档", self.browse)
        self.remove = ib("trash", "从列表移除所选文件", self.erase)
        full.addLayout(row(self.summary, None, self.plus, self.remove))
        self.files = QListWidget()
        self.files.setAccessibleName("待译文档")
        self.files.setIconSize(QSize(53, 68))
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.files.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.files.setMinimumHeight(130)
        self.files.currentRowChanged.connect(self.select)
        self.files.itemDoubleClicked.connect(lambda *_: self.customize())
        full.addWidget(self.files, 1)
        self.document, card = frame("panel", pad=16, gap=20, axis="h")
        self.cover = label("")
        self.cover.setFixedSize(134, 188)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setAccessibleName("原件首页缩略图")
        card.addWidget(self.cover)
        info = box(gap=10)
        self.book_title = label("", "title", True)
        self.attributes = Elided("", "sub")
        self.source_summary = label("", "ready", True)
        self.layout_tip = label("", "sub", True)
        info.addStretch()
        info.addWidget(self.book_title)
        info.addWidget(self.attributes)
        info.addWidget(self.source_summary)
        info.addWidget(self.layout_tip)
        info.addStretch()
        card.addLayout(info, 1)
        full.addWidget(self.document, 1)
        self.document.hide()
        self.risk = button("逐页预检", self.preflight, "flat")
        self.read_btn = button("只读原文", self.read_only, "flat")
        full.addLayout(row(self.risk, self.read_btn, None))
        self.detail = label("", "sub", True)
        self.change = button("单独设置", self.customize, "link", "settings")
        full.addLayout(row((self.detail, 1), self.change))
        self.stack.addWidget(loaded)
        drop.addWidget(self.stack)
        self.drop.setMinimumHeight(328)
        self.contents.addWidget(self.drop, 1)
        self.checks, guard = frame("panel", pad=(20, 15, 20, 17), gap=9)
        guard.addLayout(row(label("质量与版面保护", "title"), None, label("分级校对", "badge")))
        self.always = QCheckBox("总是跳过校对，直接采用机器译文")
        self.always.toggled.connect(self.remember_review)
        guard.addWidget(self.always)
        self.skip = QCheckBox("本批跳过人工校对，直接生成单语和双语 PDF")
        self.candidates = QCheckBox("采用待确认的机器译文（数字或公式可能有误）")
        self.review_note = label("", "sub", True)
        self.skip.toggled.connect(self.review_options)
        self.reset_review()
        guard.addWidget(self.skip)
        guard.addWidget(self.candidates)
        guard.addWidget(self.review_note)
        self.recommend = Elided("自动识别双栏、表格和扫描页", "sub")
        guard.addWidget(self.recommend)
        self.contents.addWidget(self.checks)
        self.fields = Fields(self.host.prefs, self.host)
        self.fields.setMinimumWidth(322)
        self.fields.setMaximumWidth(404)
        self.columns.addLayout(self.contents, 3)
        self.columns.addWidget(self.fields, 2)
        lay.addLayout(self.columns, 1)
        outer.addWidget(scroll(surface), 1)
        bottom, footer = frame("bottom", pad=(28, 13, 28, 13), axis="h")
        self.foot = Elided("未选择文件", "sub")
        self.run = button("开始翻译", self.start, "primary", "arrow", "开始翻译  Ctrl+Enter")
        self.run.setMinimumWidth(158)
        footer.addWidget(self.foot, 1)
        self.trial = button("三页试译", lambda: self.start(trial=True), "flat")
        self.trial.setEnabled(False)
        footer.addWidget(self.trial)
        footer.addWidget(self.run)
        outer.addWidget(bottom)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < 795
        if narrow != self.last_compact:
            self.last_compact = narrow
            self.columns.setDirection(
                QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
            )
            self.fields.setMaximumWidth(16777215 if narrow else 404)
            self.shortcut.setVisible(not narrow)
        self.cover.setVisible(self.width() >= 980 or 560 <= self.width() < 795)

    def reset_review(self):
        direct = self.host.prefs.get("always_use_machine") is True
        self.always.blockSignals(True)
        self.always.setChecked(direct)
        self.always.blockSignals(False)
        self.skip.setChecked(direct)
        self.candidates.setChecked(direct)
        self.review_options(direct)

    def remember_review(self, enabled):
        self.host.prefs["always_use_machine"] = enabled
        self.host.persist()
        self.reset_review()

    def review_options(self, direct):
        self.candidates.setVisible(direct)
        self.candidates.setChecked(direct)
        self.review_note.setText(
            "先检查并补译，再另存两份 PDF 和清单。人工修订优先。取消本批勾选可临时恢复人工校对。"
            if direct
            else "先补译缺项。草稿优先显示可用的机器候选，数字、单位和公式的风险会列入清单。"
        )

    def options_changed(self):
        self.host.persist()
        self.select()

    def refresh(self):
        if self.always.isChecked() != (self.host.prefs.get("always_use_machine") is True):
            self.reset_review()
        self.fields.refresh()
        self._display()

    def browse(self):
        files, _ = QFileDialog.getOpenFileNames(self, "导入待翻译文件", "", "PDF 文档 (*.pdf)")
        if files:
            self.add(files)

    def add(self, paths, *, rescan=False, original_name=""):
        known = {r["path"] for r in self.records}
        new = [
            str(Path(p).resolve())
            for p in paths
            if p and Path(p).is_file() and Path(p).suffix.lower() == ".pdf"
        ]
        todo = [p for p in dict.fromkeys(new) if p not in known]
        if not todo:
            self.host.toast("请选择新的 PDF 文件，列表中已有的同一路径会自动跳过。", True)
            return
        self.pending += 1
        self._display()

        def finished(response):
            self.pending -= 1
            idx = len(self.records)
            if response["ok"]:
                for rec in response["data"]:
                    if not any(known["path"] == rec["path"] for known in self.records):
                        if original_name:
                            rec["original_name"] = original_name
                        if rescan:
                            rec["rescan"] = True
                        self.records.append(rec)
            else:
                self.host.toast(response["message"], True)
            self._display(idx)

        self.tasks.append(
            auxiliary(
                self,
                {"op": "inspect", "paths": todo, "target": self.fields.target.value()},
                finished,
                lambda e: self.foot.setText(e["label"]),
            )
        )

    def _display(self, index=None):
        selected = self.files.currentRow() if index is None else index
        self.files.blockSignals(True)
        self.files.clear()
        pix = QPixmap()
        for r in self.records:
            name = r.get("original_name") or Path(r["path"]).name
            status = (
                r.get("error")
                or f"{r['pages']} 页    ·    {r['scans']} 页需识别    ·    {r['language']}    ·    {r['genre']}"
            )
            if r.get("rescan"):
                status += "   ·   重新识别扫描页"
            if r["path"] in self.overrides:
                status += "   ·   独立设置"
            title = r.get("title") if not r.get("original_name") else name
            title = (title or name).strip().replace("\n", " ")[:200]
            if title == Path(name).stem:
                title = name
            item = QListWidgetItem(title + "\n" + status)
            if r.get("thumb"):
                pix = QPixmap()
                if pix.loadFromData(base64.b64decode(r["thumb"]), "PNG"):
                    item.setIcon(QIcon(pix))
            item.setToolTip(title + "\n" + r["path"] + "\n" + status)
            item.setSizeHint(QSize(50, 81))
            self.files.addItem(item)
        self.files.blockSignals(False)
        n = len(self.records)
        single = n == 1 and not self.records[0].get("error") and not pix.isNull()
        self.document.setVisible(bool(single))
        self.files.setVisible(not single)
        if single:
            r = self.records[0]
            self.cover.setPixmap(
                pix.scaled(
                    self.cover.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.book_title.setText(title if len(title) < 115 else title[:111] + "…")
            self.book_title.setToolTip(title)
            self.attributes.setText(f"{r['genre']}   ·   {r['language']}   ·   {r['pages']} 页")
            risks = r.get("risks", [])
            ocr = sum(a.get("route") == "page" for a in risks)
            mixed = sum(a.get("route") == "region" for a in risks)
            suspect = sum(bool(a.get("unknown") or a.get("suspect") or a.get("hidden")) for a in risks)
            self.source_summary.setText(
                "   ·   ".join(
                    s
                    for s in (
                        f"文字层 {len(risks) - ocr - mixed} 页" if len(risks) > ocr + mixed else "",
                        f"局部检查 {mixed} 页" if mixed else "",
                        f"建议 OCR {ocr} 页" if ocr else "",
                        f"异常或隐藏 {suspect} 页" if suspect else "",
                    )
                    if s
                )
                or "可查看逐页预检"
            )
            role(self.source_summary, "warning" if suspect or ocr else "ready")
            hint = "建议先试译并核对识别结果" if suspect or ocr else "建议使用完整译文优先，先在原页保留图表和栏序"
            if r.get("rescan"):
                hint = "已选择强制 OCR，建议先进行三页试译"
            if r["path"] in self.overrides:
                chosen = self.overrides[r["path"]]["prefs"]
                hint = (
                    "已单独设置  ·  "
                    + options().get(chosen["engine"], chosen["engine"])
                    + "  ·  "
                    + LAYOUTS[chosen["mode"]]
                )
            self.layout_tip.setText(hint)
        if n:
            self.files.setCurrentRow(max(0, min(n - 1, selected)))
        self.stack.setCurrentIndex(int(bool(n)))
        self.summary.setText(f"待译文档   {n}")
        self.run.setEnabled(bool(n) and not self.pending and all(not v.get("error") for v in self.records))
        self.trial.setEnabled(self.run.isEnabled() and n == 1)
        why = (
            ""
            if self.run.isEnabled()
            else "请等待预检完成"
            if self.pending
            else "请移除无法读取的文件"
            if n
            else "请先选择 PDF"
        )
        self.trial.setToolTip(
            why or ("三页试译仅适用于单份文档" if n > 1 else "按所选页码试译前 3 页，保留待译列表")
        )
        self.run.setToolTip(why or "开始翻译  Ctrl+Enter")
        self.run.setText(f"  翻译 {n} 份文档" if n > 1 else "  开始翻译")
        self.foot.setText(
            "正在本机检查 PDF…"
            if self.pending
            else (
                f"共 {n} 份文档  ·  {sum(r.get('pages', 0) for r in self.records)} 页  ·  将生成单语和双语 PDF"
                if n
                else "导入文件后可预检页数、扫描页和专业方向"
            )
        )
        self.select()

    def select(self, *_):
        idx = self.files.currentRow()
        if not 0 <= idx < len(self.records):
            self.fields.rec = []
            self.recommend.setText("自动识别双栏、表格和扫描页")
            return
        r = self.records[idx]
        rec = r.get("recommend", [])
        self.fields.rec = rec
        self.change.setEnabled(not r.get("error"))
        self.read_btn.setEnabled(not r.get("error"))
        self.risk.setEnabled(not r.get("error"))
        libs = libraries()
        self.recommend.setText(
            "建议专业   " + ("、".join(libs[k]["name"] for k in rec if k in libs) or "暂未匹配")
        )
        self.detail.setText(
            r.get("error") or f"{pretty(r['size'])}   ·   " + (r.get("original_name") or Path(r["path"]).name)
        )
        self.detail.setToolTip(r["path"])

    def erase(self):
        i = self.files.currentRow()
        if i < 0:
            return
        self.overrides.pop(self.records.pop(i)["path"], None)
        self._display(i)

    def customize(self):
        idx = self.files.currentRow()
        if idx < 0:
            return
        rec = self.records[idx]
        path = rec["path"]
        dialog = Dialog(self, "单独设置此文档", 485, 735)
        dialog.layout_box.addWidget(Elided(Path(path).name, "brand"))
        preferences = deepcopy(self.overrides.get(path, {}).get("prefs", self.host.prefs))
        edit = Fields(preferences, self.host)
        edit.manage.hide()
        edit.rec = rec.get("recommend", [])
        edit.pages = self.overrides.get(path, {}).get("pages", self.fields.pages)
        edit.sync()
        dialog.layout_box.addWidget(edit)
        manual = QCheckBox("仅此文档人工校对")
        manual.setChecked(self.overrides.get(path, {}).get("manual_review", False))
        dialog.layout_box.addWidget(manual)

        def reset():
            self.overrides.pop(path, None)
            dialog.reject()

        dialog.actions("仅应用到此文件", extra=button("随批次设置", reset, "flat"))
        if dialog.exec():
            self.overrides[path] = dict(prefs=preferences, pages=edit.pages, manual_review=manual.isChecked())
        self._display(idx)

    def preflight(self):
        from .study import risk_dialog

        i = self.files.currentRow()
        if 0 <= i < len(self.records):
            risk_dialog(self, self.records[i])

    def read_only(self):
        i = self.files.currentRow()
        if i < 0:
            return
        r = self.records[i]
        override = self.overrides.get(r["path"])
        data = settings.snapshot(override["prefs"]) if override else self.fields.data()
        data.update(pages="", skip_review=False, use_candidates=True)
        key = store.create(r["path"], data)
        self.host.show_task(key)
        self.host.queue.append(dict(op="read", job=key))

    def start(self, *, trial=False):
        if not self.run.isEnabled():
            return
        items = []
        destinations = set()
        try:
            for rec in self.records:
                override = self.overrides.get(rec["path"])
                if override:
                    prefs = deepcopy(override["prefs"])
                    prefs["providers"] = self.host.prefs["providers"]
                    data = dict(settings.snapshot(prefs), pages=override["pages"])
                else:
                    data = self.fields.data()
                if rec.get("rescan"):
                    data["ocr"] = "always"
                direct = self.skip.isChecked() and not (override or {}).get("manual_review")
                data.update(skip_review=direct, use_candidates=not direct or self.candidates.isChecked())
                chosen = sorted(page_range(data["pages"], rec["pages"]))
                if trial:
                    data["pages"] = ",".join(str(v + 1) for v in chosen[:3])
                data["strict_offline"] = self.host.prefs["strict_offline"]
                data["call_limit"] = self.host.prefs["call_limit"]
                key = data["engine"]
                if data["source"] == data["target"]:
                    raise ValueError("源语言和译入语言相同，请检查设置。")
                if key.startswith("argos-"):
                    _, src, tgt = key.split("-")
                    if data["target"] != tgt or data["source"] not in ("auto", src):
                        raise ValueError("请选择与当前语言包相符的语言，或换用支持多语的引擎。")
                    if data["source"] == "auto" and rec.get("language") in (
                        "日语",
                        "英语" if src == "zh" else "中文",
                    ):
                        raise ValueError(
                            f"{Path(rec['path']).name} 的预检语种可能不受当前语言包支持，请核对源语言或切换引擎。"
                        )
                if key in PROVIDERS:
                    if data["strict_offline"]:
                        raise ValueError("严格离线已启用，请选工作台托管的本地引擎。")
                    url = validate_endpoint(data["endpoint"])
                    if not data["model"] or (key == "deepseek" and not credentials.get(url)):
                        self.host.go("engines")
                        page = self.host.pages["engines"]
                        page.views.setCurrentIndex(1)
                        page.online.selectRow(page.profiles.index(key))
                        missing = "模型名称" if not data["model"] else "服务密钥"
                        self.host.toast(f"请在「连接设置」中填写{missing}。已保留待译文档。", True)
                        return
                    if remote(data) and self.host.prefs["local_only"]:
                        raise ValueError("已启用仅本机翻译。请切换本机引擎或更改隐私设置。")
                    direction = "外部本机服务，可能转发" if not remote(data) else "在线服务"
                    count = (
                        sum(rec["risks"][i]["chars"] for i in (chosen[:3] if trial else chosen))
                        if rec.get("risks")
                        else rec.get("chars", 0)
                    )
                    estimate = f"约 {count} 个原生字符，未含 OCR"
                    if remote(data) or override:
                        destinations.add(
                            f"文档 {len(items) + 1} · {direction} · {url} · {data['model']} · 第 {data['pages'] or '全部'} 页 · {estimate} · 请求上限 {data['call_limit'] or '未设'} · 费用未知"
                        )
                else:
                    required = ([key] if key in CATALOG else []) + (
                        [] if key.startswith("argos-") else [data["runtime"]]
                    )
                    if "llama-cuda" in required:
                        required.append("cuda-libs")
                    missing = [CATALOG[k].name for k in required if status(k) != "已安装"]
                    if missing:
                        self.host.go("engines")
                        self.host.toast("请先安装 " + "、".join(missing) + "。已保留待译文档。", True)
                        return
                reviewer = data.get("review_engine")
                if reviewer and reviewer != key:
                    required = [reviewer, data["runtime"]]
                    if "llama-cuda" in required:
                        required.append("cuda-libs")
                    if any(k not in CATALOG or status(k) != "已安装" for k in required):
                        raise ValueError(
                            "所选本地复核模型或运行组件未安装。请先在引擎中心安装，或在设置中关闭高风险段复核。"
                        )
                items.append((rec["path"], data))
        except ValueError as exc:
            warn(self, exc)
            return
        if destinations and not ask(
            self,
            "确认向所选翻译服务发送文本",
            "所选页的待译文字、图表标签、文献题名、相邻语境和命中术语将发送给以下服务，可能产生费用。\n\n"
            + "\n".join(sorted(destinations)),
            "继续翻译",
        ):
            return
        self.host.notice.hide()
        for index, (path, data) in enumerate(items):
            uid = store.create(path, data)
            if index == 0:
                self.host.show_task(uid)
            self.host.queue.append(dict(op="translate", job=uid))
        if trial:
            return
        self.records.clear()
        self.overrides.clear()
        self.reset_review()
        self._display()
