"""Small, single-writer task queue plus short-lived preview processes."""

from __future__ import annotations

import json
import traceback
import uuid
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from . import store
from .paths import HOME, read, save, worker_cmd
from .worker import request_path


class Process(QObject):
    progress = Signal(dict)
    done = Signal(dict)

    def __init__(self, data, parent=None):
        super().__init__(parent)
        self.data = data
        self.ticket = uuid.uuid4().hex
        self.seq = 0
        self.buf = b""
        self.stopped = False
        self.ended = False
        self.proc = QProcess(self)
        self.proc.readyReadStandardOutput.connect(self.consume)
        self.proc.readyReadStandardError.connect(lambda: self.proc.readAllStandardError())
        self.proc.finished.connect(self.finished)
        self.proc.errorOccurred.connect(self.error)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.setInterval(180)

    def launch(self):
        save(request_path(self.ticket, "request"), self.data)
        program, *args = worker_cmd(self.ticket)
        self.timer.start()
        self.proc.start(program, args)
        return self

    def poll(self):
        try:
            event = read(request_path(self.ticket, "progress"))
        except OSError:
            return
        if event:
            self.dispatch(event)

    def dispatch(self, event):
        if event.get("seq", 0) > self.seq and event.get("attempt") == self.data.get("attempt"):
            self.seq = event["seq"]
            self.progress.emit(event)

    def consume(self):
        self.buf += bytes(self.proc.readAllStandardOutput())
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            if line.startswith(b"!PTS!"):
                try:
                    self.dispatch(json.loads(line[5:]))
                except (ValueError, KeyError):
                    pass

    def cancel(self, delay=2800):
        if self.stopped or self.ended:
            return
        self.stopped = True
        request_path(self.ticket, "cancel").touch()
        if delay is not None:
            QTimer.singleShot(delay, self, self.kill)

    def kill(self):
        if not self.ended and self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.kill()

    def error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.finished()

    def finished(self, *args):
        if self.ended:
            return
        self.ended = True
        self.timer.stop()
        self.consume()
        try:
            response = read(request_path(self.ticket, "result"))
        except (ValueError, OSError):
            response = None
        if not response:
            message = "已停止并保留进度" if self.stopped else "工作进程未完成，可从已保存的进度重试。"
            response = dict(ok=False, canceled=self.stopped, message=message)
            if self.data.get("job"):
                try:
                    store.set_state(
                        self.data["job"],
                        "已暂停" if self.stopped else "已中断",
                        message,
                        self.data["attempt"],
                    )
                except InterruptedError:
                    pass
        for suffix in ("request", "result", "progress", "cancel"):
            try:
                request_path(self.ticket, suffix).unlink(missing_ok=True)
            except OSError:
                pass
        self.done.emit(response)
        self.deleteLater()


COMPUTE = {"translate", "retry", "read", "structure", "export", "inference", "compare", "docx"}


def owner(data):
    # A read-only export must not change the associated translation state.
    return data.get("job") or data.get("source_job")


