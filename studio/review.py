"""One editor for all blocks, including repeated text and individual cells."""

from __future__ import annotations

import json
import re
from collections import defaultdict

from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTextBrowser,
    QWidget,
)

from . import artwork, store, theme
from .engines import PROTECTED, remote
from .layout import LAYOUTS
from .outputs import Editions
from .quality import EQUATION, FORMULA, NUM, UNITS, WORD_UNIT, changes, significant_formula, symbols
from .ui import (
    Combo,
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
    menu,
    role,
    row,
    scroll,
    short,
    warn,
)
from .viewer import Canvas, Reader

FILTERS = {
    "issue": "待核查",
    "high": "科研高风险",
    "missing": "疑似漏译",
    "terms": "术语与歧义",
    "layout": "版面与识别",
    "fixed": "已自动修复",
    "all": "全部段落",
}
TYPES = {
    "text": "正文",
    "figure": "图中内容",
    "cell": "表格",
    "caption": "图表题注",
    "title": "标题",
    "formula": "公式",
    "references": "参考文献",
    "footnote": "脚注",
}


def location(b):
    where = "第 " + str(b["page"] + 1) + " 页"
    if b.get("cell"):
        t, r, c = b["cell"]
        return where + f"  ·  表 {t}  /  第 {r} 行 {c} 列"
    return where + "  ·  " + TYPES.get(b["kind"], "段落")


class Protect(QSyntaxHighlighter):
    def highlightBlock(self, text):
        style = QTextCharFormat()
        style.setForeground(QColor(theme.CURRENT["brand"]))
        style.setBackground(QColor(theme.CURRENT["goldbg"]))
        style.setFontWeight(650)
        for pattern in [NUM, UNITS, FORMULA, EQUATION, WORD_UNIT, PROTECTED]:
            for m in pattern.finditer(text):
                if (pattern is FORMULA or pattern is PROTECTED and m["chemical"]) and not significant_formula(
                    m[0]
                ):
                    continue
                # QTextDocument indices are UTF-16 units.
                start = len(text[: m.start()].encode("utf-16-le")) // 2
                size = len(m[0].encode("utf-16-le")) // 2
                self.setFormat(start, size, style)


