"""Preview editions and copy verified products as a single, non-overwriting set."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QFileDialog

from . import store
from .delivery import copy_set
from .layout import DUALS, LAYOUTS
from .ui import Combo, Dialog, Elided, ask, button, entry, field, ib, label, line, role, row, warn
from .viewer import Reader
from .visibility import summary


class DirectExport(Dialog):
    """Create a separately labelled, unreviewed edition from the latest saved revision."""

    def __init__(self, parent, host, uid):
        super().__init__(parent, "跳过校对，直接导出", 612, 545)
        self.host = host
        self.uid = uid
        value = store.job(uid)
        prefs = value["settings"]
        lay = self.layout_box
        lay.addWidget(Elided(value["name"], "title"))
        lay.addWidget(
            label(
                f"当前修订 {value['revision']}   ·   {value['pending']} 段待核查。仅在本机排版，不会重新翻译。",
                "sub",
                True,
            )
        )
        self.mode = Combo(LAYOUTS, prefs.get("mode", "smart"))
        self.pair = Combo(DUALS, prefs.get("dual", "repeat"))
        self.pair.setEnabled(self.mode.value() == "reading")
        self.mode.currentIndexChanged.connect(lambda: self.pair.setEnabled(self.mode.value() == "reading"))
        lay.addLayout(row(field("排版方式", self.mode), field("双语方式", self.pair)))
        self.continuation = QCheckBox("正文放不下时另排续页，双语版左侧重复原页")
        self.continuation.setChecked(prefs.get("continuation", True))
        self.continuation.setVisible(self.mode.value() == "smart")
        self.mode.currentIndexChanged.connect(
            lambda: self.continuation.setVisible(self.mode.value() == "smart")
        )
        lay.addWidget(self.continuation)
        self.candidates = QCheckBox("采用待确认的机器译文")
        lay.addWidget(self.candidates)
        lay.addWidget(
            label(
                "默认保留原文或当前译文。勾选后，数字、公式或单位可能与原文不同。人工确认过的段落保持不变。",
                "warning",
                True,
            )
        )
        self.path = entry("选择成品保存目录", host.prefs.get("output", "") or str(Path.home() / "Documents"))
        lay.addLayout(row((self.path, 1), ib("folder", "选择保存目录", self.browse)))
        lay.addWidget(
            label(
                "单语和双语 PDF 文件名将标注“未校对”。待核查项保存在清单中，之后仍可进入校对。", "sub", True
            )
        )
        self.actions("直接保存两份 PDF", self.submit)
        self.ok.setEnabled(
            value["revision"] > 0 and value["done"] == value["total"] and not value["readonly"]
        )

    def browse(self):
        path = QFileDialog.getExistingDirectory(self, "选择保存目录", self.path.text())
        if path:
            self.path.setText(path)

    def submit(self):
        dest = self.path.text().strip()
        if not dest or not Path(dest).is_dir():
            warn(self, "请先选择现有的保存目录。")
            return
        try:
            self.host.toast("正在本机生成未校对的单语和双语 PDF。")
            self.host.queue.append(
                dict(
                    op="export",
                    job=self.uid,
                    mode=self.mode.value(),
                    dual=self.pair.value(),
                    continuation=self.continuation.isChecked(),
                    skip_review=True,
                    use_candidates=self.candidates.isChecked(),
                    save_to=str(Path(dest).resolve()),
                )
            )
        except (ValueError, OSError) as exc:
            warn(self, exc)
            return
        self.accept()


class Editions(Dialog):
    def __init__(self, parent, host, uid):
        super().__init__(parent, "预览与导出", 665, 690)
        self.host = host
        self.uid = uid
        self.value = store.job(uid)
        self.rows = store.editions(uid)
        self.newest = True
        lay = self.layout_box
        lay.addWidget(Elided(self.value["name"], "title"))
        self.version = Combo(
            {
                v["name"]: f"修订 {v['rev']}  ·  {LAYOUTS[v['mode']]}  ·  "
                + dt.datetime.fromtimestamp(v["stamp"]).strftime("%m-%d %H:%M")
                + ("  ·  待校对" if v["draft"] else "")
                for v in self.rows
            }
        )
        self.version.currentIndexChanged.connect(self.select)
        lay.addLayout(field("已生成的版本", self.version))
        self.info = label("", "sub", True)
        lay.addWidget(self.info)
        self.direct = button("跳过校对，导出最新修订", self.skip_review, "link", "download")
        lay.addWidget(self.direct)
        self.mono = button("查看单语 PDF", lambda: self.view("mono"), "", "new")
        self.dual = button("查看双语 PDF", lambda: self.view("dual"), "", "pages")
        lay.addLayout(row(self.mono, self.dual))
        lay.addWidget(line())
        self.mode = Combo(LAYOUTS, self.value["settings"].get("mode", "smart"))
        self.pair = Combo(DUALS, self.value["settings"].get("dual", "repeat"))
        self.pair.setEnabled(self.mode.value() == "reading")
        self.mode.currentIndexChanged.connect(self.change)
        self.pair.currentIndexChanged.connect(self.change)
        lay.addLayout(row(field("当前修订的排版", self.mode), field("双语方式", self.pair)))
        self.continuation = QCheckBox("放不下的正文另排续页")
        self.continuation.setChecked(self.value["settings"].get("continuation", True))
        self.continuation.toggled.connect(self.change)
        lay.addWidget(self.continuation)
        self.explain = label("", "sub", True)
        lay.addWidget(self.explain)
        self.path = entry("选择成品保存目录", host.prefs.get("output", "") or str(Path.home() / "Documents"))
        lay.addLayout(row((self.path, 1), ib("folder", "选择保存目录", self.browse)))
        lay.addWidget(
            label("在目标位置新建独立文件夹，保留同名旧版。清单包含待核查项和文件校验值。", "sub", True)
        )
        self.export = button("重新试排", self.rebuild, "flat", "retry")
        self.actions("保存两份 PDF", self.submit, self.export, "返回")
        self.select()

    def select(self):
        self.folder, self.manifest = store.products(self.uid, self.version.value())
        m = self.manifest
        self.mono.setEnabled(bool(m))
        self.dual.setEnabled(bool(m))
        self.ok.setEnabled(bool(m))
        self.direct.setVisible(
            bool(
                self.value["revision"]
                and self.value["done"] == self.value["total"]
                and (
                    not m or m["draft"] or m.get("review_skipped") or m["revision"] != self.value["revision"]
                )
            )
        )
        if m:
            self.newest = m["revision"] == self.value["revision"]
            om, od = m["outputs"]["mono"], m["outputs"]["dual"]
            msg = f"单语 {len(om['origins'])} 页  ·  双语 {len(od['origins'])} 页"
            if m.get("review_skipped"):
                msg += (
                    f"  ·  未校对，{len(m['unresolved'])} 段待核查，已采用 {len(m['candidates_used'])} 条候选"
                )
            elif m["draft"]:
                msg += f"  ·  {len(m['unresolved'])} 段待核查，{len(m['warnings'])} 项版面提示"
            if m.get("overflow_blocks"):
                msg += f"  ·  {len(m['overflow_blocks'])} 段已另排续页"
            if om.get("coverage"):
                msg += "\n" + summary(om["coverage"])
                if od.get("coverage") != om["coverage"]:
                    msg += "\n双语版 · " + summary(od["coverage"])
            else:
                msg += "\n此版本未检查译文是否在页面上可见。可重新试排检查。"
            if not self.newest:
                msg += f"\n当前已到修订 {self.value['revision']}。此版本不包含后续修改。"
            self.info.setText(msg)
            role(
                self.info, "warning" if m["draft"] or m.get("review_skipped") or not self.newest else "ready"
            )
            self.mode.choose(m["mode"])
            self.pair.choose(m["dual_mode"])
            if m["mode"] == "smart":
                self.continuation.setChecked(m.get("continuation", False))
            self.ok.setText(
                "保存未校对 PDF"
                if m.get("review_skipped")
                else "保存两份草稿"
                if m["draft"]
                else "保存两份 PDF"
            )
        else:
            self.info.setText("尚无试排结果，可从当前译稿重新试排。")
        self.change()

    def skip_review(self):
        if DirectExport(self, self.host, self.uid).exec():
            self.accept()

    def change(self, *_):
        reading = self.mode.value() == "reading"
        self.pair.setEnabled(reading)
        self.continuation.setVisible(self.mode.value() == "smart")
        self.explain.setText(
            {
                "repeat": "译文增页时，在每张双语续页左边重复对应原页。",
                "paragraph": "逐段对齐原译文，两侧根据较长一侧同步换页。",
                "fixed": "单语文件可增页，双语保持每张原页对应一张译页。",
            }[self.pair.value()]
            if reading
            else "正文续页可返回原段，双语版左侧重复对应原页。"
            if self.mode.value() == "smart" and self.continuation.isChecked()
            else "与原文逐页对应。重新试排只读取当前译稿，不发起翻译请求。"
        )
        m = self.manifest
        if m:
            self.ok.setEnabled(
                m["mode"] == self.mode.value()
                and (not reading or m["dual_mode"] == self.pair.value())
                and (m["mode"] != "smart" or m.get("continuation", False) == self.continuation.isChecked())
            )

    def view(self, key):
        info = self.manifest["outputs"][key]
        Reader(
            self,
            self.folder / (key + ".pdf"),
            "单语译文" if key == "mono" else "双语对照",
            count=len(info["origins"]),
        ).exec()

    def browse(self):
        path = QFileDialog.getExistingDirectory(self, "选择保存目录", self.path.text())
        if path:
            self.path.setText(path)

    def rebuild(self):
        try:
            self.host.queue.append(
                dict(
                    op="export",
                    job=self.uid,
                    mode=self.mode.value(),
                    dual=self.pair.value(),
                    continuation=self.continuation.isChecked(),
                )
            )
        except ValueError as e:
            warn(self, e)
            return
        self.host.toast("正在从已保存的修订重新试排。")
        self.accept()

    def submit(self):
        m = self.manifest
        if not m:
            return
        if not self.newest and not ask(
            self, "保存旧修订？", "所选版本未包含最新的编辑。要取得最新内容，请先重新试排。", "保存旧修订"
        ):
            return
        if m["draft"] and not ask(
            self,
            "仅保存待校对草稿？",
            "仍有待核查项，未确认的候选值不会自动写入。文件名将标记待校对。",
            "保存草稿",
        ):
            return
        try:
            path = copy_set(self.value, self.folder, m, self.path.text())
            self.host.prefs["output"] = str(path.parent)
            self.host.persist()
            self.host.toast("已保存至 " + str(path))
            self.accept()
        except (ValueError, OSError) as exc:
            warn(self, exc)
