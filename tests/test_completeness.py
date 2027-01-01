"""Offline fixtures. No real translation endpoint, personal library or paid request."""

from copy import deepcopy
from pathlib import Path

import pymupdf as fitz
import pytest

from studio import documents, engines, layout, pipeline, quality, settings, store, worker
from studio.export_policy import project
from studio.paths import digest, read

from .samples import short
from .test_tasks import Fake


def _job(tmp_path, **overrides):
    src = short(tmp_path / "paper.pdf", "The paper has two sentences.")
    cfg = dict(
        settings.snapshot(settings.defaults()),
        engine="hy-18",
        source="en",
        target="zh",
        skip_review=True,
        use_candidates=True,
        ocr="off",
    )
    cfg.update(overrides)
    return store.create(src, cfg)


def _run(data):
    return worker.execute(data, lambda *_: None, lambda: False)


def test_preference_is_strict_persistent_and_independent(tmp_path):
    assert not settings.preferences()["always_use_machine"]
    p = settings.preferences()
    p["always_use_machine"] = True
    settings.remember(p)
    one = settings.snapshot(settings.preferences())
    one.update(skip_review=False)
    assert settings.snapshot(settings.preferences())["skip_review"]
    assert one["use_candidates"] and not one["skip_review"]
    for value in (False, "False", 1, None):
        p["always_use_machine"] = value
        settings.remember(p)
        assert not settings.preferences()["always_use_machine"]


def test_candidate_policy_keeps_edits_and_does_not_sign_for_user():
    rows = [
        dict(
            id=str(i),
            src="Source",
            page=0,
            rect=[10, 10, 28, 20],
            kind="text",
            text="Source",
            pending="可用译文",
        )
        for i in range(7)
    ]
    rows[0].update(confirmed=True, text="人工稿")
    rows[1].update(locked=True, text="锁定稿")
    rows[2].update(text="现有译文")
    rows[3].update(error="重试失败")
    rows[4].update(pending="⟦F1⟧损坏")
    rows[5].update(confirmed=True)
    rows[6].update(locked=True)
    saved = dict(target="zh", pages=[{}], blocks=rows)
    before = deepcopy(saved)
    view, report = project(saved, False, True)
    assert saved == before
    assert [b["text"] for b in view["blocks"]] == [
        "人工稿",
        "锁定稿",
        "现有译文",
        "可用译文",
        "Source",
        "Source",
        "Source",
    ]
    assert report["missing"] == ["4"] and report["candidates_used"] == ["3"]
    assert not view["blocks"][3].get("confirmed") and view["blocks"][3]["delivery_error"]


def test_hundred_blocks_both_pdfs_keep_every_candidate_and_recover_one(tmp_path):
    src = tmp_path / "hundred.pdf"
    with fitz.open() as doc:
        for p in range(5):
            sheet = doc.new_page(width=585, height=810)
            for n in range(20):
                sheet.insert_text(
                    (46, 54 + 36 * n), f"Sample {p * 20 + n + 1:03} showed a decline in band intensity."
                )
        doc.save(src)
    record = documents.parse(src, "off")
    record["target"] = "zh"
    assert len(record["blocks"]) == 100
    for n, b in enumerate(record["blocks"], 1):
        if n == 100:
            b.update(error="模拟失败", issues=["翻译失败"])
        elif n >= 96:
            b.update(text=b["src"], pending=f"样品{n:03}的谱带强度降低。", issues=["待核查"])
        else:
            b.update(text=f"样品{n:03}的谱带强度降低。", issues=[])
    for n in (99, 100):
        before = deepcopy(record)
        folder, m = layout.render(src, record, tmp_path, n, skip_review=True, use_candidates=True)
        assert record == before and len(m["candidates_used"]) == 4
        assert m["review_skipped"] and len(m["missing"]) == 100 - n
        assert m["partial"] == (n == 99)
        for key, out in m["outputs"].items():
            assert out["coverage"]["visible"] == n and out["coverage"]["expected"] == 100
            assert out["coverage"]["full_rate"] == n / 100
            with fitz.open(folder / out["file"]) as pdf:
                text = "".join(
                    "".join(
                        p.get_text(
                            clip=fitz.Rect(
                                p.rect.width / 2 if key == "dual" else 0, 0, p.rect.width, p.rect.height
                            )
                        ).split()
                    )
                    for p in pdf
                )
                assert text.count("样品") == n
                assert all(text.count(f"样品{i:03}的谱带强度降低。") == 1 for i in range(1, n + 1))
                assert not any(list(p.annots()) for p in pdf)
        if n == 99:
            assert m["missing_items"][0]["page"] == 5
            quality.accept(record["blocks"][-1], "样品100的谱带强度降低。")


