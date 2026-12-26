"""Field mapping, conflict preview and reversible glossary editing."""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QGridLayout,
    QHeaderView,
    QListWidget,
    QListWidgetItem,
    QSpinBox,
    QSplitter,
    QWidget,
)

from . import vocabulary as vocab
from .paths import read
from .quality import TARGETS
from .termio import FIELDS, FORMATS, HEADERS, export, read_table
from .ui import (
    Combo,
    Dialog,
    Elided,
    ask,
    box,
    button,
    cells,
    entry,
    field,
    frame,
    ib,
    label,
    line,
    menu,
    role,
    row,
    table,
    warn,
)

FILTER = "术语文件 (*.csv *.xlsx *.txt *.tsv *.tbx *.json)"
OUT = ";;".join(f"{title} (*.{ext})" for ext, title in FORMATS.items())


class ImportWizard(Dialog):
    def __init__(self, parent, path):
        super().__init__(parent, "导入专业术语库", 880, 880)
        self.path = Path(path)
        self.libs = vocab.libraries()
        self.ready = []
        self.data = None
        self.stats = None
        self.done_key = None
        lay = self.layout_box
        lay.addWidget(Elided(self.path.name, "brand"))
        kind = self.path.suffix.lower()
        self.filetype = kind
        self.name = entry("术语库名称", self.path.stem)
        self.merge_into = Combo(
            {
                "": "新建自定义词库",
                **{
                    k: lib["name"] + ("  ·  复制后合并" if lib.get("builtin") else "")
                    for k, lib in self.libs.items()
                },
            },
            name="合并到",
        )
        self.policy = Combo(
            {"both": "保留不同义项", "skip": "保留已有译法", "incoming": "优先本次译法"}, name="同词异译"
        )
        lay.addLayout(
            row(field("合并到", self.merge_into), field("名称", self.name), field("同词异译时", self.policy))
        )
        self.encoding = Combo(
            {
                "auto": "自动编码",
                "utf-8-sig": "UTF-8",
                "gb18030": "GB18030",
                "big5": "Big5",
                "utf-16": "UTF-16",
            }
        )
        self.separator = Combo(
            {"": "自动分列", "\t": "制表符", ",": "逗号", ";": "分号", "|": "竖线", "=": "等号", " ": "空格"}
        )
        self.sheet = Combo([], name="工作表")
        self.header = Combo({"auto": "识别表头", "yes": "有表头", "no": "无表头"})
        self.start = QSpinBox()
        self.start.setAccessibleName("导入起始行")
        self.start.setRange(1, 5000)
        if kind in (".xlsx", ".csv", ".tsv", ".txt"):
            opt = (
                row(field("工作表", self.sheet))
                if kind == ".xlsx"
                else row(field("文件编码", self.encoding), field("分隔符", self.separator))
            )
            opt.addLayout(field("首行类型", self.header))
            opt.addLayout(field("起始行", self.start))
            lay.addLayout(opt)
        self.source = Combo(
            {"": "按文件", "en": "英语", "zh": "中文", **TARGETS} if kind == ".tbx" else TARGETS,
            "" if kind == ".tbx" else "en",
        )
        self.target = Combo(
            {"": "按文件", **TARGETS} if kind == ".tbx" else TARGETS, "" if kind == ".tbx" else "zh"
        )
        self.domain = entry("未填写时沿用原有专业")
        lay.addLayout(
            row(field("源语言", self.source), field("目标语言", self.target), field("默认专业", self.domain))
        )
        lay.addWidget(line())
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        self.mapping = {}
        for i, (k, title) in enumerate(zip(FIELDS, HEADERS)):
            c = Combo([])
            self.mapping[k] = c
            grid.addLayout(field(title + (" *" if i < 2 else ""), c), i // 4, i % 4)
            c.currentIndexChanged.connect(self.analyze)
        lay.addLayout(grid)
        self.preview = table(["原文", "译文", "语种", "专业"])
        self.preview.setMinimumHeight(145)
        self.preview.verticalHeader().setDefaultSectionSize(39)
        self.preview.setAccessibleName("预览前 100 条")
        lay.addWidget(self.preview, 1)
        self.result = label("", "sub", True)
        lay.addWidget(self.result)
        self.details = button("查看冲突与坏行", self.problems, "flat")
        self.actions("确认导入", self.submit, self.details)
        self.merge_into.currentIndexChanged.connect(self.choose_lib)
        self.policy.currentIndexChanged.connect(self.analyze)
        for control in (self.separator, self.encoding, self.sheet, self.header):
            control.currentIndexChanged.connect(self.load)
        for control in (self.source, self.target):
            control.currentIndexChanged.connect(self.load if kind == ".tbx" else self.analyze)
        self.domain.editingFinished.connect(self.analyze)
        self.start.valueChanged.connect(self.load)
        self.load()

    def choose_lib(self):
        info = self.libs.get(self.merge_into.value())
        self.name.setText(
            (info["name"] + (" · 个人版" if info.get("builtin") else "")) if info else self.path.stem
        )
        self.name.setEnabled(not info or bool(info.get("builtin")))
        self.analyze()

    def load(self, *args):
        try:
            header = {"auto": None, "yes": True, "no": False}[self.header.value()]
            self.data = read_table(
                self.path,
                encoding=self.encoding.value(),
                sep=self.separator.value(),
                header=header,
                sheet=self.sheet.value() or 0,
                start=self.start.value(),
                source=self.source.value(),
                target=self.target.value(),
            )
            if self.data.sheets:
                self.sheet.fill(dict(enumerate(self.data.sheets)), self.sheet.value() or 0)
            options = {-1: "忽略或用默认值", **dict(enumerate(self.data.columns))}
            for key, c in self.mapping.items():
                c.fill(options, self.data.suggested[key])
            self.analyze()
        except Exception as exc:
            self.data = None
            self.preview.setRowCount(0)
            self.ok.setEnabled(False)
            self.result.setText(
                "无法解析该文件。"
                + (str(exc)[:140] if isinstance(exc, ValueError) else "请检查文件内容和格式。")
            )
            role(self.result, "warning")

    def analyze(self, *args):
        if self.data is None:
            return
        try:
            rows, bad = self.data.entries(
                {k: c.value() for k, c in self.mapping.items()},
                self.source.value() or "en",
                self.target.value() or "zh",
                self.domain.text().strip(),
                self.path.name,
            )
            existing = self.libs.get(self.merge_into.value(), {}).get("terms", [])
            _, stat = vocab.merge(existing, rows, self.policy.value())
            self.ready = rows
            self.stats = stat
            self.bad = bad
            self.preview.setRowCount(min(len(rows), 100))
            for i, r in enumerate(rows[:100]):
                cells(
                    self.preview,
                    i,
                    [r["source"], r["target"], r["src_lng"] + " → " + r["tgt_lng"], r["domain"]],
                )
            self.result.setText(
                f"有效 {len(rows)} 条  ·  重复 {stat['duplicates']} 条  ·  同词异译 {len(stat['conflicts'])} 条  ·  跳过坏行 {len(bad)} 条  ·  预览前 100 条"
            )
            self.ok.setEnabled(bool(rows))
            self.details.setEnabled(bool(stat["conflicts"] or bad))
            role(self.result, "warning" if stat["conflicts"] or bad else "sub")
        except ValueError as e:
            self.ok.setEnabled(False)
            self.result.setText(str(e))
            role(self.result, "warning")

    def problems(self):
        d = Dialog(self, "同词异译与无法导入的行", 700, 495)
        w = table(["原文 / 行号", "已有译法", "本次译法 / 原因"])
        values = [(a["source"], a["target"], b["target"]) for a, b in self.stats["conflicts"]]
        values.extend((f"第 {n} 行", "", why) for n, why in self.bad)
        w.setRowCount(len(values))
        for i, vals in enumerate(values):
            cells(w, i, vals)
        d.layout_box.addWidget(w)
        d.outer.addWidget(button("返回", d.accept))
        d.exec()

    def submit(self):
        self.analyze()
        if not self.ok.isEnabled():
            return
        try:
            self.done_key, _ = vocab.commit(
                self.name.text(), self.ready, self.merge_into.value(), self.policy.value()
            )
            self.accept()
        except (ValueError, OSError) as exc:
            warn(self, exc)


class TermsPage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.key = None
        self.page = 0
        self.matches = []
        self.libraries = {}
        layout = box(self, pad=(25, 24, 25, 20), gap=16)
        header = box(gap=3)
        header.addWidget(label("术语与记忆", "h1"))
        self.description = label("", "sub", True)
        header.addWidget(self.description)
        self.more = ib("more", "词库操作", self.menu)
        self.undo = ib("undo", "撤销上一次词库变更", self.rollback)
        self.load = button("导入词库", self.import_library, "primary", "upload")
        from .study import memory_dialog

        layout.addLayout(
            row(
                (header, 1),
                button("记忆库", lambda: memory_dialog(self), "flat"),
                self.undo,
                self.more,
                self.load,
                gap=5,
            )
        )
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        side, sl = frame("panel", pad=12, gap=10)
        self.search = entry("搜索专业方向")
        self.search.textChanged.connect(self.filter_libraries)
        sl.addWidget(self.search)
        self.list = QListWidget()
        self.list.setAccessibleName("专业方向及自建词库")
        self.list.currentItemChanged.connect(self.choose)
        sl.addWidget(self.list, 1)
        self.split.addWidget(side)
        content, cl = frame("panel", pad=15, gap=11)
        self.title = Elided("", "h2")
        self.kind = label("", "badge")
        self.new = ib("add", "新增术语", lambda: self.edit_term(True))
        self.remove_button = ib("trash", "删除所选自定义术语", self.delete_term)
        cl.addLayout(row((self.title, 1), self.kind, self.new, self.remove_button, gap=6))
        self.query = entry("搜索原词、译文、别名或备注")
        self.query.textChanged.connect(self.search_terms)
        cl.addWidget(self.query)
        self.table = table(["原文", "译文", "语言对"])
        self.table.setAccessibleName("术语列表，双击查看或编辑")
        self.table.itemDoubleClicked.connect(lambda *_: self.edit_term())
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(2, 115)
        cl.addWidget(self.table, 1)
        self.summary = Elided("", "sub")
        self.prev = ib("left", "上一页", lambda: self.flip(-1))
        self.next = ib("right", "下一页", lambda: self.flip(1))
        cl.addLayout(
            row((self.summary, 1), button("查看与编辑", self.edit_term, "flat"), self.prev, self.next, gap=4)
        )
        self.split.addWidget(content)
        self.split.setSizes([245, 750])
        self.split.setStretchFactor(1, 1)
        layout.addWidget(self.split, 1)
        self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 695
        self.split.setOrientation(Qt.Orientation.Vertical if compact else Qt.Orientation.Horizontal)
        self.table.setColumnHidden(2, compact)
        if compact:
            self.split.setSizes([180, max(250, self.height() - 280)])

    def refresh(self, key=None):
        self.libraries = vocab.libraries()
        self.description.setText(
            f"{len(self.libraries)} 张词库   ·   共 {sum(len(v['terms']) for v in self.libraries.values()):,} 条，含跨专业同义项"
        )
        self.undo.setEnabled(bool(read(vocab.PATH, {}).get("previous")))
        previous = key or self.key
        self.list.blockSignals(True)
        self.list.clear()
        selected = 0
        for i, (k, lib) in enumerate(
            sorted(self.libraries.items(), key=lambda item: item[1].get("builtin", False))
        ):
            item = QListWidgetItem(lib["name"])
            item.setToolTip(f"{lib['name']}  ·  {len(lib['terms'])} 条")
            item.setData(Qt.ItemDataRole.UserRole, k)
            self.list.addItem(item)
            if k == previous:
                selected = i
        self.list.blockSignals(False)
        self.list.setCurrentRow(selected)
        self.filter_libraries()

    def filter_libraries(self):
        q = self.search.text().casefold()
        for idx in range(self.list.count()):
            it = self.list.item(idx)
            it.setHidden(q not in (it.text() + it.data(Qt.ItemDataRole.UserRole)).casefold())

    def choose(self, current, *_):
        if not current:
            return
        self.key = current.data(Qt.ItemDataRole.UserRole)
        lib = self.libraries[self.key]
        self.title.setText(lib["name"])
        self.kind.setText("内置" if lib.get("builtin") else "自建")
        self.remove_button.setEnabled(not lib.get("builtin"))
        self.search_terms()

    def search_terms(self, *_):
        if self.key not in self.libraries:
            return
        q = self.query.text().casefold()
        self.matches = [
            (i, v)
            for i, v in enumerate(self.libraries[self.key]["terms"])
            if (not q or q in " ".join(str(v.get(k, "")) for k in FIELDS).casefold())
        ]
        self.page = 0
        self.flip(0)

    def flip(self, delta):
        self.page = max(0, min(max(0, (len(self.matches) - 1) // 100), self.page + delta))
        batch = self.matches[100 * self.page : 100 * (self.page + 1)]
        self.table.setRowCount(len(batch))
        for i, (_, term) in enumerate(batch):
            cells(self.table, i, [term["source"], term["target"], term["src_lng"] + " → " + term["tgt_lng"]])
        self.prev.setEnabled(self.page > 0)
        self.next.setEnabled((self.page + 1) * 100 < len(self.matches))
        if batch:
            self.table.selectRow(0)
        self.summary.setText(
            f"{len(self.matches):,} 条   ·   {self.page + 1} / {max(1, math.ceil(len(self.matches) / 100))} 页"
        )

    def selected(self):
        i = self.table.currentRow()
        return (
            self.matches[i + 100 * self.page] if 0 <= i < len(self.matches) - 100 * self.page else (None, {})
        )

    def edit_term(self, new=False):
        idx, val = (None, {}) if new else self.selected()
        if not new and idx is None:
            return
        lib = self.libraries[self.key]
        readonly = lib.get("builtin")
        d = Dialog(self, "新增术语" if new else "术语详情", 550, 690)
        if readonly:
            d.layout_box.addWidget(label("保存修改时会创建个人副本，内置表保留原样。", "sub", True))
        fields = {}
        for key, title in zip(FIELDS, HEADERS):
            if key in ("src_lng", "tgt_lng"):
                w = Combo(TARGETS, val.get(key, "zh" if key == "tgt_lng" else "en"))
                if val.get(key) and val[key] not in TARGETS:
                    w.addItem(val[key], val[key])
                    w.choose(val[key])
            else:
                w = entry(
                    "用 | 分隔多个同义词" if key == "aliases" else title,
                    val.get(key, lib["name"] if key == "domain" else "用户录入" if key == "origin" else ""),
                )
            fields[key] = w
            d.layout_box.addLayout(field(title, w))
        d.actions("另存为个人副本" if readonly else "保存")
        if d.exec():
            item = {k: w.value() if isinstance(w, Combo) else w.text().strip() for k, w in fields.items()}
            if not item["source"] or not item["target"]:
                warn(self, "原词和译文均不能为空。")
                return
            values = list(lib["terms"])
            if idx is not None:
                values.pop(idx)
            rows, stats = vocab.merge(values, [item])
            if stats["conflicts"] and not ask(
                self,
                "同一专业有不同译法，保留两个义项？",
                "两项均保留时，如果语境不足将在校对清单中提示歧义。",
                "保留两项",
            ):
                return
            if readonly:
                key, _ = vocab.commit(lib["name"] + " · 个人版", rows)
            else:
                key = self.key
                vocab.update({key: {**lib, "terms": rows}}, "编辑术语")
            self.refresh(key)

    def menu(self):
        editable = not self.libraries[self.key].get("builtin")
        menu(
            self.more,
            [
                ("新建空白词库", self.create_library),
                ("导出当前词库", self.export_library),
                ("另存为自定义副本", self.duplicate),
                None,
                ("重命名", lambda: self.create_library(True), editable),
                ("删除自定义词库", self.delete_library, editable),
            ],
        )

    def duplicate(self):
        lib = self.libraries[self.key]
        key, _ = vocab.commit(lib["name"] + " · 副本", lib["terms"])
        self.refresh(key)

    def create_library(self, rename=False):
        d = Dialog(self, "重命名" if rename else "新建空白词库", 480, 290)
        lib = self.libraries[self.key]
        name = entry("术语库名称", lib["name"] if rename else "")
        d.layout_box.addLayout(field("名称", name))
        d.actions()
        if d.exec() and name.text().strip():
            if rename:
                key = self.key
                vocab.update({key: {**lib, "name": name.text().strip()}}, "重命名")
            else:
                key, _ = vocab.commit(name.text(), [])
            self.refresh(key)

    def delete_term(self):
        lib = self.libraries[self.key]
        idx, val = self.selected()
        if lib.get("builtin") or idx is None:
            return
        if ask(self, "删除所选词条？", val["source"] + " → " + val["target"], "删除"):
            terms = list(lib["terms"])
            terms.pop(idx)
            vocab.update({self.key: {**lib, "terms": terms}}, "删除词条")
            self.refresh()

    def delete_library(self):
        lib = self.libraries[self.key]
        if not lib.get("builtin") and ask(
            self, "删除当前自定义词库？", lib["name"] + " 将不再参与新任务，历史译稿保留原术语快照。", "删除"
        ):
            vocab.update({self.key: None}, "删除词库")
            self.refresh()

    def rollback(self):
        try:
            action = vocab.undo()
            self.refresh()
            self.host.toast("已撤销" + action)
        except ValueError as exc:
            warn(self, exc)

    def import_library(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入术语文件", "", FILTER)
        if not path:
            return
        wizard = ImportWizard(self, path)
        if wizard.exec():
            self.search.clear()
            self.query.clear()
            self.refresh(wizard.done_key)
            self.host.toast(
                f"词库已更新，处理 {wizard.stats['added']} 条，跳过 {wizard.stats['duplicates']} 条重复内容。"
            )

    def export_library(self):
        lib = self.libraries[self.key]
        path, kind = QFileDialog.getSaveFileName(self, "导出当前术语库", lib["name"], OUT)
        if path:
            if not Path(path).suffix:
                path += "." + next((k for k in FORMATS if "*." + k in kind), "csv")
            try:
                export(path, lib["terms"])
            except Exception as exc:
                warn(self, str(exc))
                return
            self.host.toast("已导出到 " + path)
