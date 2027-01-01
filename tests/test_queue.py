"""Regression tests for the real desktop queue, including child QObject events."""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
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


def test_saved_draft_skip_uses_real_export_worker(qtbot, tmp_path, shared_profile, monkeypatch):
    from studio import pipeline
    from studio.outputs import DirectExport
    from studio.paths import read

    from .test_skip_review import Suspect
    from .test_tasks import run

    monkeypatch.setattr(pipeline, "Engine", Suspect)
    uid = create(tmp_path, src="Sample thickness is 0.25 mm.")
    run(uid)
    before = store.job(uid)
    w = window(qtbot)
    w.show_task(uid)
    history = w.pages["history"]
    w.resize(500, 715)
    qtbot.waitUntil(history.skip_btn.isVisible)
    assert history.remove_btn.width() >= 44
    assert history.skip_btn.geometry().right() < history.export_btn.geometry().left()
    dialog = DirectExport(history, w, uid)
    qtbot.addWidget(dialog)
    dialog.path.setText(str(tmp_path))
    dialog.candidates.setChecked(True)
    with qtbot.waitSignal(w.queue.completed, timeout=25000) as result:
        dialog.ok.click()
    data, reply = result.args
    assert data["job"] == uid and reply["ok"]
    report = read(reply["data"]["saved_to"] + "/校对清单.json")
    after = store.job(uid)
    assert after["state"] == "已完成" and before["calls"] == after["calls"]
    assert report["review_skipped"] and len(report["candidates_used"]) == 2
    assert not list((shared_profile / "cache").glob("*.request"))


def test_always_skip_survives_batches_reopen_reflow_and_current_progress(
    qtbot, tmp_path, shared_profile, api, monkeypatch
):
    from studio.outputs import save_progress

    url, requests = api
    destination = tmp_path / "自动另存"
    destination.mkdir()
    w = window(qtbot)
    w.prefs["output"] = str(destination)
    w.prefs["providers"]["openai"].update(endpoint=url, model="loopback")
    w.home.fields.engine.choose("openai")
    w.home.always.setChecked(True)
    assert settings.preferences()["always_use_machine"]
    monkeypatch.setattr(history_page.DirectExport, "exec", lambda *_: pytest.fail("unexpected review prompt"))
    for n in range(2):
        if n:
            w.hide()
            w = window(qtbot)
            assert w.home.always.isChecked() and w.home.skip.isChecked()
        path = short(tmp_path / f"article-{n}.pdf")
        w.home.records = worker.inspect_files([str(path)])
        w.home.refresh()
        with qtbot.waitSignal(w.queue.completed, timeout=30000) as result:
            w.home.run.click()
        data, reply = result.args
        assert reply["ok"] and "saved_to" in reply["data"], reply
        uid = data["job"]
        assert Path(reply["data"]["saved_to"]).parent == destination
        assert store.products(uid)[1]["review_skipped"]
        assert w.home.skip.isChecked()
    count = len(requests)
    revision = store.job(uid)["revision"]
    with qtbot.waitSignal(w.queue.completed, timeout=25000) as result:
        w.queue.append(dict(op="export", job=uid, mode="strict", dual="repeat"))
    assert result.args[1]["ok"] and store.products(uid)[1]["review_skipped"]
    before = store.job(uid)
    with qtbot.waitSignal(w.queue.completed, timeout=25000) as result:
        assert save_progress(w, w, uid, destination=str(destination))
    assert result.args[1]["ok"] and result.args[1]["data"]["early_export"]
    assert store.job(uid) == before and store.job(uid)["revision"] == revision
    assert len(requests) == count and len(list(destination.glob("*/*.json"))) == 3
    w.home.always.setChecked(False)
    assert not settings.preferences()["always_use_machine"]


def test_misconfigured_provider_returns_to_same_pdf(qtbot, tmp_path, monkeypatch):
    pdf = short(tmp_path / "论文.pdf")
    w = window(qtbot)
    page = w.get_page("engines")
    page.started = True  # skip the unrelated hardware probe
    w.home.fields.engine.choose("deepseek")
    w.home.records = worker.inspect_files([str(pdf)])
    w.home.refresh()
    monkeypatch.setattr(new_job.credentials, "get", lambda url: "")
    w.home.run.click()
    assert w.current == "engines" and page.profile() == "deepseek" and page.views.currentIndex() == 1
    assert "服务密钥" in w.notice_text.text() and w.notice.isVisible() and not store.all_jobs()
    assert len(w.home.records) == 1
    w.go("home")
    monkeypatch.setattr(new_job.credentials, "get", lambda url: "local-placeholder")
    monkeypatch.setattr(new_job, "ask", lambda *a: False)
    w.home.run.click()
    assert not store.all_jobs() and w.home.run.isEnabled() and len(w.home.records) == 1
    captured = []
    monkeypatch.setattr(w.queue, "append", captured.append)
    monkeypatch.setattr(new_job, "ask", lambda *a: True)
    w.home.run.click()
    assert len(captured) == 1 and w.current == "history" and not w.notice.isVisible()
    assert not w.home.records and store.job(captured[0]["job"])["settings"]["engine"] == "deepseek"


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
