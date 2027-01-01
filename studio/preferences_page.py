"""Per-user desktop preferences and explicit v1 migration."""

from __future__ import annotations

import json

from PySide6.QtWidgets import QCheckBox, QFileDialog, QPlainTextEdit, QWidget

from . import VERSION, migration, performance, settings
from .paths import HOME, PRIVATE, save
from .ui import (
    Combo,
    Dialog,
    Elided,
    ask,
    box,
    button,
    entry,
    field,
    frame,
    ib,
    label,
    line,
    row,
    scroll,
    warn,
)


class MigrateDialog(Dialog):
    def __init__(self, parent, host):
        super().__init__(parent, "从 v1 迁移", 670, 630)
        self.host = host
        found = migration.suggest()
        self.folder = entry("选择包含 config.json、glossary 或 out 的旧版目录", str(found) if found else "")
        self.layout_box.addLayout(row((self.folder, 1), ib("folder", "选择旧版文件夹", self.browse)))
        self.layout_box.addWidget(
            label("只读取旧目录，已安装的 v2 资源保持独立。旧版运行中的临时任务无法恢复。", "sub", True)
        )
        self.note = label("", "sub", True)
        self.layout_box.addWidget(self.note)
        self.checks = {}
        for key, name in (
            ("settings", "导入语言和 API 设置"),
            ("secret", "将旧密钥复制到 Windows 凭据管理器"),
            ("terms", "导入自定义词表，跳过完全相同的词库"),
            ("history", "复制旧 PDF 成品，作为只读历史"),
        ):
            cb = QCheckBox(name)
            self.layout_box.addWidget(cb)
            self.checks[key] = cb
        self.layout_box.addWidget(
            label("勾选密钥才会迁移凭据。现有同地址凭据优先，原目录中的配置不会被删除。", "warning", True)
        )
        self.layout_box.addStretch()
        self.actions("开始迁移", self.submit)
        self.folder.editingFinished.connect(self.preview)
        self.preview()

    def preview(self):
        try:
            if not self.folder.text():
                raise ValueError("请先选择旧版目录。")
            cfg, terms, pdfs = migration.inspect(self.folder.text())
            self.note.setText(
                f"配置文件 {int(bool(cfg))} 个   ·   CSV 词库 {len(terms)} 张   ·   PDF 成品 {len(pdfs)} 份"
            )
            for key, cb in self.checks.items():
                cb.setEnabled(bool(terms if key == "terms" else pdfs if key == "history" else cfg))
            self.ok.setEnabled(bool(cfg or terms or pdfs))
        except (OSError, ValueError) as e:
            self.note.setText(str(e))
            self.ok.setEnabled(False)

    def browse(self):
        folder = QFileDialog.getExistingDirectory(self, "旧版工作目录", self.folder.text())
        if folder:
            self.folder.setText(folder)
            self.preview()

    def submit(self):
        flags = {key: w.isEnabled() and w.isChecked() for key, w in self.checks.items()}
        if not any(flags.values()):
            warn(self, "请至少选择一个迁移项目。")
            return
        if self.host.queue.active:
            warn(self, "迁移需要独占任务库，请先等正在运行的任务结束。")
            return
        self.host.queue.append(dict(op="migration", root=self.folder.text(), **flags))
        self.accept()


