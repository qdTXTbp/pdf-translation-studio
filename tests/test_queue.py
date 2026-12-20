"""Regression tests for the real desktop queue, including child QObject events."""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from PySide6.QtCore import QTimer

from studio import history_page, new_job, paths, settings, store, tasks, worker

from .samples import short
from .test_desktop import window
from .test_tasks import create


@pytest.fixture
def shared_profile(monkeypatch, tmp_path):
    """Share a throwaway library between this Qt app and its real child processes."""
    profile = tmp_path / "测试 工作区"
    monkeypatch.setenv("PTS_HOME", str(profile))
    for module in (paths, tasks, worker):
        monkeypatch.setattr(module, "HOME", profile)
    monkeypatch.setattr(store, "DB", profile / "library.sqlite3")
    monkeypatch.setattr(settings, "FILE", profile / "settings.json")
    store.initialize()
    return profile


@pytest.fixture
def api():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, body["model"]))
            answer = json.dumps(
                {"choices": [{"message": {"content": "设计原则"}}], "usage": {"total_tokens": 12}}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests
        finally:
            server.shutdown()
            thread.join(3)


@pytest.mark.skipif(os.name != "nt", reason="Uses the Windows credential provider in the worker")
def test_import_button_queue_translates_and_exports(qtbot, tmp_path, shared_profile, api, monkeypatch):
    url, requests = api
    pdf = short(tmp_path / "示例 论文.pdf")
    w = window(qtbot)
    w.prefs["providers"]["openai"].update(endpoint=url, model="loopback")
    w.home.fields.engine.choose("openai")
    history = w.get_page("history")
    history.query.setText("no matches")
    history.filter.choose("已完成")
    w.toast("过期提示", True)
    monkeypatch.setattr(new_job.QFileDialog, "getOpenFileNames", lambda *a: ([str(pdf)], ""))
    w.home.pick.click()
    qtbot.waitUntil(w.home.run.isEnabled, timeout=20000)
    assert w.home.records[0]["pages"] == 1
    assert callable(w.queue.event)
    with qtbot.waitSignal(w.queue.completed, timeout=30000) as result:
        w.home.run.click()
        assert w.current == "history" and not w.notice.isVisible()
        assert history.active.isVisible() and w.queue.active is not None
        uid = history.current()["id"]
        assert w.queue.busy(uid) and history.resume.isVisible()
        assert history.stage.text()
    assert result.args[1]["ok"], result.args[1]
    assert not w.home.records and not w.queue.busy(uid)
    assert requests == [("/v1/chat/completions", "loopback")]
    job = store.job(uid)
    assert job["calls"] == 1 and job["tokens"] == 12
    assert job["state"] == "已完成" and job["page_count"] == 1
    assert job["done"] == job["total"] > 0
    assert history.proof.isEnabled() and history.export_btn.isEnabled()
    out, _ = store.products(uid)
    assert (out / "mono.pdf").is_file() and (out / "dual.pdf").is_file()
    assert not list((shared_profile / "cache").glob("*.request"))


def test_old_preparing_rows_resume_only_selected_and_require_consent(qtbot, tmp_path, monkeypatch):
    pdf = short(tmp_path / "同一篇论文.pdf")
    prefs = settings.defaults()
    prefs["engine"] = "deepseek"
    keys = [store.create(pdf, settings.snapshot(prefs)) for _ in range(2)]
    for key in keys:
        store.start(key, "准备")
    restored = store.initialize(recover=True)
    assert restored == keys[-1]
    w = window(qtbot)
    w.show_task(restored)
    h = w.pages["history"]
    assert h.current()["id"] == keys[-1] and h.resume.isVisible()
    assert h.resume.text().strip() == "继续" and "无需重新导入" in h.alert.text()
    assert not w.queue.active and all(j["state"] == "已中断" for j in store.all_jobs())
    monkeypatch.setattr(history_page, "ask", lambda *args: False)
    h.resume.click()
    assert not w.queue.active and store.job(restored)["attempt"] == 1
    monkeypatch.setattr(history_page, "ask", lambda *args: True)
    w.prefs["local_only"] = True
    h.resume.click()
    assert not w.queue.active and store.job(restored)["attempt"] == 1
    w.prefs["local_only"] = False
    started = []

    def launch(proc):
        started.append(proc.data["job"])
        QTimer.singleShot(0, proc, proc.finished)

    monkeypatch.setattr(tasks.Process, "launch", launch)
    with qtbot.waitSignal(w.queue.completed):
        h.resume.click()
    assert started == [restored] and len(store.all_jobs()) == 2
    assert store.job(keys[0])["attempt"] == 1 and store.job(restored)["attempt"] == 2
    assert h.resume.isVisible() and not h.active.isVisible()


@pytest.mark.parametrize("failure", ["constructor", "launch", "missing_executable"])
def test_worker_start_failure_can_retry(qtbot, tmp_path, shared_profile, monkeypatch, failure):
    uid = create(tmp_path)
    w = window(qtbot)
    w.show_task(uid)

    def fail(*args):
        raise SystemError("test value must not appear in reports")

    if failure == "missing_executable":
        monkeypatch.setattr(tasks, "worker_cmd", lambda *args: [str(tmp_path / "absent.exe")])
    elif failure == "constructor":
        monkeypatch.setattr(tasks, "Process", fail)
    else:
        monkeypatch.setattr(tasks.Process, "launch", fail)
    with qtbot.waitSignal(w.queue.completed, timeout=10000) as done:
        w.queue.append(dict(op="translate", job=uid))
    assert not done.args[1]["ok"] and not w.queue.busy(uid)
    h = w.pages["history"]
    assert store.job(uid)["state"] == "已中断" and h.resume.isVisible()
    assert w.notice.isVisible() and not h.active.isVisible()
    for log in (shared_profile / "logs").glob("*.json"):
        assert "test value" not in log.read_text(encoding="utf8")
    assert not list((shared_profile / "cache").glob("*.request"))
