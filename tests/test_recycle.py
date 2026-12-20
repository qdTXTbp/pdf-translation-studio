"""History lifecycle tests with isolated documents, including duplicate names."""

import sqlite3

import pytest
from PySide6.QtCore import Qt

from studio import history_page, maintenance, pipeline, recycle, store
from studio.outputs import copy_set
from studio.paths import digest, taskdir

from .samples import short
from .test_desktop import window
from .test_tasks import Fake, create, run


def test_recycle_restore_and_purge_one_of_two_tasks(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    uid = create(tmp_path)
    run(uid)
    src = tmp_path / "a" / "相同名称.pdf"
    sha = digest(src)
    older = store.create(src, store.job(uid)["settings"])
    store.set_state(older, "已中断")
    before = store.job(older)
    folder, manifest = store.products(uid)
    saved = copy_set(store.job(uid), folder, manifest, tmp_path)
    bid = store.record(uid)["blocks"][0]["id"]
    store.edit(uid, bid, "人工修订", "保留这次修订")
    state = store.job(uid)
    with pytest.raises(ValueError, match="回收站"):
        recycle.purge(uid)
    recycle.move(uid)
    assert store.all_jobs() == [before] and recycle.count() == 1
    assert store.all_jobs(True)[0]["id"] == uid
    assert store.initialize(recover=True) is None
    for action in (
        lambda: store.start(uid, "准备"),
        lambda: store.set_state(uid, "排队"),
        lambda: store.edit(uid, bid, "人工修订", "不能改"),
        lambda: store.undo(uid),
    ):
        with pytest.raises(ValueError, match="回收站"):
            action()
    recycle.restore(uid)
    assert store.job(uid) == state and recycle.count() == 0
    assert store.record(uid)["blocks"][0]["text"] == "保留这次修订"
    assert store.products(uid) == (folder, manifest)
    recycle.move(uid)
    recycle.purge(uid)
    assert not taskdir(uid).exists() and digest(src) == sha
    assert len(list(saved.glob("*.pdf"))) == 2 and (saved / "校对清单.json").exists()
    assert store.job(older) == before
    assert not recycle.count()
    with store.db() as c:
        for table in ("edits", "blocks", "exports", "events", "trash"):
            assert not c.execute(f"SELECT 1 FROM {table} WHERE job=?", (uid,)).fetchone()
        assert not c.execute("PRAGMA foreign_key_check").fetchall()


def test_recycle_protects_external_files_and_reused_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    uid = create(tmp_path)
    run(uid)
    path = store.original(uid)
    another = store.create(path, store.job(uid)["settings"])
    recycle.move(uid)
    with pytest.raises(ValueError, match="源文件"):
        recycle.purge(uid)
    assert path.is_file()
    store.ensure_original(another)
    unrelated = taskdir(uid) / "另一份文件.pdf"
    unrelated.write_bytes(b"not a studio file")
    with pytest.raises(ValueError, match="额外文件"):
        recycle.purge(uid)
    assert path.is_file() and unrelated.read_bytes() == b"not a studio file"
    recycle.restore(uid)
    assert store.job(uid)["state"] == "已完成"


def test_recycle_readonly_and_backup_excludes_trash(tmp_path):
    uid = store.create(short(tmp_path / "旧版.pdf"), {}, readonly=True)
    file = store.ensure_original(uid)
    store.set_state(uid, "历史成品")
    recycle.move(uid)
    info = maintenance.snapshot(tmp_path)
    assert info["tasks"] == 0 and file.is_file()
    with sqlite3.connect(info["path"] + "/library.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
    recycle.restore(uid)
    assert store.job(uid)["readonly"]


@pytest.mark.parametrize("state", ["排队", *sorted(store.BUSY)])
def test_cannot_recycle_running_jobs(tmp_path, state):
    uid = create(tmp_path)
    store.set_state(uid, state)
    with pytest.raises(ValueError, match="暂停"):
        recycle.move(uid)
    assert not recycle.count() and store.job(uid)["state"] == state


def test_history_delete_restore_and_cancel_on_keyboard(qtbot, tmp_path, monkeypatch):
    uid = create(tmp_path)
    store.set_state(uid, "已中断")
    w = window(qtbot)
    w.show_task(uid)
    h = w.pages["history"]
    assert h.remove_btn.isVisible() and h.remove_btn.isEnabled()
    asks = []

    def refuse(*args):
        asks.append(args)
        return False

    monkeypatch.setattr(history_page, "ask", refuse)
    h.remove_btn.click()
    assert uid[:10] in asks[0][2] and h.current()["id"] == uid
    monkeypatch.setattr(history_page, "ask", lambda *a: True)
    h.list.setFocus()
    qtbot.keyClick(h.list, Qt.Key.Key_Delete)
    assert not h.current() and h.bin_btn.isVisible() and recycle.count() == 1
    h.bin_btn.click()
    assert h.in_trash and h.current()["id"] == uid and not h.resume.isVisible()
    h.restore_btn.click()
    assert not h.in_trash and h.current()["id"] == uid and not w.queue.active
    h.remove_btn.click()
    h.bin_btn.click()
    monkeypatch.setattr(history_page, "ask", refuse)
    h.remove_btn.click()
    assert "永久删除" in asks[-1][1] and recycle.count() == 1
    monkeypatch.setattr(history_page, "ask", lambda *a: True)
    h.remove_btn.click()
    assert recycle.count() == 0 and not h.current()
    assert h.bin_btn.isVisible() and not h.remove_btn.isEnabled()


def test_delete_detaches_review_and_new_job_can_be_selected(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    uid = create(tmp_path)
    run(uid)
    w = window(qtbot)
    w.review_job(uid)
    w.show_task(uid)
    h = w.pages["history"]
    monkeypatch.setattr(history_page, "ask", lambda *a: True)
    h.remove_btn.click()
    assert "review" not in w.pages
    w.go("review")
    assert not w.pages["review"].uid
    w.go("history")
    h.bin_btn.click()
    assert h.in_trash
    new = create(tmp_path, "another")
    w.show_task(new)
    assert h.current()["id"] == new and not h.in_trash and not h.remove_btn.isEnabled()
