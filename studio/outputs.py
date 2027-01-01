"""Preview editions and copy verified products as a single, non-overwriting set."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QFileDialog, QListWidget, QPlainTextEdit

from . import store
from .delivery import copy_set
from .layout import DUALS, LAYOUTS
from .ui import Combo, Dialog, Elided, ask, button, entry, field, ib, label, line, role, row, warn
from .viewer import Reader
from .visibility import summary


def save_progress(parent, host, uid, *, pause=False, destination=None, **options):
    dest = destination or host.prefs.get("output")
    if not dest or not Path(dest).is_dir():
        dest = QFileDialog.getExistingDirectory(parent, "保存当前进度", str(Path.home() / "Documents"))
    if not dest:
        return False
    try:
        host.queue.snapshot(
            dict(op="snapshot", source_job=uid, save_to=str(Path(dest).resolve()), **options), pause=pause
        )
    except (OSError, ValueError) as exc:
        warn(parent, exc)
        return False
    host.toast("正在暂停并另存，之后可以继续翻译。" if pause else "正在另存已保存的进度，不会重新翻译。")
    return True


class DirectExport(Dialog):
    """Create a separately labelled, unreviewed edition from the latest saved revision."""

    def __init__(self, parent, host, uid):
        super().__init__(parent, "跳过校对，直接导出", 612, 612)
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
        self.continuation = QCheckBox("优先保留易读字号，拥挤段落另排续页")
        self.continuation.setChecked(prefs.get("continuation", True))
        self.continuation.setVisible(self.mode.value() == "smart")
        self.mode.currentIndexChanged.connect(
            lambda: self.continuation.setVisible(self.mode.value() == "smart")
        )
        lay.addWidget(self.continuation)
        self.candidates = QCheckBox("采用待确认的机器译文")
        self.candidates.setChecked(True)
        lay.addWidget(self.candidates)
        self.always = QCheckBox("总是跳过校对，直接采用机器译文")
        self.always.setChecked(host.prefs.get("always_use_machine") is True)
        self.always.toggled.connect(lambda yes: self.candidates.setChecked(True) if yes else None)
        lay.addWidget(self.always)
        lay.addWidget(
            label(
                "优先保留人工修订。机器候选可能有数值、公式或单位错误，疑点见校对清单。",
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
        self.ok.setEnabled(not value["readonly"])
        if not value["revision"]:
            self.ok.setText("另存未翻译原件")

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
            value = store.job(self.uid)
            if value["readonly"]:
                raise ValueError("只读任务不可重排。")
            if not value["revision"] or self.host.queue.busy(self.uid) or value["done"] < value["total"]:
                if not save_progress(
                    self,
                    self.host,
                    self.uid,
                    destination=dest,
                    mode=self.mode.value(),
                    dual=self.pair.value(),
                    continuation=self.continuation.isChecked(),
                ):
                    return
                self.remember_choice()
                self.accept()
                return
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
                    remember_review=self.always.isChecked(),
                    save_to=str(Path(dest).resolve()),
                )
            )
            self.remember_choice()
        except (ValueError, OSError) as exc:
            warn(self, exc)
            return
        self.accept()

    def remember_choice(self):
        self.host.prefs["always_use_machine"] = self.always.isChecked()
        self.host.persist()


def gap_locations(manifest):
    """Combine source, translation and readback issues, preserving both file destinations."""
    grouped = {}

    def collect(item, kind):
        key = (item["page"], item.get("block") or tuple(item.get("rect") or ()))
        record = grouped.setdefault(
            key, dict(page=item["page"], block=item.get("block"), reasons=[], targets={})
        )
        reason = kind + " · " + item["reason"]
        if reason not in record["reasons"]:
            record["reasons"].append(reason)

    for issue in manifest.get("missing_items", ()):
        collect(issue, "翻译")
    for issue in (manifest.get("inventory") or {}).get("unclassified", ()):
        collect(issue, "来源")
    for fmt, out in manifest["outputs"].items():
        for issue in (out.get("coverage") or {}).get("details", ()):
            collect(issue, "单语" if fmt == "mono" else "双语")
    displayed = {
        v["block"]: v.get("translation", "") for v in (manifest.get("inventory") or {}).get("items", ())
    }
    for issue in grouped.values():
        issue["translation"] = displayed.get(issue["block"], "")
        for fmt, out in manifest["outputs"].items():
            spans = out.get("locations", {}).get(issue["block"], ())
            first = next((s["page"] for s in spans if s["method"] != "anchor"), None)
            if first is None and issue["page"] - 1 in out["origins"]:
                first = out["origins"].index(issue["page"] - 1)
            issue["targets"][fmt] = first
    return sorted(grouped.values(), key=lambda item: item["page"])


class GapList(Dialog):
    """Review an edition without silently switching to a newer draft or a different engine."""

    def __init__(self, edition):
        super().__init__(edition, "缺项和位置", 760, 660)
        self.edition = edition
        self.items = gap_locations(edition.manifest)
        latest = edition.newest and not edition.value["readonly"]
        self.rows = {}
        self.retry_pages = {}
        if latest:
            self.rows = {b["id"]: b for b in store.record(edition.uid)["blocks"]}
            self.retry_pages = store.missing_pages(edition.uid)
        lay = self.layout_box
        lay.addWidget(
            label(
                f"共 {len(self.items)} 项，按原页排列。选择一项查看原文、候选和两份成品位置。"
                if latest
                else "历史版本只读，显示本次保存的缺项和页面位置。",
                "sub",
                True,
            )
        )
        self.list = QListWidget()
        self.list.setAccessibleName("按原页排列的缺项")
        self.list.setMinimumHeight(160)
        self.list.addItems([f"原第 {i['page']} 页   ·   " + i["reasons"][0] for i in self.items])
        lay.addWidget(self.list)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setAccessibleName("缺项原因、原文及当前机器译文")
        self.detail.setMinimumHeight(150)
        lay.addWidget(self.detail)
        self.mono = button("定位单语版", lambda: self.locate("mono"))
        self.dual = button("定位双语版", lambda: self.locate("dual"))
        self.origin = button("查看原页", lambda: self.locate("original"))
        lay.addLayout(row(self.origin, self.mono, self.dual))
        self.retry = button("仅补译本页缺项", self.translate, "flat", "retry")
        self.actions("定位校对" if latest else "关闭", self.open_editor, self.retry, "返回")
        self.retry.setVisible(latest)
        self.list.currentRowChanged.connect(self.select)
        self.list.itemDoubleClicked.connect(lambda *_: self.open_editor())
        if self.items:
            self.list.setCurrentRow(0)

    def select(self, n):
        if n < 0:
            return
        item = self.items[n]
        p = item["page"]
        b = self.rows.get(item["block"], {})
        reasons = {}
        for text in item["reasons"]:
            area, _, description = text.partition(" · ")
            reasons.setdefault(description, []).append(area)
        info = ["、".join(areas) + " · " + description for description, areas in reasons.items()]
        if b:
            info.extend(
                [
                    "",
                    "原文　" + b["src"],
                ]
            )
        if item["translation"]:
            info.append("本次排入　" + item["translation"])
        elif b:
            info.append("现有译文　" + (b.get("text") if b.get("text") and b["text"] != b["src"] else "待译"))
        if b.get("pending") and b["pending"] != item["translation"]:
            info.append("待核候选　" + b["pending"])
        self.detail.setPlainText("\n".join(info))
        self.origin.setEnabled(store.original(self.edition.uid).is_file())
        for fmt, widget, name in (("mono", self.mono, "单语"), ("dual", self.dual, "双语")):
            target = item["targets"].get(fmt)
            widget.setEnabled(target is not None)
            widget.setText(f"{name}第 {target + 1} 页" if target is not None else name + "未定位")
        count = self.retry_pages.get(p - 1, 0)
        self.retry.setEnabled(bool(count) and not self.edition.host.queue.busy(self.edition.uid))
        self.retry.setText(f"补译第 {p} 页的 {count} 项" if count else "本页无需重译")

    def locate(self, fmt):
        item = self.items[self.list.currentRow()]
        if fmt == "original":
            Reader(
                self,
                store.original(self.edition.uid),
                "原文",
                item["page"] - 1,
                self.edition.value["page_count"],
            ).exec()
        else:
            out = self.edition.manifest["outputs"][fmt]
            Reader(
                self,
                self.edition.folder / (fmt + ".pdf"),
                "单语译文" if fmt == "mono" else "双语对照",
                item["targets"][fmt],
                len(out["origins"]),
            ).exec()

    def open_editor(self):
        edition = self.edition
        if not self.rows:
            self.accept()
            return
        item = self.items[self.list.currentRow()]
        self.accept()
        edition.accept()
        edition.host.review_job(edition.uid)
        editor = edition.host.get_page("review")
        if editor.uid == edition.uid:
            editor.filter.choose("all")
            if item["block"] in editor.blocks:
                editor.pick(item["block"])
            else:
                editor.jump(item["page"])

    def translate(self):
        edition = self.edition
        number = self.items[self.list.currentRow()]["page"] - 1
        job = store.job(edition.uid)
        if (
            job["revision"] != edition.manifest["revision"]
            or edition.host.queue.busy(edition.uid)
            or number not in self.retry_pages
        ):
            warn(self, ValueError("任务或缺项已变化，请返回任务队列刷新。"))
            return
        # Reuse the normal online confirmation, privacy and quota checks.
        history = edition.host.get_page("history")
        try:
            history.enqueue_translation(job, {number}, missing=True)
        except ValueError as exc:
            warn(self, exc)
            return
        if edition.host.queue.busy(edition.uid):
            self.accept()
            edition.accept()
            edition.host.show_task(edition.uid)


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
        self.gaps = button("缺项和位置", lambda: GapList(self).exec(), "flat")
        lay.addLayout(row(self.direct, None, self.gaps))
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
        self.continuation = QCheckBox("优先保留易读字号，拥挤段落另排续页")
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
        self.gaps.setVisible(
            bool(
                m
                and (
                    m.get("missing_items")
                    or (m.get("inventory") or {}).get("unclassified")
                    or any((v.get("coverage") or {}).get("details") for v in m["outputs"].values())
                )
            )
        )
        self.direct.setVisible(
            bool(
                self.value["revision"]
                and not self.value["readonly"]
                and (
                    not m or m["draft"] or m.get("review_skipped") or m["revision"] != self.value["revision"]
                )
            )
        )
        if m:
            self.newest = m["revision"] == self.value["revision"]
            om, od = m["outputs"]["mono"], m["outputs"]["dual"]
            msg = f"单语 {len(om['origins'])} 页  ·  双语 {len(od['origins'])} 页"
            if m.get("missing"):
                msg += f"  ·  {len(m['missing'])} 段未译"
            if unknown := (m.get("inventory") or {}).get("unclassified"):
                msg += f"  ·  {len(unknown)} 处来源待核实"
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
                "fixed": "双语优先原页对照，溢出的译文和图表标签另排续页。",
            }[self.pair.value()]
            if reading
            else "正文续页可返回原段，双语版左侧重复对应原页。"
            if self.mode.value() == "smart" and self.continuation.isChecked()
            else "放不下的译文另排续页。重新试排只读取当前译稿，不发起翻译请求。"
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
        if (
            m["draft"]
            and not m.get("review_skipped")
            and not ask(
                self,
                "仅保存待校对草稿？",
                "仍有待核查项，已用的候选译文和风险列在清单中。文件名将标记待校对。",
                "保存草稿",
            )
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
