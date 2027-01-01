"""An unreviewed export is independent of editorial decisions and engine calls."""

import pymupdf
import pytest

from studio import history_page, pipeline, settings, store, worker
from studio.delivery import copy_set
from studio.outputs import Editions
from studio.paths import read
from studio.worker import inspect_files

from .samples import short
from .test_desktop import window
from .test_tasks import Fake, create, run


class Suspect(Fake):
    def translate(self, *args, **kwargs):
        self.calls += 1
        return "样品厚度为25 mm。"


def translated(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Suspect)
    uid = create(tmp_path, src="Sample thickness is 0.25 mm.")
    run(uid)
    assert store.job(uid)["state"] == "待校对"
    assert store.job(uid)["pending"] == 2

    def unexpected(*args):
        raise AssertionError("An unreviewed export must not start a model")

    monkeypatch.setattr(pipeline, "Engine", unexpected)
    return uid


@pytest.mark.parametrize("use_candidates", [False, True])
def test_export_skips_review_without_mutating_revisions(tmp_path, monkeypatch, use_candidates):
    uid = translated(tmp_path, monkeypatch)
    before = store.job(uid)
    blocks = store.record(uid)["blocks"]
    assert blocks[0]["pending"] and not blocks[0].get("confirmed")
    original, first = store.products(uid)
    op = pipeline.JobRun(uid, store.start(uid, "试排"))
    folder, m = op.export(skip_review=True, use_candidates=use_candidates)
    assert original != folder and first["draft"]
    # Both segments fall back to source text unless the candidates are used.
    assert m["draft"] is (not use_candidates)
    assert m["coverage"]["visible"] == (2 if use_candidates else 0)
    assert m["coverage"]["gaps"] == ([] if use_candidates else [1])
    assert m["review_skipped"] and bool(m["candidates_used"]) == use_candidates
    assert m["unresolved"] == first["unresolved"] and len(m["unresolved"]) == 2
    after = store.job(uid)
    assert after["state"] == ("已完成" if use_candidates else "待校对") and "跳过" in after["message"]
    for k in ("revision", "calls", "pending", "sha"):
        assert before[k] == after[k]
    assert store.record(uid)["blocks"] == blocks
    dest = copy_set(after, folder, m, tmp_path)
    assert "未校对" in dest.name and len(list(dest.glob("*未校对.pdf"))) == 2
    report = read(dest / "校对清单.json")
    assert report["review_skipped"] and report["open_blocks"] == first["unresolved"]
    assert report["candidates_used"] == m["candidates_used"]
    assert len(report["review_items"]) == 2
    assert all(
        row["page"] == 1 and row["issues"] and row["candidate_used"] == use_candidates
        for row in report["review_items"]
    )
    with pymupdf.open(folder / "mono.pdf") as pdf:
        body = pdf[0].get_text().replace(" ", "")
        assert ("0.25" in body) != use_candidates
        assert "25" in body
    store.edit(uid, blocks[0]["id"], "人工修订", "样品厚度为0.25 mm。")
    assert store.job(uid)["pending"] == 1
    _, newer = op.export(skip_review=True, use_candidates=True)
    assert newer["candidates_used"] == [blocks[1]["id"]]


def test_skipping_does_not_disguise_missing_translations(tmp_path, monkeypatch):
    class Missing(Fake):
        def translate(self, *args, **kwargs):
            raise ValueError("服务返回了空译文。")

    monkeypatch.setattr(pipeline, "Engine", Missing)
    pdf = short(tmp_path / "test.pdf")
    uid = store.create(pdf, dict(settings.snapshot(settings.defaults()), skip_review=True))
    run(uid)
    job = store.job(uid)
    m = store.products(uid)[1]
    assert job["state"] == "待校对" and job["done"] < job["total"]
    assert m["missing"] and m["draft"] and m["review_skipped"]
    assert m["partial"] and m["status"] == "未翻译" and m["translated_count"] == 0


def test_new_task_accepts_skip_for_current_batch_only(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Suspect)
    w = window(qtbot)
    w.home.fields.engine.choose("lmstudio")
    w.prefs["providers"]["lmstudio"]["model"] = "sample"
    pdf = short(tmp_path / "测试.pdf", "Sample thickness is 0.25 mm.")
    w.home.records = inspect_files([str(pdf)])
    w.home.refresh()
    assert not w.home.skip.isChecked() and w.home.candidates.isHidden()
    w.home.skip.setChecked(True)
    assert w.home.candidates.isVisible()
    w.home.candidates.setChecked(True)
    queued = []
    monkeypatch.setattr(w.queue, "append", queued.append)
    w.home.run.click()
    assert len(queued) == 1 and not w.home.skip.isChecked() and not w.home.candidates.isChecked()
    uid = queued[0]["job"]
    assert store.job(uid)["settings"]["skip_review"]
    run(uid)
    m = store.products(uid)[1]
    assert m["review_skipped"] and len(m["candidates_used"]) == 2
    assert store.job(uid)["pending"] == 2


def test_direct_export_latest_revision_with_stale_preview(qtbot, tmp_path, monkeypatch):
    uid = translated(tmp_path, monkeypatch)
    bid = store.record(uid)["blocks"][0]["id"]
    store.edit(uid, bid, "人工修订", "样品厚度为0.25 mm。")
    w = window(qtbot)
    w.show_task(uid)
    history = w.pages["history"]
    assert history.skip_btn.isVisible()
    editions = Editions(history, w, uid)
    qtbot.addWidget(editions)
    assert not editions.newest and not editions.direct.isHidden()
    queued = []
    monkeypatch.setattr(w.queue, "append", queued.append)

    def submit(dialog):
        assert dialog.candidates.isChecked()
        dialog.candidates.setChecked(False)
        dialog.path.setText(str(tmp_path))
        dialog.ok.click()
        return 1

    monkeypatch.setattr(history_page.DirectExport, "exec", submit)
    history.skip_btn.click()
    assert len(queued) == 1
    data = queued[0]
    assert data["op"] == "export" and data["skip_review"] and not data["use_candidates"]
    data["attempt"] = store.start(uid, "试排")
    result = worker.execute(data, lambda *a: None, lambda: False)
    report = read(result["saved_to"] + "/校对清单.json")
    assert report["revision"] == store.job(uid)["revision"]
    assert report["review_skipped"] and report["open_blocks"] == [store.record(uid)["blocks"][1]["id"]]
    w.finish(data, dict(ok=True, data=result))
    assert "未校对" in w.notice_text.text() and not w.queue.active


def test_save_error_keeps_completed_copy(tmp_path, monkeypatch):
    uid = translated(tmp_path, monkeypatch)
    data = dict(
        op="export",
        job=uid,
        attempt=store.start(uid, "试排"),
        mode="smart",
        dual="repeat",
        skip_review=True,
        save_to=str(tmp_path / "missing"),
    )
    result = worker.execute(data, lambda *a: None, lambda: False)
    assert "save_error" in result and store.job(uid)["state"] == "待校对"
    assert store.products(uid)[1]["coverage_alert"]
    assert store.products(uid)[1]["review_skipped"]
