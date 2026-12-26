"""Idle-only, opt-in installation. Network operations always run in a worker."""

import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import QCheckBox, QDialog, QFileDialog, QProgressBar, QVBoxLayout

from . import VERSION, updates
from .paths import FROZEN
from .ui import Combo, ask, button, frame, label, row, warn


class Preparation(QThread):
    """Validate and stage outside the UI thread. The modal gate blocks new tasks."""

    def __init__(self, reverse, parent):
        super().__init__(parent)
        self.reverse = reverse
        self.error = ""

    def run(self):
        from .updater import launch

        try:
            launch(self.reverse)
        except Exception as exc:
            self.error = (
                str(exc)
                if isinstance(exc, ValueError)
                else f"更新准备失败（{type(exc).__name__}），当前版本可继续使用。"
            )


class Gate(QDialog):
    def reject(self):
        if not self.worker.isRunning():
            super().reject()

    def prepare(self, reverse):
        self.setWindowTitle("准备切换工作台")
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        layout = QVBoxLayout(self)
        layout.addWidget(label("正在验证程序和更新文件，请稍候…"))
        bar = QProgressBar()
        bar.setRange(0, 0)
        layout.addWidget(bar)
        self.worker = Preparation(reverse, self)
        self.worker.finished.connect(self.accept)
        self.worker.start()
        self.exec()
        self.worker.wait()
        return self.worker.error


def scheduled(window):
    prefs = window.prefs
    if (
        not FROZEN
        or not prefs["auto_check"]
        or prefs["strict_offline"]
        or window.shutting
        or getattr(window, "updating", False)
    ):
        return
    state = updates.saved_state()
    if time.time() < prefs.get("remind_after", 0) or time.time() - state.get("checked", 0) < 86400:
        return
    if window.queue.active or window.queue.waiting:
        return
    if state.get("ready") and state.get("version") != prefs["skipped_version"]:
        try:
            info = updates.verify_manifest(state.get("bundle"), prefs["channel"])
        except ValueError:
            pass
        else:
            window.toast(f"{info['version']} 已就绪，可在设置中确认安装。")
            return
    window.queue.append(dict(op="software", automatic=True))