class Review(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.uid = None
        self.value = {}
        self.data = {}
        self.blocks = {}
        self.by_page = {}
        self.warnings = {}
        self.outputs = None
        self.folder = None
        self.current = None
        self.idx = 0
        self.out_index = 0
        self.selected_positions = {}
        self.narrow = None
        self.dirty = False
        self.busy = False
        self.stale = False
        self._build()
        self._keys()
        host.queue.completed.connect(self.on_finish)
        host.queue.changed.connect(self.set_busy)

    def _build(self):
        main = box(self, gap=0)
        self.stack = QStackedWidget()
        main.addWidget(self.stack)
        empty = QWidget()
        lay = box(empty, gap=14)
        lay.addStretch()
        lay.addWidget(art("openbook", 132))
        for text, tone in (
            ("校对工作台", "serif"),
            ("从任务历史选择一份已解析的文档，逐段核对原文与译文。", "sub"),
        ):
            note = label(text, tone, True)
            note.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(note)
        lay.addLayout(
            row(None, button("查看任务历史", lambda: self.host.go("history"), "primary", "history"), None)
        )
        lay.addStretch()
        self.stack.addWidget(empty)
        area = QWidget()
        self.stack.addWidget(area)
        layout = box(area, gap=0)
        bar, head = frame("bar", pad=(12, 8, 15, 8), axis="h", gap=8)
        self.back = ib("left", "返回历史", lambda: self.host.go("history"))
        self.name = Elided("", "lead")
        self.revision = label("", "sub")
        self.undo = ib("undo", "撤销修订  Ctrl+Alt+Z", self.undo_edit)
        self.reflow = button("试排", self.rebuild, "flat", "retry")
        self.outputs_btn = button("预览与导出", self.export, "", "download")
        self.navigation = ib("menu", "展开或收起问题列表", self.toggle_list)
        for w in (
            self.back,
            self.navigation,
            self.name,
            self.revision,
            self.undo,
            self.reflow,
            self.outputs_btn,
        ):
            head.addWidget(w, 1 if w == self.name else 0)
        layout.addWidget(bar)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split, 1)
        self.side, side = frame("paper", pad=(12, 18, 12, 12), gap=10)
        self.side.setMinimumWidth(174)
        self.side.setMaximumWidth(360)
        self.count = label("", "h2")
        side.addWidget(self.count)
        self.filter = Combo(FILTERS, "issue", "筛选问题")
        self.filter.currentIndexChanged.connect(self.populate)
        side.addWidget(self.filter)
        from .study import study_dialog

        self.study = button("页图 · 结构与笔记", lambda: study_dialog(self), "flat")
        side.addWidget(self.study)
        self.search = entry("原文、译文、术语、页码或风险")
        self.search.textChanged.connect(self.populate)
        side.addWidget(self.search)
        self.list = QListWidget()
        self.list.setAccessibleName("段落与问题列表")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(self.change_item)
        side.addWidget(self.list, 1)
        self.index_tip = label("选中后可定位原译页", "micro", True)
        side.addWidget(self.index_tip)
        self.split.addWidget(self.side)
        self.center, self.main = frame("base", pad=(12, 10, 12, 10), gap=8)
        self.center.setMinimumWidth(365)
        self.pageno = QSpinBox()
        self.pageno.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pageno.setMinimumWidth(62)
        self.pageno.setKeyboardTracking(False)
        self.pageno.setAccessibleName("跳到原文页码")
        self.pageno.valueChanged.connect(self.jump)
        self.total = label("", "sub")
        self.view = Combo(
            {
                "both": "双页",
                "original": "原文",
                "translated": "译文",
                "sentences": "逐句",
                "changes": "差异",
            },
            "both",
            "对照视图",
        )
        self.view.setFixedWidth(94)
        self.view.currentIndexChanged.connect(self.sync_view)
        self.prev = ib("left", "上一原页", lambda: self.pageno.stepDown())
        self.next = ib("right", "下一原页", lambda: self.pageno.stepUp())
        self.zoom_in = ib("add", "放大", lambda: self.zoom(1.25))
        self.zoom_out = ib("minus", "缩小", lambda: self.zoom(0.8))
        self.fit = ib("fit", "适合页宽", lambda: self.zoom(0))
        self.tool = ib("more", "视图选项", self.view_options)
        self.main.addLayout(
            row(
                self.prev,
                self.pageno,
                self.total,
                self.next,
                None,
                self.view,
                self.zoom_out,
                self.fit,
                self.zoom_in,
                self.tool,
                gap=3,
            )
        )
        self.warning = label("", "warning", True)
        self.warning.hide()
        self.main.addWidget(self.warning)
        self.panes = QSplitter(Qt.Orientation.Horizontal)
        self.panes.setChildrenCollapsible(False)
        self.origin_panel, a = frame("paper", pad=4, gap=5)
        self.trans_panel, z = frame("paper", pad=4, gap=5)
        self.left = Canvas("原文页面，点击段落定位")
        self.right = Canvas("译文页面，点击段落定位")
        for w in (self.left, self.right):
            w.picked.connect(self.pick)
        self.page_title = Elided("原文", "smalltitle")
        self.trans_title = Elided("译文", "smalltitle")
        a.addLayout(row((self.page_title, 1), ib("external", "放大查看原文", lambda: self.full(False))))
        z.addLayout(row((self.trans_title, 1), ib("external", "放大查看译文", lambda: self.full(True))))
        a.addWidget(self.left, 1)
        z.addWidget(self.right, 1)
        self.panes.addWidget(self.origin_panel)
        self.panes.addWidget(self.trans_panel)
        self.main.addWidget(self.panes, 1)
        self.left.scrolled.connect(self.right.align_block)
        self.right.scrolled.connect(self.left.align_block)
        self.text_sheet = QTextBrowser()
        self.text_sheet.setOpenExternalLinks(False)
        self.text_sheet.setOpenLinks(False)
        self.text_sheet.setAccessibleName("逐句原译对照和修订差异，点击段号定位")
        self.text_sheet.document().setDocumentMargin(18)
        self.text_sheet.anchorClicked.connect(
            lambda link: self.pick(link.path()) if link.scheme() == "block" else None
        )
        self.main.addWidget(self.text_sheet, 1)
        self.text_sheet.hide()
        self.position = Elided("", "sub")
        self.cont_prev = ib("left", "上一张译文续页", lambda: self.turn(-1))
        self.cont_next = ib("right", "下一张译文续页", lambda: self.turn(1))
        self.main.addLayout(row((self.position, 1), self.cont_prev, self.cont_next, gap=3))
        self.split.addWidget(self.center)
        self._edit_panel()
        self.split.setSizes([248, 760, 310])
        self.split.setStretchFactor(1, 1)
        bottom, foot = frame("bottom", pad=(15, 8, 15, 8), gap=8, axis="h")
        self.status = Elided("", "sub")
        self.issue_prev = ib("up", "上一项  Alt+Up", lambda: self.walk(-1))
        self.issue_next = ib("down", "下一项  Alt+Down", lambda: self.walk(1))
        self.study_short = button("文献工具", lambda: study_dialog(self), "link")
        foot.addWidget(self.study_short)
        self.edit_toggle = button("校对文字", self.toggle_edit, "link")
        foot.addWidget(self.status, 1)
        for w in (self.issue_prev, self.issue_next, self.edit_toggle):
            foot.addWidget(w)
        layout.addWidget(bottom)

    def _edit_panel(self):
        self.panel, outer = frame("paper", pad=(14, 14, 14, 12), gap=9)
        self.panel.setMinimumWidth(280)
        self.panel.setMaximumWidth(520)
        self.caption = Elided("修订译文", "h2")
        self.history_btn = ib("history", "查看与恢复之前的修订", self.history)
        self.more = ib("more", "其他校对操作", self.extra)
        outer.addLayout(row((self.caption, 1), self.history_btn, self.more, gap=3))
        self.body = QWidget()
        edit = box(self.body, gap=8)
        self.chevron = label("", "warning", True)
        edit.addWidget(self.chevron)
        self.source = QPlainTextEdit()
        self.source.setReadOnly(True)
        self.source.setFixedHeight(101)
        self.source.setAccessibleName("提取的原文")
        self.initial = QPlainTextEdit()
        self.initial.setReadOnly(True)
        self.initial.setFixedHeight(91)
        self.initial.setAccessibleName("初次翻译结果")
        self.candidate = QPlainTextEdit()
        self.candidate.setReadOnly(True)
        self.candidate.setFixedHeight(88)
        self.candidate.setAccessibleName("待确认候选")
        self.suggestion = label("候选修订", "brand", True)
        self.use_suggestion = button(
            "带入编辑", self.edit_suggestion, "link", hint="将候选复制到编辑框，检查并保存后才生效"
        )
        self.edited = QPlainTextEdit()
        self.edited.setMinimumHeight(110)
        self.edited.setAccessibleName("编辑当前译文，Ctrl+S 保存")
        self.edited.setPlaceholderText("在此输入译文，或选择局部重译")
        self.highlights = [
            Protect(w.document()) for w in (self.source, self.initial, self.candidate, self.edited)
        ]
        self.edited.textChanged.connect(self.changed)
        self.initial_label = label("初译", "smalltitle")
        self.advice = label("", "sub", True)
        self.advice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.info = label("", "brand", True)
        self.difference = label("", "sub", True)
        self.difference.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.apply_candidate = button("确认候选", lambda: self.save("接受候选"), "primary", "check")
        self.reject = button("拒绝建议", lambda: self.save("拒绝候选"))
        edit.addWidget(label("原文", "smalltitle"))
        edit.addWidget(self.source)
        edit.addWidget(self.initial_label)
        edit.addWidget(self.initial)
        edit.addLayout(row((self.suggestion, 1), self.use_suggestion, gap=2))
        edit.addWidget(self.candidate)
        edit.addWidget(self.difference)
        edit.addLayout(row(self.apply_candidate, self.reject, gap=6))
        edit.addWidget(self.advice)
        self.formulas = button(
            "公式与符号", self.insert_formula, "link", hint="从本段或内置科学公式库插入 · Ctrl+M"
        )
        edit.addLayout(row((label("当前内容", "smalltitle"), 1), self.formulas))
        edit.addWidget(self.edited, 1)
        edit.addWidget(self.info)
        outer.addWidget(scroll(self.body), 1)
        self.again = button("局部重译", self.retranslate, "flat", "retry")
        self.commit = button("保存修订", lambda: self.save("人工修订"), "primary", "check")
        outer.addLayout(row(self.again, (self.commit, 1), gap=5))
        self.split.addWidget(self.panel)

    def _keys(self):
        short(self, "Ctrl+M", self.insert_formula)
        short(self, "Ctrl+S", lambda: self.save("人工修订"))
        short(self, "Ctrl+Alt+Z", self.undo_edit)
        short(
            self,
            "Ctrl+Return",
            lambda: self.save(
                "接受候选" if self.selected().get("pending") and not self.dirty else "人工修订"
            ),
        )
        short(self, "Alt+Down", lambda: self.walk(1))
        short(self, "Alt+Up", lambda: self.walk(-1))
        short(self, "Ctrl+0", lambda: self.zoom(0))
        short(self, "Ctrl++", lambda: self.zoom(1.25))
        short(self, "Ctrl+-", lambda: self.zoom(0.8))
        short(self, "Ctrl+F", self.search_focus)

    def search_focus(self):
        if not self.uid:
            return
        if not self.side.isVisible():
            self.toggle_list()
        self.search.setFocus()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = 2 if self.width() < 780 else 1 if self.width() < 1140 else 0
        self.shrink()
        if self.narrow != narrow:
            self.narrow = narrow
            self.side.setVisible(narrow == 0)
            self.panel.setVisible(narrow != 2)
            self.panel.setMaximumWidth(16777215 if narrow == 2 else 480)
            self.center.show()
            self.study_short.setVisible(narrow > 0)
            self.edit_toggle.setVisible(narrow > 0)
            self.edit_toggle.setText("收起编辑" if narrow == 1 else "校对文字")
            if self.view.value() not in ("sentences", "changes"):
                self.view.choose("both" if narrow == 0 else "translated" if self.outputs else "original")
            self.split.setSizes([248, 780, 326] if not narrow else [0, 580, 305])
            self.sync_view()

    def shrink(self):
        small = self.width() < 780
        self.revision.setVisible(not small)
        self.reflow.setVisible(not small)
        self.outputs_btn.setText("  导出" if small else "  预览与导出")
        for w in (self.zoom_in, self.zoom_out, self.fit):
            w.setVisible(self.width() >= 960)

    def toggle_list(self):
        visible = not self.side.isVisible()
        self.side.setVisible(visible)
        if not visible:
            self.center.show()
        if visible:
            if self.narrow == 2:
                self.panel.hide()
            self.center.setVisible(self.width() >= 586)
            self.split.setSizes([206, 500, 285])

    def toggle_edit(self):
        visible = not self.panel.isVisible()
        self.panel.setVisible(visible)
        if self.narrow == 2:
            self.side.hide()
            self.center.setVisible(not visible)
        self.edit_toggle.setText(
            "查看原译页" if visible and self.narrow == 2 else "收起编辑" if visible else "校对文字"
        )

    def sync_view(self, *args):
        reading = self.view.value() in ("sentences", "changes")
        self.panes.setVisible(not reading)
        self.text_sheet.setVisible(reading)
        self.origin_panel.setVisible(self.view.value() != "translated")
        self.trans_panel.setVisible(self.view.value() != "original")
        if self.uid:
            self.display()

    def set_busy(self):
        if not self.uid:
            return
        self.busy = self.host.queue.busy(self.uid)
        self.study.setEnabled(not self.busy)
        self.study_short.setEnabled(not self.busy)
        allowed = not self.busy and bool(self.current)
        for w in [
            self.commit,
            self.formulas,
            self.again,
            self.edited,
            self.apply_candidate,
            self.use_suggestion,
            self.reject,
            self.more,
            self.undo,
            self.history_btn,
        ]:
            w.setEnabled(allowed)
        explanation = (
            "当前任务正在运行，完成或暂停后可操作"
            if self.busy
            else "请选择可编辑的段落"
            if not self.current
            else ""
        )
        locked = artwork.read_only(self.selected()) if self.current else False
        self.again.setEnabled(allowed and not locked)
        for field in (self.edited, self.formulas, self.apply_candidate, self.use_suggestion, self.reject):
            field.setEnabled(allowed and not locked)
        self.again.setToolTip(
            explanation or ("数据与图形保留原样" if locked else "只重译选中段，保留人工修订")
        )
        self.commit.setToolTip(
            explanation
            or (
                "请先编辑译文或审阅候选"
                if self.selected().get("pending") and not self.dirty
                else "保存当前修订  Ctrl+S"
            )
        )
        self.commit.setEnabled(allowed and (self.dirty or not self.selected().get("pending")) and not locked)
        for w in [self.reflow, self.outputs_btn]:
            w.setEnabled(not self.busy)
        if self.busy:
            self.status.setText("正在后台处理此文档…")

    def selected(self):
        return self.blocks.get(self.current, {})

    def can_leave(self):
        return not self.dirty or ask(
            self, "当前译文尚未保存", "离开会丢失刚才输入的内容。", "放弃输入", "继续编辑"
        )

    def load(self, uid, preferred=None, keep_filter=False):
        self.uid = uid
        self.dirty = False
        self.stack.setCurrentIndex(1)
        self.value = store.job(uid)
        self.data = store.record(uid)
        artwork.mark(self.data)
        self.blocks = {b["id"]: b for b in self.data["blocks"]}
        self.by_page = defaultdict(dict)
        for key, b in self.blocks.items():
            self.by_page[b["page"]][key] = b["rect"]
        self.folder, self.outputs = store.products(uid)
        self.stale = bool(self.outputs and self.value["revision"] != self.outputs["revision"])
        if not self.outputs and self.view.value() == "translated":
            with QSignalBlocker(self.view):
                self.view.choose("original")
            self.origin_panel.show()
            self.trans_panel.hide()
        self.warnings = defaultdict(list)
        self.page_warnings = defaultdict(list)
        self.outgoing = defaultdict(dict)
        self.origins = []
        self.loc = {}
        if self.outputs:
            if not self.stale:
                for item in self.outputs.get("missing_items", []):
                    self.warnings[item["block"]].append("未译 · " + item["reason"])
                for fmt, out in self.outputs["outputs"].items():
                    for item in (out.get("coverage") or {}).get("details", []):
                        self.warnings[item["block"]].append(
                            ("单语" if fmt == "mono" else "双语") + "未显示 · " + item["reason"]
                        )
            for issue in self.outputs["warnings"]:
                if k := issue.get("block"):
                    self.warnings[k].append(issue["reason"])
                self.page_warnings[issue["page"]].append(issue["reason"])
            mono = self.outputs["outputs"]["mono"]
            self.origins = mono["origins"]
            self.loc = mono["locations"]
            for k, spans in self.loc.items():
                for span in spans:
                    self.outgoing[span["page"]][k] = span["rect"]
        self.name.setText(self.value["name"])
        self.revision.setText(
            f"修订 {self.value['revision']}   ·   " + LAYOUTS[self.value["settings"]["mode"]]
        )
        with QSignalBlocker(self.pageno):
            self.pageno.setRange(1, len(self.data["pages"]))
        self.total.setText("/ " + str(len(self.data["pages"])))
        self.current = preferred if preferred in self.blocks else None
        self.idx = self.selected().get("page", 0)
        if not keep_filter:
            with QSignalBlocker(self.filter):
                self.filter.choose("issue" if any(self.issues(b) for b in self.blocks.values()) else "all")
            with QSignalBlocker(self.search):
                self.search.clear()
        self.populate()
        self.update_editor()
        self.set_busy()

    def issues(self, b):
        return list(
            dict.fromkeys(
                b.get("issues", []) + self.warnings[b["id"]] + ([b["reason"]] if b.get("pending") else [])
            )
        )

    def populate(self, *_):
        if not self.uid:
            return
        mode = self.filter.value()
        q = self.search.text().casefold().strip()
        number = sum(bool(self.issues(b)) for b in self.blocks.values())
        self.count.setText(f"待核查  {number}")
        search = {
            "high": r"数值|公式|单位|上下标|符号|实体|否定|比较|引文|关键词|晶位|矿物名|未知词|增译|可能性|例外|观察范围|因果|显著性|样品编号|峰高",
            "missing": "未译|未显示|原样|缺少|漏译|漏句|失败|异常|未知词|残留|未核实|置信度较低|边界待核实",
            "terms": "术语|矿物名|关键词",
            "layout": "识别|重叠|续页|版面|区域|复制|OCR|映射|边界",
        }
        self.selected_positions = {}
        with QSignalBlocker(self.list):
            self.list.clear()
            for key, b in self.blocks.items():
                issues = self.issues(b)
                if mode == "issue" and not issues:
                    continue
                if mode in search and not re.search(search[mode], " ".join(issues)):
                    continue
                if mode == "fixed" and not b.get("auto"):
                    continue
                if (
                    q
                    and q
                    not in (
                        b["src"]
                        + b["text"]
                        + b.get("pending", "")
                        + str(b.get("terms", []))
                        + " ".join(issues)
                        + f"第{b['page'] + 1}页"
                    ).casefold()
                ):
                    continue
                name = (
                    issues[0]
                    if issues
                    else "人工确认"
                    if b.get("confirmed")
                    else "自动修复"
                    if b.get("auto")
                    else b["src"].replace("\n", " ")[:120]
                )
                text = self.list.fontMetrics().elidedText(
                    name, Qt.TextElideMode.ElideRight, max(130, self.side.width() - 52)
                )
                item = QListWidgetItem(
                    text + f"\n第 {b['page'] + 1} 页   ·   " + TYPES.get(b["kind"], "段落")
                )
                item.setToolTip(location(b) + "\n" + b["src"][:350])
                item.setData(Qt.ItemDataRole.UserRole, key)
                item.setSizeHint(QSize(128, 63))
                if issues:
                    item.setForeground(QColor(theme.CURRENT["brand"]))
                self.selected_positions[key] = self.list.count()
                self.list.addItem(item)
            if not self.current and self.list.count():
                self.current = self.list.item(0).data(Qt.ItemDataRole.UserRole)
            self.list.setCurrentRow(self.selected_positions.get(self.current, -1))
        self.index_tip.setText(
            f"共 {self.list.count()} 项  ·  Alt + ↑ / ↓"
            if self.list.count()
            else "没有匹配的段落，可切换到全部段落。"
        )
        for w in (self.issue_prev, self.issue_next):
            w.setEnabled(self.list.count() > 0)

    def change_item(self, item, previous):
        if item:
            self.pick(item.data(Qt.ItemDataRole.UserRole))

    def pick(self, key):
        if key not in self.blocks:
            return
        if key != self.current and not self.can_leave():
            with QSignalBlocker(self.list):
                self.list.setCurrentRow(self.selected_positions.get(self.current, -1))
            return
        if key != self.current or not self.dirty:
            self.current = key
            with QSignalBlocker(self.list):
                self.list.setCurrentRow(self.selected_positions.get(key, -1))
            self.update_editor()
        if self.narrow and self.side.isVisible():
            self.side.hide()
            self.center.show()
        if self.narrow == 2 and not self.panel.isVisible():
            self.toggle_edit()

    def walk(self, delta):
        if not self.list.count():
            return
        pos = self.list.currentRow()
        self.list.setCurrentRow((pos + delta) % self.list.count() if pos >= 0 else 0)

    def jump(self, page):
        if not self.uid or page - 1 == self.idx:
            return
        if not self.can_leave():
            with QSignalBlocker(self.pageno):
                self.pageno.setValue(self.idx + 1)
            return
        self.idx = page - 1
        self.current = next(iter(self.by_page[self.idx]), None)
        with QSignalBlocker(self.list):
            self.list.setCurrentRow(self.selected_positions.get(self.current, -1))
        self.update_editor()

    def update_editor(self):
        b = self.selected()
        self.dirty = False
        self.body.setEnabled(bool(b))
        self.idx = b.get("page", self.idx)
        self.out_index = next(
            (s["page"] for s in self.loc.get(self.current, [])),
            next((i for i, p in enumerate(self.origins) if p == self.idx), 0),
        )
        with QSignalBlocker(self.pageno):
            self.pageno.setValue(self.idx + 1)
        self.prev.setEnabled(self.idx > 0)
        self.next.setEnabled(self.idx + 1 < len(self.data["pages"]))
        locked = artwork.read_only(b)
        self.caption.setText(
            b["skip"] if b.get("joined_to") else "原样保留" if locked else "修订译文" if b else "本页无文字块"
        )
        self.chevron.setText(
            "  ·  ".join(self.issues(b))
            if b and self.issues(b)
            else "已人工确认"
            if b.get("confirmed")
            else "已保留原文"
            if b.get("preserve")
            else "未发现明显问题"
            if b
            else "本页无可编辑段落，请核对原页。"
        )
        role(self.chevron, "warning" if not b or self.issues(b) else "ready")
        self.source.setPlainText(b.get("src", ""))
        self.initial.setPlainText(b.get("initial", ""))
        show_initial = bool(b.get("initial")) and b.get("initial") not in (b.get("text"), b.get("pending"))
        self.initial_label.setVisible(show_initial)
        self.initial.setVisible(show_initial)
        candidate = b.get("pending", "")
        self.candidate.setPlainText(candidate)
        delivered = bool(
            self.outputs and not self.stale and self.current in self.outputs.get("candidates_used", [])
        )
        self.suggestion.setText(
            ("初译候选" if candidate == b.get("initial") else "候选修订")
            + ("  ·  已用于试排，未经人工确认" if delivered else "  ·  尚未确认")
        )
        for w in (self.candidate, self.suggestion, self.use_suggestion, self.apply_candidate, self.reject):
            w.setVisible(bool(candidate))
        self.commit.setProperty("tone", "" if candidate else "primary")
        theme.polish(self.commit)
        theme.style_icon(self.commit)
        self.difference.setVisible(bool(candidate))
        if candidate:
            before = symbols(b["src"])
            after = symbols(candidate)
            fields = [
                k + "   " + ("  ".join(before[k]) or "无") + "   →   " + ("  ".join(after[k]) or "无")
                for k in before
                if before[k] != after[k]
            ]
            self.difference.setText("\n".join(fields)[:450] or b.get("reason", "确认后才写入"))
        tips = ["当前内容按原样保留。可译的标签可在对应段落中修订。"] if locked else []
        if memory := b.get("memory"):
            tips.append(f"初译来自人工记忆 #{memory['id']} · {memory['origin']} · 本段需独立确认")
        if opinion := b.get("second_opinion"):
            triggers = "、".join(opinion.get("triggers", []))
            evidence = "、".join(opinion.get("source_diffs", []))
            tips.append(
                "本地复核 · "
                + opinion["reason"]
                + ("\n复核原因 · " + triggers if triggers else "")
                + ("\n复核稿与原文差异 · " + evidence if evidence else "")
                + "\n"
                + opinion["text"]
            )
        if b and self.value["settings"].get("tm_scope", "off") != "off":
            from .library import candidates

            hits = candidates(
                self.uid, self.value["settings"], b, self.value["settings"]["tm_scope"] == "global"
            )
            if hits:
                tips.append(f"记忆建议 {hits[0]['score']}% · {hits[0]['tgt'][:130]}")
        for k, v in b.get("terms", []):
            tips.append(k + "  →  " + v)
        for k, choices in b.get("conflicts", []):
            tips.append(k + " 可译为 " + " / ".join(choices))
        if b.get("repeat_header"):
            tips.append("跨页重复表头")
        if b.get("auto"):
            tips.append("已自动处理  ·  " + b["auto"][-1][2])
        if b.get("error"):
            tips.append(b["error"])
        self.advice.setVisible(bool(tips))
        self.advice.setText("\n".join(tips))
        self.edited.setPlaceholderText(
            "原图、公式和数据保持不变" if locked else "在此输入译文，或选择局部重译"
        )
        self.edited.setAccessibleName("保留原文，只读" if locked else "编辑当前译文，Ctrl+S 保存")
        with QSignalBlocker(self.edited):
            self.edited.setPlainText(self.editor_value(b))
        self.info.hide()
        self.commit.setText("  保存修订")
        check = (self.outputs or {}).get("coverage", {})
        visible = (
            f"    ·    正文可见 {check['visible']}/{check['expected']} 段" if check and not self.stale else ""
        )
        self.status.setText(
            f"修订 {self.value['revision']}    ·    {self.value['pending']} 段待确认{visible}    ·    引擎调用 {self.value['calls']} 次"
            + ("    ·    试排有待更新" if self.stale else "")
        )
        self.display()
        self.set_busy()

    def display(self):
        if not self.uid:
            return
        self.position.setText(location(self.selected()) if self.current else f"第 {self.idx + 1} 页")
        self.page_title.setText(f"  原文  /  {self.idx + 1}")
        self.trans_title.setText(f"  译文  /  {self.out_index + 1}" if self.outputs else "  尚未试排")
        reading = self.view.value() in ("sentences", "changes")
        if reading:
            from .reading import sheet

            keys = list(self.by_page[self.idx])
            self.text_sheet.setHtml(
                sheet([self.blocks[k] for k in keys], self.current, self.view.value(), theme.CURRENT)
            )
            if self.current in keys:
                self.text_sheet.scrollToAnchor(f"p{keys.index(self.current)}")
        if not reading and self.view.value() != "translated":
            self.left.display(store.original(self.uid), self.idx, self.by_page[self.idx], self.current)
        if not reading and self.view.value() != "original":
            self.right.display(
                self.folder / "mono.pdf" if self.outputs else None,
                self.out_index,
                self.outgoing[self.out_index],
                self.current,
            )
        pages = [i for i, p in enumerate(self.origins) if p == self.idx]
        for w in (self.cont_prev, self.cont_next):
            w.setVisible(not reading and len(pages) > 1 and self.view.value() != "original")
        if pages:
            self.cont_prev.setEnabled(pages[0] < self.out_index)
            self.cont_next.setEnabled(pages[-1] > self.out_index)
        warnings = list(
            dict.fromkeys(self.page_warnings[self.idx] + self.data["pages"][self.idx]["warnings"])
        )
        if self.stale:
            warnings.insert(0, f"右页仍是修订 {self.outputs['revision']}，请重新试排。")
        self.warning.setVisible(bool(warnings))
        self.warning.setText("   ·   ".join(warnings)[:100])

    def turn(self, delta):
        next_page = self.out_index + delta
        if 0 <= next_page < len(self.origins) and self.origins[next_page] == self.idx:
            self.out_index = next_page
            self.display()

    def full(self, translated):
        if not self.uid:
            return
        if translated:
            if not self.outputs:
                self.rebuild()
                return
            Reader(self, self.folder / "mono.pdf", "译文", self.out_index, len(self.origins)).exec()
        else:
            Reader(self, store.original(self.uid), "原文", self.idx, len(self.data["pages"])).exec()

    def zoom(self, amount):
        if self.view.value() in ("sentences", "changes"):
            if not amount:
                self.text_sheet.setFont(self.font())
            elif amount > 1:
                self.text_sheet.zoomIn()
            else:
                self.text_sheet.zoomOut()
            return
        self.left.zoom(amount)
        self.right.zoom(amount)

    def view_options(self):
        menu(
            self.tool,
            [
                ("放大", lambda: self.zoom(1.25)),
                ("缩小", lambda: self.zoom(0.8)),
                ("适合页宽", lambda: self.zoom(0)),
                None,
                ("原文大图", lambda: self.full(False)),
                ("译文大图", lambda: self.full(True), bool(self.outputs)),
                ("重新试排", self.rebuild, not self.busy),
            ],
        )

    def edit_suggestion(self):
        candidate = self.selected().get("pending")
        if not candidate or self.busy or not self.can_leave():
            return
        self.edited.setPlainText(candidate)
        self.edited.setFocus()

    @staticmethod
    def editor_value(b):
        if artwork.read_only(b) and b.get("text") == b.get("src"):
            return ""
        return b.get("text", "")

    def changed(self):
        if not self.current:
            return
        txt = self.edited.toPlainText()
        self.dirty = txt != self.editor_value(self.selected())
        if artwork.read_only(self.selected()):
            self.dirty = False
            self.commit.setEnabled(False)
            return
        self.commit.setEnabled(not self.busy and (self.dirty or not self.selected().get("pending")))
        diff = changes(self.selected()["src"], txt)
        self.info.setVisible(self.dirty)
        self.info.setText(("待确认  ·  " + "、".join(diff) + "变化") if diff else "已修改，Ctrl+S 保存")
        self.commit.setText("  确认修改" if self.dirty and diff else "  保存修订")

    def save(self, action, text=None):
        if not self.current or self.busy:
            return
        b = self.selected()
        if artwork.read_only(b):
            return
        if action == "人工修订" and b.get("pending") and not self.dirty:
            self.edit_suggestion()
            return
        if action != "人工修订" and not self.can_leave():
            return
        if action == "接受候选" and not b.get("pending"):
            return
        txt = self.edited.toPlainText() if text is None else text
        proposed = {
            "接受候选": b.get("pending"),
            "人工修订": txt,
            "还原初译": b.get("initial"),
            "恢复版本": txt,
        }.get(action)
        if proposed and not artwork.read_only(b) and (diff := changes(b["src"], proposed)):
            if not ask(
                self,
                "确认" + "、".join(diff) + "变化？",
                location(b)
                + "\n\n原文\n"
                + b["src"][:250]
                + "\n\n拟保存\n"
                + proposed[:250]
                + "\n\n请对照原始页面确认后保存。",
                "已核对，保存",
            ):
                return
        try:
            store.edit(self.uid, self.current, action, txt, expected=self.value["revision"])
            self.load(self.uid, self.current, True)
        except (OSError, ValueError) as e:
            warn(self, e)

    def extra(self):
        b = self.selected()
        menu(
            self.more,
            [
                ("标记为误报", lambda: self.save("标记误报"), not b.get("pending")),
                ("保留原文", lambda: self.save("保留原文")),
                ("还原初译", lambda: self.save("还原初译"), bool(b.get("initial"))),
                ("撤销自动修复", lambda: self.save("撤销自动修复"), bool(b.get("auto"))),
                (
                    "将候选放入编辑框",
                    lambda: self.edited.setPlainText(b.get("pending", "")),
                    bool(b.get("pending")),
                ),
            ],
        )

    def undo_edit(self):
        if not self.uid or self.busy or not self.can_leave():
            return
        try:
            selected = store.undo(self.uid)
            self.load(self.uid, selected, True)
        except ValueError as exc:
            self.host.toast(str(exc))

    def history(self):
        history = store.history(self.uid, self.current)
        if not history:
            self.host.toast("这段文字还没有人工修订记录。")
            return
        d = Dialog(self, "段落修订记录", 645, 495)
        options = Combo({i: f"修订 {r['rev']}  ·  {r['action']}" for i, r in enumerate(history)})
        text = QPlainTextEdit()
        text.setReadOnly(True)

        def show(*args):
            item = json.loads(history[options.value()]["after"])
            text.setPlainText(item.get("text", ""))

        options.currentIndexChanged.connect(show)
        show()
        d.layout_box.addWidget(options)
        d.layout_box.addWidget(text, 1)
        d.actions("恢复为新修订")
        if d.exec():
            self.save("恢复版本", text.toPlainText())

    def insert_formula(self):
        if not self.current or self.busy:
            return
        from .formula_dialog import choose

        if result := choose(self, self.selected().get("src", "")):
            self.edited.insertPlainText(result)
            self.edited.setFocus()

    def retranslate(self):
        if not self.current or self.busy or artwork.read_only(self.selected()) or not self.can_leave():
            return
        settings = self.value["settings"]
        if remote(settings) and not ask(
            self,
            "发送本段进行重译？",
            "本段原文和命中术语将发送至 " + settings["endpoint"] + "，可能产生费用。",
            "局部重译",
        ):
            return
        self.dirty = False
        self.host.queue.append(dict(op="retry", job=self.uid, bid=self.current, rev=self.value["revision"]))

    def rebuild(self):
        if not self.uid or self.busy or not self.can_leave():
            return
        self.dirty = False
        self.host.queue.append(
            dict(
                op="export",
                job=self.uid,
                mode=self.value["settings"]["mode"],
                dual=self.value["settings"].get("dual", "repeat"),
            )
        )

    def export(self):
        if not self.uid or self.busy or not self.can_leave():
            return
        Editions(self, self.host, self.uid).exec()

    def on_finish(self, data, reply):
        if self.uid and data.get("job") == self.uid:
            if not self.dirty:
                self.load(self.uid, (reply.get("data") or {}).get("selected", self.current), True)
            if not reply["ok"]:
                self.host.toast(reply["message"], True)