def test_unstarted_and_live_snapshots_never_publish_or_start_an_engine(tmp_path, monkeypatch):
    key = _job(tmp_path)
    data = dict(op="snapshot", source_job=key, save_to=str(tmp_path))
    monkeypatch.setattr(pipeline, "Engine", lambda *_: pytest.fail("unexpected translation"))
    original = store.job(key)
    first = Path(_run(data)["saved_to"])
    assert digest(next(first.glob("*.pdf"))) == digest(original["source"])
    assert read(first / "校对清单.json")["status"] == "未翻译"
    assert store.job(key) == original
    attempt = store.start(key, "准备")
    rec = pipeline.JobRun(key, attempt).prepare()
    rev = store.next_pass(key, attempt)
    row = rec["blocks"][0]
    row.update(text=row["src"], pending="候选译文", issues=["未确认"])
    store.checkpoint(key, row, rev, attempt, 0, 0)
    before = store.job(key)
    for _ in range(2):
        saved = Path(_run(data)["saved_to"])
        m = read(saved / "校对清单.json")
        assert m["early_export"] and m["partial"] and m["candidates_used"] == [row["id"]]
        assert m["checkpoint"]["revision"] == rev
        assert m["missing"] == [rec["blocks"][1]["id"]]
        assert all(c["visible"] == 1 for c in m["coverage"].values())
        assert store.job(key) == before and not store.editions(key)
    assert saved.name.endswith("(2)")


def test_only_missing_targets_and_save_again_without_model(tmp_path, monkeypatch):
    key = _job(tmp_path)
    attempt = store.start(key, "准备")
    doc = pipeline.JobRun(key, attempt).prepare()
    good, missing = [b for b in doc["blocks"] if not b["preserve"]]
    good.update(text=good["src"], pending="已保留的候选")
    store.checkpoint(key, good, store.next_pass(key, attempt), attempt, 0, 0)
    missing.update(text=missing["src"])
    store.checkpoint(key, missing, store.next_pass(key, attempt), attempt, 0, 0)
    assert store.missing_pages(key) == {0: 1}
    monkeypatch.setattr(pipeline, "Engine", Fake)
    result = _run(
        dict(op="translate", job=key, attempt=attempt, missing_pages=[0], save_to=str(tmp_path / "missing"))
    )
    assert result["save_error"] and result["edition"]
    assert store.job(key)["calls"] == 1 and store.record(key)["blocks"][0] == good
    assert not store.missing_pages(key)
    monkeypatch.setattr(pipeline, "Engine", lambda *_: pytest.fail("save retry must not translate"))
    saved = _run(dict(op="copy_saved", source_job=key, edition=result["edition"], save_to=str(tmp_path)))
    assert len(list(Path(saved["saved_to"]).glob("*.pdf"))) == 2
    assert len(store.editions(key)) == 1


def test_budget_stop_publishes_partial_only_when_requested(tmp_path, monkeypatch):
    class Limited(Fake):
        def translate(self, *args, **kw):
            if self.calls:
                raise engines.BudgetExhausted("请求预算已用尽")
            self.calls += 1
            return "有疑点的机译 42"

    monkeypatch.setattr(pipeline, "Engine", Limited)
    key = _job(tmp_path, call_limit=1)
    saved = _run(dict(op="translate", job=key, attempt=store.start(key, "准备"), save_to=str(tmp_path)))
    assert saved["missing_count"] == 1 and store.job(key)["state"] == "已暂停"
    assert "请求预算" in store.job(key)["message"] and store.job(key)["calls"] == 1
    assert store.products(key)[1]["coverage"]["visible"] == 1


def test_sample_science_pairs_and_context():
    assert not quality.changes("The intensity declined.", "强度降低。")
    assert "比较方向" in quality.changes("The intensity declined.", "强度升高。")
    assert "数值与单位配对" in quality.changes("70 °C for 2 min", "2 °C 持续 70 min")
    assert "可能性" in quality.changes("It may be stable.", "它是稳定的。")
    assert "观察范围" in quality.changes("No identifiable fluid inclusions were found.", "不存在流体包裹体。")
    assert "样品编号" in quality.changes("GRR262 and CIT6359", "GRR262 和 CIT6859")
    assert documents.joined(["the spec-", "trum d-", "d and GRR571-", "B"]) == "the spectrum d-d and GRR571-B"
    for hy in (True, False):
        msg = engines._prompt(
            "GRR262 was heated at 70 °C.", "zh", [], hy, "论文", False, "【正文】\nprevious"
        )
        content = msg[-1]["content"]
        assert all(t in content for t in ("正文", "只读语境", "受保护内容", "previous"))
        assert "单元格" not in content