def panel(owner):
    host = owner.host
    prefs = host.prefs
    widget, layout = frame(pad=20, gap=10)
    channel = Combo({"stable": "稳定版", "preview": "含预发行版"}, prefs["channel"], "更新渠道")
    kind = "安装版" if updates.install_kind() == "setup" else "便携版" if FROZEN else "源码"
    layout.addLayout(
        row(label("关于与更新", "h2"), None, label(f"{VERSION} · {kind} · Windows x64", "sub"), channel)
    )
    check = QCheckBox("启动后检查更新 · 每天最多一次")
    auto = QCheckBox("自动下载，安装前仍需确认")
    check.setChecked(prefs["auto_check"])
    auto.setChecked(prefs["auto_download"])
    layout.addWidget(check)
    layout.addWidget(auto)
    note = label("", "sub", True)
    layout.addWidget(note)
    progress = QProgressBar()
    progress.hide()
    layout.addWidget(progress)

    def refresh():
        state = updates.saved_state()
        last = (
            time.strftime("%Y-%m-%d %H:%M", time.localtime(state["checked"]))
            if state.get("checked")
            else "尚未检查"
        )
        summary = state.get("status", "")
        bundle = state.get("bundle")
        active = False
        if bundle:
            try:
                info = updates.verify_manifest(bundle, prefs["channel"])
                item = info["artifacts"][updates.install_kind()]
                summary += f"   {info['version']} · {item['size'] / 1024**2:.1f} MiB"
                active = True
            except ValueError:
                summary = "无适用的已验证版本。"
        busy = bool(host.queue.active or host.queue.waiting)
        running = bool(host.queue.active and host.queue.active.data.get("op") == "software")
        note.setText(
            "上次检查  " + last + "   " + summary + ("   ·   严格离线" if prefs["strict_offline"] else "")
        )
        find.setEnabled(not busy and not prefs["strict_offline"])
        local.setEnabled(not busy)
        skip.setEnabled(active and not busy)
        update.setText(
            "暂停" if running else "确认重启安装" if state.get("ready") and active else "下载 / 继续"
        )
        update.setEnabled(
            running or bool(active and not busy and (state.get("ready") or not prefs["strict_offline"]))
        )
        channel.setEnabled(not running)
        progress.setVisible(running)
        rollback.setEnabled(not busy and FROZEN)

    def persist():
        prefs.update(channel=channel.value(), auto_download=auto.isChecked(), auto_check=check.isChecked())
        host.persist()
        refresh()

    def skip_version():
        prefs["skipped_version"] = updates.saved_state().get("version", "")
        host.persist()
        host.toast("已跳过自动提醒，可随时手动检查。")

    def snooze():
        prefs["remind_after"] = time.time() + 3 * 86400
        host.persist()
        host.toast("三天后恢复自动提醒，仍可手动检查。")

    def request(**kwargs):
        if host.queue.active or host.queue.waiting:
            return
        host.queue.append(dict(op="software", **kwargs))

    def import_update():
        path, _ = QFileDialog.getOpenFileName(owner, "选择官方签名清单", "", "签名清单 (update-*.json)")
        if not path:
            return
        artifact, _ = QFileDialog.getOpenFileName(
            owner, "选择与当前安装类型一致的文件", str(Path(path).parent), "更新包 (*.zip *.exe)"
        )
        if artifact:
            request(manifest=path, local=artifact)

    def execute(reverse=False):
        if host.queue.active:
            if host.queue.active.data.get("op") == "software":
                host.queue.cancel()
            return
        if host.queue.waiting:
            return
        if not reverse and not updates.saved_state().get("ready"):
            request(download=True)
            return
        text = "回退" if reverse else "安装更新"
        if not ask(
            owner,
            text + "并重启？",
            "将校验签名、备份资料并切换程序。保留任务、人工修订和已下载模型。更新期间请勿再次启动。",
            "退出并" + text,
        ):
            return
        if host.queue.active or host.queue.waiting:
            return
        if host.current == "review" and not host.pages["review"].can_leave():
            return
        host.updating = True
        try:
            host.persist()
            gate = Gate(owner)
            error = gate.prepare(reverse)
            gate.deleteLater()
            if error:
                warn(owner, error)
            elif not host.queue.active and not host.queue.waiting:
                host.close()
            else:
                host.toast("出现新任务，已取消切换。", True)
        except (OSError, ValueError) as exc:
            warn(owner, exc)
        finally:
            host.updating = False

    find = button("检查更新", request, "flat")
    update = button("下载 / 继续", execute, "primary")
    local = button("离线升级", import_update, "flat")
    rollback = button("回退上版", lambda: execute(True), "flat")
    skip = button("跳过此版", skip_version, "flat")

    def log():
        current = updates.saved_state()
        notes = "逐页诊断文字层，检查数值与样品关系，核对输出中的图表与译文。新增三页试译、结构修订、研究笔记与翻译记忆。\n\n新增可选的 Hy-MT3、CUDA、严格离线和带签名校验的软件更新。新引擎需另行安装。"
        try:
            info = updates.verify_manifest(current.get("bundle"), prefs["channel"])
        except ValueError:
            pass
        else:
            notes += "\n\n可用版本 " + info["version"] + "\n" + str(info.get("notes", ""))[:440]
        warn(owner, notes, "发布日志 · " + VERSION)

    layout.addLayout(row(find, update, button("稍后提醒", snooze, "link"), skip, None))
    layout.addLayout(row(local, rollback, button("发布日志", log, "link"), None))
    layout.addWidget(
        label("仅请求 GitHub 公开版本信息。关闭本页即稍后处理，任务运行期间无法安装。", "sub", True)
    )

    def track(data, event):
        if data.get("op") == "software":
            progress.setRange(0, 100 if event.get("total") else 0)
            progress.setValue(int(event["done"] * 100 / max(1, event["total"])))

    host.queue.progress.connect(track)
    host.queue.changed.connect(refresh)
    channel.currentIndexChanged.connect(persist)
    check.toggled.connect(persist)
    auto.toggled.connect(persist)
    owner.strict.toggled.connect(refresh)
    owner.update_status = refresh
    refresh()
    return widget
