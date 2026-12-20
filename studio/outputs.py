"""Preview editions and copy verified products as a single, non-overwriting set."""

from __future__ import annotations

import datetime as dt
import shutil
import uuid
from pathlib import Path

from PySide6.QtWidgets import QFileDialog

from . import store
from .layout import DUALS, LAYOUTS
from .paths import digest, save
from .ui import Combo, Dialog, Elided, ask, button, entry, field, ib, label, line, role, row, warn
from .viewer import Reader


def copy_set(job, folder, manifest, destination, bundle=("mono", "dual")):
    root = Path(destination)
    if not root.is_dir():
        raise ValueError("请选择现有的保存目录。")
    name = Path(job["name"]).stem[:85]
    version = f"r{manifest['revision']}"
    tag = " · 待校对" if manifest["draft"] else ""
    stem = f"{name} · {version}{tag}"
    tmp = root / (".pts-" + uuid.uuid4().hex)
    tmp.mkdir()
    try:
        for key in bundle:
            source = folder / (key + ".pdf")
            out = tmp / (name + (" · 单语" if key == "mono" else " · 双语") + tag + ".pdf")
            shutil.copyfile(source, out)
            if digest(out) != manifest["outputs"][key]["sha256"]:
                raise ValueError("成品校验失败，请重新试排。")
        report = {
            "revision": manifest["revision"],
            "draft": manifest["draft"],
            "layout": LAYOUTS[manifest["mode"]],
            "dual": DUALS[manifest["dual_mode"]],
            "checks": manifest["warnings"],
            "open_blocks": manifest["unresolved"],
            "source_sha256": manifest["source"],
            "files": {k: manifest["outputs"][k]["sha256"] for k in bundle},
        }
        save(tmp / "校对清单.json", report)
        final = root / stem
        n = 1
        while final.exists():
            n += 1
            final = root / f"{stem} ({n})"
        tmp.rename(final)
        return final
    finally:
        if tmp.is_dir():
            shutil.rmtree(tmp, ignore_errors=True)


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
        if m:
            self.newest = m["revision"] == self.value["revision"]
            om, od = m["outputs"]["mono"], m["outputs"]["dual"]
            msg = f"单语 {len(om['origins'])} 页  ·  双语 {len(od['origins'])} 页"
            if m["draft"]:
                msg += f"  ·  {len(m['unresolved'])} 段待核查，{len(m['warnings'])} 项版面提示"
            if not self.newest:
                msg += f"\n当前已到修订 {self.value['revision']}。此版本不包含后续修改。"
            self.info.setText(msg)
            role(self.info, "warning" if m["draft"] or not self.newest else "ready")
            self.mode.choose(m["mode"])
            self.pair.choose(m["dual_mode"])
            self.ok.setText("保存两份草稿" if m["draft"] else "保存两份 PDF")
        else:
            self.info.setText("尚无试排结果，可从当前译稿重新试排。")
        self.change()

    def change(self, *_):
        reading = self.mode.value() == "reading"
        self.pair.setEnabled(reading)
        self.explain.setText(
            {
                "repeat": "译文增页时，在每张双语续页左边重复对应原页。",
                "paragraph": "逐段对齐原译文，两侧根据较长一侧同步换页。",
                "fixed": "单语文件可增页，双语保持每张原页对应一张译页。",
            }[self.pair.value()]
            if reading
            else "与原文逐页对应。重新试排只读取当前译稿，不发起翻译请求。"
        )
        m = self.manifest
        if m:
            self.ok.setEnabled(
                m["mode"] == self.mode.value() and (not reading or m["dual_mode"] == self.pair.value())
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
                dict(op="export", job=self.uid, mode=self.mode.value(), dual=self.pair.value())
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
