from __future__ import annotations

import pytest

from studio import pipeline, store
from studio.outputs import copy_set

from .samples import short


class Fake:
    pair = None

    def __init__(self, settings, emit, stop):
        self.calls = 0
        self.tokens = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def translate(self, src, terms=(), retry=False, **kwargs):
        self.calls += 1
        self.tokens += 10
        return "二次设计准则" if retry else "设计原则"


def create(tmp_path, sub="a", src="Design principle"):
    path = short(tmp_path / sub / "相同名称.pdf", src)
    return store.create(
        path,
        dict(
            engine="hy-18",
            source="en",
            target="zh",
            genre="普通文档",
            mode="smart",
            dual="repeat",
            vocabulary="manual",
            selected=[],
            api_key="NEVER_SAVE_TEST_VALUE",
        ),
    )


def run(uid):
    op = pipeline.JobRun(uid, store.start(uid, "准备"))
    op.run()
    return op


def test_task_isolation_checkpoint_and_reexport(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    first = create(tmp_path)
    second = create(tmp_path, "b")
    op = run(first)
    run(second)
    one = store.job(first)
    two = store.job(second)
    assert one["name"] == two["name"] and one["id"] != two["id"]
    assert "api_key" not in one["settings"]
    assert store.original(first) != store.original(second)
    assert one["calls"] == 1 and one["done"] == one["total"]
    bid = store.record(first)["blocks"][1]["id"]
    rev = store.edit(first, bid, "人工修订", "第二处分开编辑", expected=one["revision"])
    assert store.job(second) == two

    def offline(*args, **kwargs):
        raise AssertionError("Re-export must not start a model")

    monkeypatch.setattr(pipeline, "Engine", offline)
    store.initialize(True)
    op.export("reading", "repeat")
    path, m = store.products(first)
    assert m["revision"] == rev and store.job(first)["calls"] == 1
    assert m["outputs"]["mono"]["locations"][bid]
    assert store.products(second)[0] != path
    copy = copy_set(one, path, m, tmp_path)
    assert copy != copy_set(one, path, m, tmp_path)
    assert store.undo(first) == bid
    assert store.record(first)["blocks"][1]["text"] == "设计原则"
    assert not store.record(first)["blocks"][0].get("confirmed")


def test_cancel_retry_and_recover(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    key = create(tmp_path)
    op = pipeline.JobRun(key, store.start(key, "准备"))
    op.prepare()
    op.stop = lambda: True
    with pytest.raises(InterruptedError):
        op.run()
    store.initialize(True)
    assert store.job(key)["state"] == "已中断"
    run(key)
    assert store.job(key)["state"] == "已完成"
    op.stop = lambda: False
    with pytest.raises(InterruptedError):
        op.export()
    assert store.job(key)["state"] == "已完成"


def test_late_candidate_cannot_override_newer_edit(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    key = create(tmp_path)
    run(key)
    rev = store.job(key)["revision"]
    bid = store.record(key)["blocks"][0]["id"]
    store.edit(key, bid, "人工修订", "这是人工结果", expected=rev)
    store.edit(key, bid, "局部重译", "迟到的结果", expected=rev)
    b = store.record(key)["blocks"][0]
    assert b["text"] == "这是人工结果" and b["pending"] == "迟到的结果"
    with pytest.raises(ValueError):
        store.edit(key, bid, "人工修订", "不应写入的修改", expected=rev)
    store.edit(key, bid, "拒绝候选")
    assert store.record(key)["blocks"][0]["text"] == "这是人工结果"


def test_number_stays_pending_until_accepted(tmp_path, monkeypatch):
    class Wrong(Fake):
        def translate(self, *args, **kwargs):
            self.calls += 1
            return "测量值为25 mm。"

    monkeypatch.setattr(pipeline, "Engine", Wrong)
    j = create(tmp_path, src="Sample thickness is 0.25 mm.")
    op = run(j)
    b = store.record(j)["blocks"][0]
    assert b["text"] == b["src"] and b["pending"] and store.job(j)["pending"] == 2
    assert store.products(j)[1]["draft"]
    store.edit(j, b["id"], "拒绝候选")
    assert store.job(j)["pending"] == 2
    store.edit(j, b["id"], "人工修订", "测量值为0.25 mm。")
    assert store.job(j)["pending"] == 1
    rev = store.job(j)["revision"]
    op.translate_one(b["id"], rev)
    assert store.record(j)["blocks"][0]["text"] == "测量值为0.25 mm。"
    store.edit(j, b["id"], "接受候选")
    assert store.record(j)["blocks"][0]["text"] == "测量值为25 mm。"
    assert store.job(j)["pending"] == 1


def test_tampered_source(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    j = create(tmp_path)
    op = run(j)
    previous = store.job(j)["latest"]
    store.original(j).write_bytes(b"corrupted test file")
    with pytest.raises(ValueError, match="原件"):
        op.export()
    assert store.job(j)["latest"] == previous


def test_failed_partial_retries_no_extra_calls(tmp_path, monkeypatch):
    class Broken(Fake):
        def translate(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 2:
                raise ValueError("模拟断开")
            return "翻译示例"

    import pymupdf as fitz

    path = tmp_path / "test.pdf"
    with fitz.open() as src:
        p = src.new_page()
        p.insert_text((45, 45), "First line")
        p.insert_text((45, 95), "Second line")
        src.save(path)
    j = store.create(path, dict(engine="hy-18", target="zh", mode="smart"))
    monkeypatch.setattr(pipeline, "Engine", Broken)
    with pytest.raises(ValueError):
        run(j)
    assert store.job(j)["done"] == 1
    assert store.job(j)["calls"] == 2
    monkeypatch.setattr(pipeline, "Engine", Fake)
    run(j)
    assert store.job(j)["calls"] == 3
    assert store.job(j)["done"] == 2
    assert store.record(j)["blocks"][0]["text"] == "翻译示例"


def test_page_selection():
    assert pipeline.page_range("1-3, 5，7", 8) == {0, 1, 2, 4, 6}
    for invalid in ["0", "6-4", "any", "12"]:
        with pytest.raises(ValueError):
            pipeline.page_range(invalid, 8)


def test_late_stop_preserves_finished_status(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    j = create(tmp_path)
    op = run(j)
    assert not store.request_stop(j, op.attempt)
    assert store.job(j)["state"] == "已完成"
    active = store.start(j, "翻译")
    assert not store.request_stop(j, op.attempt)
    assert store.request_stop(j, active)
    assert store.job(j)["state"] == "正在停止"
