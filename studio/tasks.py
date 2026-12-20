"""Small, single-writer task queue plus short-lived preview processes."""

from __future__ import annotations

import json
import uuid
from collections import deque

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from . import store
from .paths import read, save, worker_cmd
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
        self.proc.start(program, args)
        self.timer.start()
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


class Queue(QObject):
    changed = Signal()
    progress = Signal(dict, dict)
    completed = Signal(dict, dict)
    idle = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.waiting = deque()
        self.active = None
        self.event = {}
        self.shutting = False

    def busy(self, key):
        return bool(
            (self.active and self.active.data.get("job") == key)
            or any(v.get("job") == key for v in self.waiting)
        )

    def append(self, data):
        key = data.get("job")
        if key:
            if self.busy(key):
                raise ValueError("此任务正在运行或等待执行。")
            store.set_state(key, "排队")
        self.waiting.append(data)
        self.advance()
        self.changed.emit()

    def advance(self):
        if self.active:
            return
        if self.shutting or not self.waiting:
            self.idle.emit()
            return
        data = self.waiting.popleft()
        if key := data.get("job"):
            state = {"translate": "准备", "retry": "重译", "export": "试排"}[data["op"]]
            data["attempt"] = store.start(key, state)
        self.active = Process(data, self)
        self.active.progress.connect(self.update)
        self.active.done.connect(self.finish)
        self.event = dict(done=0, total=0, label="正在准备")
        self.active.launch()
        self.changed.emit()

    def update(self, event):
        self.event = event
        if self.active:
            self.progress.emit(self.active.data, event)

    def finish(self, result):
        data = self.active.data
        self.active = None
        self.event = {}
        self.completed.emit(data, result)
        self.changed.emit()
        QTimer.singleShot(0, self, self.advance)

    def cancel(self, key=None):
        if self.active and (key is None or self.active.data.get("job") == key):
            if key is None or store.request_stop(key, self.active.data.get("attempt")):
                self.active.cancel()
        elif key and self.busy(key):
            self.waiting = deque(d for d in self.waiting if d.get("job") != key)
            store.set_state(key, "已暂停", "尚未开始，可继续")
        self.changed.emit()

    def stop_all(self):
        self.shutting = True
        for item in self.waiting:
            if key := item.get("job"):
                store.set_state(key, "已暂停", "已保存")
        self.waiting.clear()
        if self.active:
            self.active.cancel()
        else:
            self.idle.emit()