class Preferences(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.p = host.prefs
        outer = box(self, pad=0)
        body = QWidget()
        lay = box(body, pad=(27, 24, 27, 25), gap=15)
        lay.addWidget(label("偏好设置", "h1"))
        resources, rl = frame(pad=20, gap=10)
        self.resource_note = label("", "sub", True)
        mode = Combo(performance.MODES, self.p["performance"], "资源占用")
        mode.setMinimumWidth(205)
        self.options = {"performance": mode}
        self.option_labels = {}
        rl.addLayout(row(label("资源占用", "h2"), None, mode))
        rl.addWidget(self.resource_note)
        rl.addWidget(
            label("新任务和继续时生效。按 Ctrl+Shift+P 暂停翻译。外部服务需单独限制资源占用。", "sub", True)
        )
        lay.addWidget(resources)
        skin, sl = frame(pad=20, gap=10)
        sl.addWidget(label("外观与阅读", "h2"))
        self.theme = Combo(
            {"system": "跟随系统", "light": "米白纸本", "dark": "深褐夜读", "contrast": "高对比度"},
            self.p["theme"],
        )
        self.scale = Combo({90: "90%", 100: "100%", 110: "110%", 125: "125%"}, self.p["scale"])
        sl.addLayout(row(field("界面主题", self.theme), field("文字大小", self.scale)))
        self.reduce = QCheckBox("减少动效")
        self.reduce.setChecked(not self.p["motion"])
        sl.addWidget(self.reduce)
        sl.addWidget(
            label("主题只改变操作界面。PDF 页面、图表、原有标记和导出文件保留原始颜色。", "sub", True)
        )
        lay.addWidget(skin)
        translation, tl = frame(pad=20, gap=10)
        tl.addWidget(label("翻译与校对", "h2"))
        self.fix = QCheckBox("对普通漏译尝试补译，自动统一明确术语")
        self.fix.setChecked(self.p["auto_fix"])
        tl.addWidget(self.fix)
        self.always = QCheckBox("总是跳过校对，直接采用机器译文")
        self.always.setChecked(self.p.get("always_use_machine") is True)
        tl.addWidget(self.always)
        tl.addWidget(
            label("新任务自动另存两份 PDF。保留人工修订，机器候选和未译内容在清单中标明。", "sub", True)
        )
        tl.addWidget(label("保护科学数据始终开启。涉及数值、公式和单位的变更都需要确认。", "sub", True))
        self.qps = Combo(range(1, 13), self.p["qps"])
        self.qps.setAccessibleName("每秒请求上限")
        self.qps.setFixedWidth(106)
        tl.addLayout(row(label("服务每秒请求上限", "smalltitle"), None, self.qps))
        self.mirror = QCheckBox("下载模型时优先使用 hf-mirror.com")
        self.mirror.setChecked(self.p["mirror"])
        tl.addWidget(self.mirror)
        self.local_only = QCheckBox("只允许本机翻译")
        self.local_only.setChecked(self.p["local_only"])
        tl.addWidget(self.local_only)
        tl.addWidget(
            label("限制新建、继续、重译和试译使用的翻译服务。仍可手动下载模型和查询服务列表。", "sub", True)
        )
        from PySide6.QtWidgets import QSpinBox

        self.strict = QCheckBox("严格离线 · 禁用外部 API、本机外部服务及所有在线下载和更新")
        self.strict.setChecked(self.p["strict_offline"])
        self.strict.setDisabled(PRIVATE)
        self.local_only.setDisabled(PRIVATE)
        self.limit = QSpinBox()
        self.limit.setRange(0, 1000000)
        self.limit.setSpecialValueText("不限制")
        self.limit.setValue(self.p["call_limit"])
        self.limit.setAccessibleName("新任务 API 请求总上限")
        tl.addWidget(self.strict)
        tl.addLayout(row(label("每份文档的 API 请求总上限（含重试）", "smalltitle"), None, self.limit))
        tl.addWidget(
            label("触及上限时自动暂停，可在任务菜单增加额度。服务未提供账单时费用未知。", "sub", True)
        )
        self.strict.toggled.connect(self.save)
        self.limit.valueChanged.connect(self.save)
        for name, title, items in [
            (
                "gpu_index",
                "显卡编号",
                {-1: "自动选择单张显卡", 0: "设备 0", 1: "设备 1", 2: "设备 2", 3: "设备 3"},
            ),
            ("cpu_fallback", "显卡不可用时", {False: "停止并提示", True: "使用本机 CPU"}),
            (
                "gpu_layers",
                "GPU 卸载层数",
                {99: "尽可能全部", 32: "32 层", 16: "16 层", 8: "8 层", 0: "0 层"},
            ),
            ("context_size", "每路上下文", {4096: "4096", 8192: "8192", 16384: "16384"}),
            ("kv_type", "KV 缓存", {"f16": "F16", "q8_0": "Q8_0"}),
            ("parallel", "本地并发段数", {1: "1", 2: "2", 4: "4"}),
            (
                "review_engine",
                "高风险段本地复核",
                {"": "关闭", "hy-7": "HY-MT 1.5 7B", "hy-3-7": "Hy-MT3 7B"},
            ),
            ("tm_scope", "人工确认记忆优先", {"document": "仅本文", "global": "跨文献匹配", "off": "关闭"}),
        ]:
            control = Combo(items, self.p[name], title)
            self.options[name] = control
            control.setMinimumWidth(205)
            self.option_labels[name] = label(title, "smalltitle")
            self.option_labels[name].setBuddy(control)
            tl.addLayout(row(self.option_labels[name], None, control))
            control.currentIndexChanged.connect(self.save)
        mode.currentIndexChanged.connect(self.save)
        self.resource_state()
        tl.addWidget(
            label("并发和较长上下文将增加显存使用。启用复核需安装所选模型，仅生成本地对照意见。", "sub", True)
        )
        tl.addWidget(
            label(
                "明确源语后，复用同领域、同上下文且通过核查的人工确认段。导入、模糊或冲突项只建议。",
                "sub",
                True,
            )
        )
        lay.addWidget(translation)
        files, fl = frame(pad=20, gap=10)
        fl.addWidget(label("文件与迁移", "h2"))
        self.output = Elided(self.p.get("output") or "保存时选择目标位置", "sub")
        fl.addLayout(row((self.output, 1), button("选择保存目录", self.choose_output, "flat", "folder")))
        fl.addLayout(
            row(
                (Elided(str(HOME), "sub"), 1),
                button("打开工作目录", lambda: host.open_dir(HOME), "flat", "external"),
            )
        )
        fl.addWidget(line())
        self.import_btn = button("从 v1 迁移", self.migrate, "", "upload")
        self.import_btn.setDisabled(PRIVATE)
        if not PRIVATE:
            fl.addLayout(
                row(
                    (label("临时窗口可读取已安装的模型。退出时清除临时译稿和缓存。", "sub", True), 1),
                    button("临时离线窗口", self.private_window, "flat"),
                )
            )
        fl.addLayout(
            row((label("可分别导入设置、密钥、自定义词库与原有 PDF 成品。", "sub", True), 1), self.import_btn)
        )
        fl.addWidget(line())
        if not PRIVATE:
            self.resource_cache = Elided(self.p.get("resource_cache") or "使用工作目录", "sub")
            fl.addLayout(
                row(
                    (label("模型下载缓存", "smalltitle"), 0),
                    (self.resource_cache, 1),
                    button("选择目录", self.choose_cache, "flat", "folder"),
                    button("恢复默认", lambda: self.choose_cache(reset=True), "flat"),
                )
            )
            fl.addWidget(
                label("新下载使用所选目录下的专用文件夹。切换目录会保留已有分片和已安装模型。", "sub", True)
            )
            fl.addWidget(line())
        self.cache = Combo(
            {128: "128 MB", 256: "256 MB", 512: "512 MB", 1024: "1 GB", 2048: "2 GB"},
            self.p["cache_mb"],
            "预览缓存上限",
        )
        self.cache.setMaximumWidth(120)
        fl.addLayout(
            row(
                (label("预览缓存上限", "smalltitle", True), 1),
                self.cache,
                button("清理预览", self.trim, "flat"),
            )
        )
        fl.addWidget(label("只清理可重新生成的预览图。原件、译稿、下载分片和引擎都会保留。", "sub", True))
        fl.addWidget(line())
        fl.addLayout(
            row(
                (label("备份已保存的任务、修订、成品和词库。备份包含文件路径和文档内容。", "sub", True), 1),
                button("备份工作区", self.backup, "", "folder"),
            )
        )
        fl.addLayout(
            row(
                (label("诊断摘要只含版本、内置组件状态和错误类型统计，可先预览后保存。", "sub", True), 1),
                button("诊断摘要", self.diagnostic, "flat"),
            )
        )
        lay.addWidget(files)
        from .update_page import panel

        updates = panel(self)
        updates.setVisible(not PRIVATE)
        lay.addWidget(updates)
        lay.addWidget(label(f"PDF Translation Studio  ·  {VERSION}     Windows x64", "sub"))
        lay.addStretch()
        outer.addWidget(scroll(body))
        self.theme.currentIndexChanged.connect(self.appearance)
        self.scale.currentIndexChanged.connect(self.appearance)
        for cb in [self.reduce, self.fix, self.mirror, self.local_only, self.always]:
            cb.toggled.connect(self.save)
        self.qps.currentIndexChanged.connect(self.save)
        self.cache.currentIndexChanged.connect(self.save)
        self.host.queue.completed.connect(self.finish)

    def private_window(self):
        from .private import start

        if not ask(
            self,
            "打开一次性工作区？",
            "使用独立任务库，禁用外部服务和凭据。正常关闭后删除本窗口创建的任务副本、笔记、词库与缓存。保留原件、已安装模型及另存的文件。异常关机可能留下临时文件。",
            "打开临时窗口",
        ):
            return
        try:
            start()
        except (ValueError, OSError) as exc:
            warn(self, exc)

    def choose_cache(self, *, reset=False):
        from .downloads import cache_dir

        selected = (
            ""
            if reset
            else QFileDialog.getExistingDirectory(
                self, "选择模型下载缓存的上级目录", self.p.get("resource_cache", "")
            )
        )
        if not selected and not reset:
            return
        try:
            cache_dir(selected, create=True)
        except (ValueError, OSError) as exc:
            return warn(self, exc)
        self.p["resource_cache"] = selected
        self.resource_cache.setText(selected or "使用工作目录")
        self.host.persist()

    def choose_output(self):
        folder = QFileDialog.getExistingDirectory(self, "默认导出位置", self.p["output"])
        if folder:
            self.p["output"] = folder
            self.refresh()
            self.host.persist()

    def appearance(self, *args):
        self.save()
        self.host.apply_theme()

    def resource_state(self):
        mode = self.options["performance"].value()
        self.resource_note.setText(performance.NOTES[mode])
        for key in ("gpu_index", "gpu_layers", "cpu_fallback", "parallel"):
            applicable = mode == "full" if key == "parallel" else mode != "quiet"
            self.options[key].setEnabled(applicable)
            self.options[key].setVisible(applicable)
            self.option_labels[key].setVisible(applicable)

    def save(self, *args):
        self.resource_state()
        self.p.update({name: widget.value() for name, widget in self.options.items()})
        self.p.update(
            strict_offline=self.strict.isChecked(),
            call_limit=self.limit.value(),
            theme=self.theme.value(),
            scale=self.scale.value(),
            motion=not self.reduce.isChecked(),
            qps=self.qps.value(),
            mirror=self.mirror.isChecked(),
            auto_fix=self.fix.isChecked(),
            always_use_machine=self.always.isChecked(),
            local_only=self.local_only.isChecked(),
            cache_mb=self.cache.value(),
        )
        self.host.persist()

    def refresh(self):
        self.update_status()
        self.always.blockSignals(True)
        self.always.setChecked(self.p.get("always_use_machine") is True)
        self.always.blockSignals(False)
        for w in (self.theme, self.scale, self.mirror, self.qps):
            w.blockSignals(True)
        self.theme.choose(self.p["theme"])
        self.scale.choose(self.p["scale"])
        self.mirror.setChecked(self.p["mirror"])
        self.output.setText(self.p["output"] or "保存时选择目标位置")
        self.qps.choose(self.p["qps"])
        for w in (self.theme, self.scale, self.mirror, self.qps):
            w.blockSignals(False)

    def trim(self):
        if ask(self, "清理预览缓存？", "下次阅读时会重新生成页面预览。", "清理"):
            self.host.queue.append(dict(op="trim"))

    def backup(self):
        if self.host.queue.active or self.host.queue.waiting:
            self.host.toast("请等当前任务完成后再备份。", True)
            return
        dest = QFileDialog.getExistingDirectory(self, "选择工作目录外的备份位置")
        if not dest or not ask(
            self,
            "创建本地备份？",
            "将在所选目录下生成独立文件夹，包含原件、译稿、历史成品、偏好和词库。文档未加密，请妥善保管。密钥、模型与临时缓存不在备份中。",
            "开始备份",
        ):
            return
        self.host.persist()
        self.host.queue.append(dict(op="backup", destination=dest))
        self.host.toast("正在核对并备份已保存的版本。")

    def diagnostic(self):
        from .maintenance import diagnostics

        d = Dialog(self, "诊断摘要", 610, 620)
        report = diagnostics()
        text = QPlainTextEdit()
        text.setPlainText(json.dumps(report, ensure_ascii=False, indent=2))
        text.setReadOnly(True)
        text.setAccessibleName("即将保存的诊断内容")
        d.layout_box.addWidget(text, 1)
        d.actions("另存为文件")
        if d.exec():
            path, _ = QFileDialog.getSaveFileName(
                self, "保存诊断摘要", "studio-diagnostic.json", "JSON (*.json)"
            )
            if path:
                try:
                    save(path, report)
                    self.host.toast("已保存诊断摘要。")
                except OSError as error:
                    warn(self, error)

    def migrate(self):
        MigrateDialog(self, self.host).exec()

    def finish(self, data, reply):
        if reply["ok"] and data["op"] == "backup":
            info = reply["data"]
            self.host.toast(f"已备份 {info['tasks']} 个任务、{info['editions']} 组成品至 {info['path']}")
        if reply["ok"] and data["op"] == "trim":
            self.host.toast(f"已清理 {reply['data']['freed'] / 1024**2:.1f} MB 预览缓存。")
        if data["op"] != "migration":
            return
        if reply["ok"]:
            info = reply["data"]
            self.p.update(settings.preferences())
            self.refresh()
            self.host.toast(
                f"已导入 {info['terms']} 张词库和 {info['files']} 份成品，跳过 {info['skipped']} 个重复项目。"
            )
        else:
            self.host.toast(reply["message"], True)
