"""Manage local components and API profiles without leaving the desktop."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHeaderView,
    QProgressBar,
    QTabWidget,
    QWidget,
)

from . import credentials, resources, settings
from .downloads import resumable
from .engines import PROVIDERS, remote, validate_endpoint
from .resources import CATALOG, external_models, pretty, status
from .ui import (
    Combo,
    Dialog,
    ask,
    auxiliary,
    box,
    button,
    cells,
    entry,
    field,
    frame,
    ib,
    label,
    menu,
    role,
    row,
    table,
    warn,
)


class Provider(Dialog):
    def __init__(self, parent, host, provider):
        super().__init__(parent, PROVIDERS[provider][0] + "  ·  连接设置", 640, 640)
        self.host = host
        self.key = provider
        self.config = host.prefs["providers"][provider]
        lay = self.layout_box
        self.endpoint = entry("https://…/v1", self.config["endpoint"])
        lay.addLayout(field("API 基础地址", self.endpoint))
        self.auth = entry("输入新密钥，留空保持已保存值", "", True)
        lay.addLayout(field("服务密钥", self.auth))
        self.hint = label("", "sub", True)
        self.forget = button("移除凭据", self.clear_key, "flat")
        lay.addLayout(row((self.hint, 1), self.forget))
        self.model = Combo([], name="模型")
        self.model.setEditable(True)
        self.model.setEditText(self.config["model"])
        self.model.lineEdit().setPlaceholderText("输入模型名称或获取列表")
        self.list_btn = button("获取列表", self.fetch)
        lay.addWidget(label("模型名称", "smalltitle"))
        lay.addLayout(row((self.model, 1), self.list_btn))
        self.info = label("保存后可用固定例句试译。密钥仅保存到当前 Windows 账号的凭据管理器。", "sub", True)
        lay.addWidget(self.info)
        lay.addStretch()
        self.endpoint.textChanged.connect(self.reflect)
        self.reflect()
        self.actions("保存设置", self.apply)

    def reflect(self):
        try:
            url = validate_endpoint(self.endpoint.text())
            found = bool(credentials.get(url))
            self.hint.setText("该地址已保存密钥" if found else "此地址没有凭据，本机服务可留空。")
            self.forget.setEnabled(found)
        except ValueError as e:
            self.hint.setText(str(e))
            self.forget.setEnabled(False)

    def clear_key(self):
        if not ask(self, "移除此服务的密钥？", "该地址的后续在线翻译需重新设置凭据。", "移除"):
            return
        try:
            credentials.put(validate_endpoint(self.endpoint.text()), "")
        except ValueError as exc:
            warn(self, exc)
        self.auth.clear()
        self.reflect()

    def check(self):
        url = validate_endpoint(self.endpoint.text())
        if self.auth.text().strip():
            if url != self.config["endpoint"] and not ask(self, "将新密钥保存到此地址？", url, "保存新凭据"):
                return None
            credentials.put(url, self.auth.text())
            self.auth.clear()
            self.reflect()
        return url

    def fetch(self):
        try:
            url = self.check()
        except ValueError as exc:
            warn(self, exc)
            return
        if not url:
            return
        self.list_btn.setEnabled(False)
        self.info.setText("正在请求模型列表，只发送认证信息。")

        def finished(reply):
            self.list_btn.setEnabled(True)
            if reply["ok"]:
                models = reply["data"]
                old = self.model.currentText()
                self.model.fill(models, old)
                if not models:
                    self.model.setEditText(old)
                self.info.setText(f"读取到 {len(models)} 个模型。仍可手动输入名称。")
            else:
                self.info.setText(reply["message"] + " 可手动指定模型。")

        auxiliary(self, dict(op="providers", endpoint=url), finished)

    def apply(self):
        try:
            url = self.check()
            if not url:
                return
            self.config.update(endpoint=url, model=self.model.currentText().strip())
            self.host.persist()
            self.accept()
        except ValueError as exc:
            warn(self, exc)


class EnginePage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.info = {}
        self.keys = []
        self.profiles = list(PROVIDERS)
        layout = box(self, pad=(26, 24, 26, 18), gap=14)
        top = box(gap=4)
        top.addWidget(label("翻译引擎", "h1"))
        top.addWidget(label("管理离线模型，或连接自己的翻译服务。", "sub", True))
        self.back = button("返回翻译", lambda: host.go("home"), "flat", "left")
        layout.addLayout(row((top, 1), self.back))
        self.machine = label("正在读取此设备的内存与显卡…", "sub", True)
        self.recommended = label("", "badge")
        hw, hwbox = frame("panel", pad=(16, 12, 16, 12), gap=10)
        hwbox.addLayout(row((self.machine, 1), self.recommended))
        layout.addWidget(hw)
        self.views = QTabWidget()
        layout.addWidget(self.views, 1)
        local = QWidget()
        self.views.addTab(local, "本地引擎与模型")
        self.views.setAccessibleName("引擎类别")
        body = box(local, pad=15, gap=12)
        self.runtime = Combo(
            {"llama-cpu": "CPU", "llama-vulkan": "Vulkan 显卡", "llama-cuda": "NVIDIA CUDA"},
            host.prefs["runtime"],
            "本地大模型运行程序",
        )
        self.runtime.setMinimumWidth(154)
        self.runtime.currentIndexChanged.connect(self.set_runtime)
        self.register = button("登记 GGUF", self.import_model, "flat", "add")
        body.addLayout(row(label("大模型运行方式", "smalltitle"), self.runtime, None, self.register))
        self.resources = table(["本地组件", "版本", "大小", "状态"])
        self.resources.setAccessibleName("本地模型和运行程序")
        for col, w in ((1, 98), (2, 114), (3, 120)):
            self.resources.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.resources.setColumnWidth(col, w)
        self.resources.itemSelectionChanged.connect(self.current)
        self.resources.itemDoubleClicked.connect(lambda *_: self.obtain())
        body.addWidget(self.resources, 1)
        self.details = label("", "sub", True)
        body.addWidget(self.details)
        self.obtain_btn = button("在线下载", self.obtain, "primary", "download")
        self.use_btn = button("用于翻译", self.select)
        self.test = button("试译", self.try_it, "flat", "play")
        self.more = ib("more", "更多资源操作", self.actions)
        self.compare_btn = button("测速", self.compare, "flat")
        self.compare_btn.setToolTip("用同一模型和四项固定材料比较已安装的 CUDA、Vulkan 和 CPU")
        body.addLayout(
            row(self.more, self.test, self.compare_btn, None, self.use_btn, self.obtain_btn, gap=6)
        )
        ext = QWidget()
        self.views.addTab(ext, "API 与外部服务")
        form = box(ext, pad=16, gap=12)
        self.online = table(["服务", "当前模型", "位置"])
        self.online.setAccessibleName("在线与外部服务")
        self.online.itemSelectionChanged.connect(self.current_profile)
        self.online.itemDoubleClicked.connect(lambda *_: self.configure())
        form.addWidget(self.online, 1)
        self.provider_info = label("", "sub", True)
        form.addWidget(self.provider_info)
        self.configure_btn = button("连接设置", self.configure, "", "settings")
        self.provider_test = button("试译", self.test_profile, "flat", "play")
        self.choose_online = button("用于翻译", self.select_profile, "primary", "check")
        form.addLayout(row(self.configure_btn, self.provider_test, None, self.choose_online))
        self.feedback = label("下载的资源在本机校验并独立保存，外部 GGUF 只登记路径。", "sub", True)
        layout.addWidget(self.feedback)
        self.work, self.workrow = frame("inset", pad=(14, 7, 14, 7), gap=12, axis="h")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.workrow.addWidget(self.progress, 1)
        self.halt = button("暂停", self.stop_component, "flat", "pause")
        self.workrow.addWidget(self.halt)
        self.work.hide()
        layout.addWidget(self.work)
        self.started = False
        host.queue.progress.connect(self.on_progress)
        host.queue.completed.connect(self.finished)
        self.refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        small = self.width() < 700
        self.recommended.setVisible(not small)
        self.back.setVisible(not small)
        self.resources.setColumnHidden(1, small)
        self.online.setColumnHidden(2, small)
        if self.width() < 530:
            self.resources.setColumnHidden(2, True)
        else:
            self.resources.setColumnHidden(2, False)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.started:
            self.started = True
            auxiliary(self, dict(op="hardware"), self.identify)

    def identify(self, response):
        if response["ok"]:
            h = response["data"]
            self.info = h
            self.machine.setText(
                f"内存 {pretty(h['ram'])}   ·   可用磁盘 {pretty(h['disk'])}   ·   "
                + (h["gpu"] or h["cpu"])
                + ("  " + pretty(h["vram"]) if h["vram"] else "")
            )
            self.recommended.setText(
                "低占用 · 仅 CPU"
                if self.host.prefs.get("performance", "quiet") == "quiet"
                else "建议  " + CATALOG[h["recommend"]].name
            )
        else:
            self.machine.setText("无法读取显卡信息，可选择 CPU 运行。")

    def refresh(self):
        self.runtime.choose(self.host.prefs["runtime"])
        quiet = self.host.prefs.get("performance", "quiet") == "quiet"
        self.runtime.setToolTip("低占用仅使用选定程序的 CPU 模式" if quiet else "选择本机运行程序")
        if getattr(self, "info", None):
            self.identify({"ok": True, "data": self.info})
        keep = self.key()
        more = external_models()
        self.keys = [*CATALOG, *more]
        self.resources.blockSignals(True)
        self.resources.setRowCount(len(self.keys))
        for i, key in enumerate(self.keys):
            if key in more:
                info = more[key]
                values = [
                    info["name"],
                    "GGUF",
                    pretty(info["size"]),
                    "已登记" if Path(info["path"]).is_file() else "已移动",
                ]
            else:
                spec = CATALOG[key]
                state = status(key)
                if state == "未安装" and resumable(key, self.host.prefs.get("resource_cache", "")):
                    state = "可续传"
                values = [spec.name, spec.version, pretty(spec.size), state]
            cells(self.resources, i, values)
        self.resources.blockSignals(False)
        self.resources.selectRow(self.keys.index(keep) if keep in self.keys else 0)
        i = self.online.currentRow()
        self.online.setRowCount(len(self.profiles))
        for j, k in enumerate(self.profiles):
            cfg = self.host.prefs["providers"][k]
            cells(
                self.online,
                j,
                [
                    PROVIDERS[k][0],
                    cfg["model"] or "未选择",
                    "远程服务" if remote({**cfg, "engine": k}) else "本机服务",
                ],
            )
        self.online.selectRow(max(0, i))
        self.current()
        self.current_profile()

    def set_runtime(self):
        self.host.prefs["runtime"] = self.runtime.value()
        self.host.persist()
        self.current()

    def key(self):
        i = self.resources.currentRow()
        return self.keys[i] if 0 <= i < len(self.keys) else None

    def current(self):
        key = self.key()
        if not key:
            return
        external = key.startswith("external-")
        spec = CATALOG.get(key)
        ready = (
            status(key) == "已安装"
            if spec
            else Path(external_models().get(key, {}).get("path", "")).is_file()
        )
        runtime = spec and spec.kind in ("runtime", "library")
        if external:
            self.details.setText("外部模型   ·   " + external_models().get(key, {}).get("path", ""))
        else:
            self.details.setText(
                spec.detail + "   ·   " + spec.license + ("   ·   已完整安装" if ready else "")
            )
        self.obtain_btn.setVisible(not ready and not external)
        self.obtain_btn.setText(
            "  继续下载"
            if resumable(key, self.host.prefs.get("resource_cache", ""))
            else "  在线下载"
            if not ready and status(key) == "未安装"
            else "  更新或修复"
        )
        self.test.setEnabled(bool(ready and not runtime))
        self.compare_btn.setVisible(bool(ready and key.startswith("hy-")))
        can_compare = self.host.prefs.get("performance") == "full"
        self.compare_btn.setEnabled(can_compare)
        self.compare_btn.setToolTip(
            "用同一模型和四项固定材料比较已安装的 CUDA、Vulkan 和 CPU"
            if can_compare
            else "请先在设置中将资源占用切换为性能优先。普通试译仍可用。"
        )
        self.use_btn.setText("设为运行程序" if runtime else "用于翻译")
        self.use_btn.setEnabled(ready and not (spec and spec.kind == "library"))
        self.use_btn.setProperty("tone", "primary" if ready else "")
        from .theme import polish

        polish(self.use_btn)

    def submit(self, data):
        if (
            self.host.queue.active
            and self.host.queue.active.data.get("op") == data["op"]
            and self.host.queue.active.data.get("key") == data.get("key")
        ):
            self.host.toast("相同操作已经在执行。")
            return
        self.feedback.setText("已加入后台队列。切换页面不影响运行。")
        self.host.queue.append(data)

    def stop_component(self):
        process = self.host.queue.active
        if process and process.data.get("op") in (
            "download",
            "install",
            "verify",
            "register",
            "inference",
            "compare",
        ):
            self.host.queue.cancel()

    def on_progress(self, data, evt):
        if data["op"] not in ("download", "install", "verify", "register", "inference", "compare"):
            return
        self.work.show()
        self.halt.setText("暂停" if data["op"] == "download" else "停止")
        total = evt["total"]
        self.progress.setRange(0, 1000 if total else 0)
        if total:
            self.progress.setValue(int(1000 * evt["done"] / total))
        self.feedback.setText(evt["label"])

    def finished(self, data, reply):
        if data["op"] not in ("download", "install", "verify", "register", "inference", "compare"):
            return
        self.work.hide()
        if reply["ok"]:
            if data["op"] == "compare":
                message = reply["data"]["summary"] + "。点击该模型的「测速」查看明细或采用建议。"
            elif data["op"] == "inference":
                r = reply["data"]
                message = "试译完成    " + r["src"] + "    →    " + r["answer"][:260]
            else:
                message = {
                    "download": "已下载并校验",
                    "install": "安装完成",
                    "register": "已登记外部模型",
                    "verify": "逐文件校验通过",
                }[data["op"]]
        else:
            message = reply.get("message", "未完成")
        self.feedback.setText(message)
        role(self.feedback, "ready" if reply["ok"] else "warning")
        self.refresh()

    def import_model(self):
        path, _ = QFileDialog.getOpenFileName(self, "登记外部 GGUF 模型", "", "GGUF 模型 (*.gguf)")
        if path:
            self.submit(dict(op="register", file=path))

    def obtain(self):
        if self.host.prefs["strict_offline"]:
            self.host.toast("严格离线已启用，可选择已下载的官方文件。", True)
            return
        key = self.key()
        if not key or key.startswith("external-"):
            return
        item = CATALOG[key]
        d = Dialog(self, "下载 " + item.name, 640, 500)
        lay = d.layout_box
        lay.addWidget(label(item.detail, "title", True))
        lay.addWidget(
            label(f"{item.version}  ·  {pretty(item.size)}  ·  完整性通过 SHA-256 校验", "sub", True)
        )
        lay.addWidget(label(item.license, "brand", True))
        url = label(item.urls[0], "sub", True)
        url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(url)
        mirror = QCheckBox("优先使用 hf-mirror.com 镜像，失败后重试官方源")
        mirror.setChecked(self.host.prefs["mirror"])
        if item.kind == "model":
            lay.addWidget(mirror)
            license_link = item.urls[0].split("/resolve/")[0]
            info = label("请先核对模型许可   " + license_link, "sub", True)
            info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lay.addWidget(info)
        lay.addWidget(label("仅下载所选资源。确认后可暂停和续传，安装失败不替换已有版本。", "sub", True))
        lay.addStretch()
        d.actions("确认下载")
        if d.exec():
            self.host.prefs["mirror"] = mirror.isChecked()
            self.host.persist()
            self.submit(dict(op="download", key=key, mirror=mirror.isChecked()))

    def local_file(self):
        key = self.key()
        spec = CATALOG[key]
        ext = {"pair": "argosmodel", "runtime": "zip", "model": "gguf", "library": "zip"}[spec.kind]
        path, _ = QFileDialog.getOpenFileName(self, "选择该版本的官方文件", "", f"{spec.name} (*.{ext})")
        if path:
            self.submit(dict(op="install", key=key, file=path))

    def actions(self):
        key = self.key()
        if not key:
            return
        more = []
        if key in CATALOG:
            more = [
                ("选择已下载的官方文件", self.local_file),
                ("重新下载安装", self.obtain),
                ("逐文件校验", lambda: self.submit(dict(op="verify", key=key)), bool(resources.active(key))),
                None,
            ]
        more.append(("移除登记" if key.startswith("external-") else "移除本机组件", self.remove))
        menu(self.more, more)

    def remove(self):
        if self.host.queue.active:
            self.host.toast("请先等待正在使用资源的任务结束。", True)
            return
        key = self.key()
        ext = key.startswith("external-")
        if not ask(
            self,
            "确定移除该模型登记？" if ext else "移除 " + CATALOG[key].name + "？",
            "模型原件会保留。"
            if ext
            else "只删除本程序管理的组件及分片，使用该组件的任务需要重新安装才能继续翻译。",
            "移除",
        ):
            return
        if ext:
            resources.unregister(key)
        else:
            resources.remove(key)
        self.refresh()

    def select(self):
        key = self.key()
        spec = CATALOG.get(key)
        if spec and spec.kind == "runtime":
            self.runtime.choose(key)
            self.host.toast("已设为本地大模型运行程序。")
            return
        if not (spec and spec.kind == "pair") and status(self.runtime.value()) != "已安装":
            self.host.toast("请先安装所选的 llama.cpp 运行程序。", True)
            return
        if spec and spec.kind == "pair":
            self.host.prefs.update(target=key.split("-")[-1], source="auto")
        self.host.prefs.update(engine=key, profile="custom")
        self.host.persist()
        self.host.go("home")

    def compare(self):
        from .trial import RUNTIMES, history

        if self.host.prefs.get("performance") != "full":
            return
        key = self.key()
        if not key or not key.startswith("hy-"):
            return
        prefs = settings.snapshot(dict(self.host.prefs, engine=key))
        result = history(prefs)
        d = Dialog(self, "本机测速 · " + CATALOG[key].name, 710, 680)
        lay = d.layout_box
        lay.addWidget(
            label(
                "按相同配置逐个载入已安装的运行程序，串行试译摘要、公式、术语、表格四个英译中例句。仅用内置样本，不下载、不读取文献，可随时停止。",
                "sub",
                True,
            )
        )
        best = result.get("best")
        if result:
            import time

            lay.addWidget(label(result["summary"], "h2", True))
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(result["stamp"]))
            lay.addWidget(
                label(
                    f"{when}  ·  加载含文件验证，试译时长另计。速度建议仅比较本轮无自动提示的结果，不能代替人工审校。",
                    "sub",
                    True,
                )
            )
            for item in result["rows"]:
                panel, form = frame("inset", pad=14, gap=6)
                form.addWidget(label(item["label"], "smalltitle"))
                if item.get("error"):
                    form.addWidget(label(item["error"], "warning", True))
                else:
                    form.addWidget(
                        label(
                            f"加载 {item['load']:.2f} 秒    试译 {item['seconds']:.2f} 秒    提示 {item['flags']} / 4 项",
                            "brand",
                            True,
                        )
                    )
                    form.addWidget(label(item["device"], "sub", True))
                    for sample in item["items"]:
                        form.addWidget(label(sample["task"] + "  ·  " + sample["source"], "sub", True))
                        form.addWidget(label(sample["answer"], "", True))
                        if sample["flags"]:
                            form.addWidget(label("、".join(sample["flags"]), "warning", True))
                lay.addWidget(panel)
        lay.addStretch()

        def use():
            self.runtime.choose(best)
            d.accept()
            self.host.toast("已选择 " + RUNTIMES[best] + "。模型和量化版本未更改。")

        def run():
            d.accept()
            self.submit(dict(op="compare", settings=prefs))

        extra = (
            button("采用 " + RUNTIMES[best], use) if best in RUNTIMES and status(best) == "已安装" else None
        )
        d.actions("重新测速" if result else "开始测速", run, extra, cancel="关闭")
        d.exec()

    def try_it(self):
        key = self.key()
        prefs = self.host.prefs.copy()
        prefs.update(engine=key, target="en" if key == "argos-zh-en" else "zh", source="auto")
        self.submit(dict(op="inference", settings=settings.snapshot(prefs)))

    def profile(self):
        return self.profiles[max(0, self.online.currentRow())]

    def current_profile(self):
        key = self.profile()
        cfg = self.host.prefs["providers"][key]
        legacy = (
            "   ·   旧版模型名，建议先获取可用列表并试译。"
            if key == "deepseek" and cfg["model"] in ("deepseek-chat", "deepseek-reasoner")
            else ""
        )
        self.provider_info.setText(
            cfg["endpoint"] + "    ·    服务由你管理，任务失败时不会自动改用其他供应商。" + legacy
        )

    def configure(self):
        if Provider(self, self.host, self.profile()).exec():
            self.refresh()
            self.host.toast("连接设置已保存。可试译或返回新建翻译。")

    def test_profile(self):
        prefs = self.host.prefs.copy()
        prefs.update(engine=self.profile(), source="auto", target="zh")
        if ask(self, "发送一条固定例句试译？", "只发送测试句，不读取文档。在线服务可能收费。", "开始试译"):
            self.submit(dict(op="inference", settings=settings.snapshot(prefs)))

    def select_profile(self):
        key = self.profile()
        if not self.host.prefs["providers"][key]["model"]:
            self.configure()
            if not self.host.prefs["providers"][key]["model"]:
                return
        self.host.prefs.update(engine=key, profile="custom")
        self.host.persist()
        self.host.go("home")