class Queue(QObject):
    changed = Signal()
    progress = Signal(dict, dict)
    completed = Signal(dict, dict)
    idle = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.waiting = deque()
        self.active = None
        # QObject.event() must remain callable when Qt attaches a child process.
        self.last_progress = {}
        self.shutting = False
        self.snapshot_run = None
        self.after_pause = None

    def snapshot(self, data, *, pause=False):
        """An isolated, read-only worker can run while the writer keeps translating."""
        key = data["source_job"]
        if self.shutting or self.snapshot_run or self.after_pause:
            raise ValueError("已有进度正在另存，请稍候。")
        if pause and self.busy(key):
            if self.active and owner(self.active.data) == key:
                if self.active.data["op"] != "translate":
                    raise ValueError("当前正在执行其他操作，请选择立即导出当前进度。")
                if store.request_stop(key, self.active.data["attempt"]):
                    self.after_pause = data
                    self.active.cancel(delay=None)
                    self.changed.emit()
                    return
            else:
                if not any(d.get("job") == key and d["op"] == "translate" for d in self.waiting):
                    raise ValueError("当前任务未在翻译队列中。")
                self.cancel(key)
        self._snapshot(data)

    def _snapshot(self, data):
        self.snapshot_run = Process(data, self)
        self.snapshot_run.done.connect(self._snapshot_done)
        try:
            self.snapshot_run.launch()
        except (OSError, ValueError, RuntimeError):
            self.snapshot_run.deleteLater()
            self.snapshot_run = None
            self.completed.emit(data, dict(ok=False, message="无法创建快照，请检查工作区可用空间。"))
        self.changed.emit()

    def _snapshot_done(self, result):
        data = self.snapshot_run.data
        self.snapshot_run = None
        self.completed.emit(data, result)
        self.changed.emit()
        if not self.active and not self.waiting:
            self.idle.emit()

    def busy(self, key):
        return bool(
            (self.active and owner(self.active.data) == key) or any(owner(v) == key for v in self.waiting)
        )

    def append(self, data):
        key = owner(data)
        if key and self.busy(key):
            raise ValueError("此任务正在运行或等待执行。")
        if data.get("job"):
            store.set_state(key, "排队")
        self.waiting.append(data)
        self.advance()
        self.changed.emit()

    def advance(self):
        if self.active:
            return
        if self.shutting or not self.waiting:
            if not self.snapshot_run:
                self.idle.emit()
            return
        data = self.waiting.popleft()
        if key := data.get("job"):
            state = {
                "structure": "分析",
                "read": "准备",
                "translate": "准备",
                "retry": "重译",
                "export": "试排",
            }[data["op"]]
            data["attempt"] = store.start(key, state)
        try:
            self.active = Process(data, self)
            self.active.progress.connect(self.update)
            self.active.done.connect(self.finish)
            self.last_progress = dict(done=0, total=0, label="正在准备")
            self.active.launch()
        except Exception as exc:
            # A construction or request-file failure occurs before the worker
            # can write a result. Keep the job resumable and drain the queue.
            if self.active:
                self.active.deleteLater()
            message = f"后台进程未启动（{type(exc).__name__}），请检查可用空间和写入权限后重试。"
            if key:
                store.set_state(key, "已中断", message, data["attempt"])
            try:
                stack = [
                    f"{Path(t.filename).name}:{t.lineno} {t.name}"
                    for t in traceback.extract_tb(exc.__traceback__)
                ]
                save(HOME / "logs" / "launch.json", dict(op=data["op"], type=type(exc).__name__, stack=stack))
            except OSError:
                pass
            self._complete(data, dict(ok=False, message=message))
            return
        self.changed.emit()

    def update(self, event):
        self.last_progress = event
        if self.active:
            self.progress.emit(self.active.data, event)

    def finish(self, result):
        self._complete(self.active.data, result)

    def _complete(self, data, result):
        self.active = None
        self.last_progress = {}
        if self.after_pause and not self.shutting:
            request, self.after_pause = self.after_pause, None
            self._snapshot(request)
        if result.get("pressure"):
            self.pause_compute()
        self.completed.emit(data, result)
        self.changed.emit()
        QTimer.singleShot(0, self, self.advance)

    def cancel(self, key=None):
        if self.active and (key is None or owner(self.active.data) == key):
            if (
                key is None
                or not self.active.data.get("job")
                or store.request_stop(key, self.active.data.get("attempt"))
            ):
                self.active.cancel()
        elif key and self.busy(key):
            changing = any(d.get("job") == key for d in self.waiting)
            self.waiting = deque(d for d in self.waiting if owner(d) != key)
            if changing:
                store.set_state(key, "已暂停", "尚未开始，可继续")
        self.changed.emit()

    def computing(self):
        return bool(
            (self.active and self.active.data["op"] in COMPUTE)
            or any(d["op"] in COMPUTE for d in self.waiting)
        )

    def pause_compute(self):
        """Pause all document work, without interrupting unrelated maintenance."""
        queued = [d for d in self.waiting if d["op"] in COMPUTE]
        self.waiting = deque(d for d in self.waiting if d["op"] not in COMPUTE)
        if self.active and self.active.data["op"] in COMPUTE:
            self.cancel(self.active.data.get("job"))
        for item in queued:
            if key := item.get("job"):
                store.set_state(key, "已暂停", "尚未开始，可继续")
            else:
                self.completed.emit(item, dict(ok=False, canceled=True, message="已取消排队的后台操作。"))
        self.changed.emit()

    def promote(self, key):
        match = next((x for x in self.waiting if owner(x) == key), None)
        if match:
            self.waiting.remove(match)
            self.waiting.appendleft(match)
            self.changed.emit()

    def stop_all(self):
        self.shutting = True
        self.after_pause = None
        if self.snapshot_run:
            self.snapshot_run.cancel(delay=None)
        for item in self.waiting:
            if key := item.get("job"):
                store.set_state(key, "已暂停", "已保存")
        self.waiting.clear()
        if self.active:
            self.active.cancel()
        elif not self.snapshot_run:
            self.idle.emit()
