import pymupdf as fitz
import pytest

from studio import pipeline, store, worker
from studio.quality import changes

from .test_tasks import Fake, run


def test_retry_only_failed_pages_without_calling_other_pages(tmp_path, monkeypatch):
    path = tmp_path / "retry.pdf"
    with fitz.open() as doc:
        for word in ("First", "Second", "Third"):
            p = doc.new_page()
            p.insert_text((45, 45), word + " heading")
            p.insert_text((45, 100), word + " paragraph")
        doc.save(path)
    key = store.create(path, dict(engine="hy-18", target="zh", mode="smart"))

    class Broken(Fake):
        def translate(self, s, *a, **kw):
            self.calls += 1
            if "Second" in s or s.startswith("Third paragraph"):
                raise ValueError("空译文")
            return "可用译文"

    monkeypatch.setattr(pipeline, "Engine", Broken)
    run(key)
    initial = store.record(key)["blocks"]
    assert store.failed_pages(key) == {1: 2, 2: 1}
    store.edit(key, initial[2]["id"], "人工修订", "人工确认的标题")
    assert store.failed_pages(key) == {1: 1, 2: 1}
    called = []

    class Fixed(Fake):
        def translate(self, s, *a, **kw):
            self.calls += 1
            called.append(s)
            return "独立重试译文"

    monkeypatch.setattr(pipeline, "Engine", Fixed)
    worker.execute(
        dict(op="translate", job=key, attempt=store.start(key, "准备"), failed_pages=[1]),
        lambda *_: None,
        lambda: False,
    )
    assert called == ["Second paragraph"]
    saved = store.record(key)["blocks"]
    assert saved[0] == initial[0] and saved[5] == initial[5]
    assert saved[2]["text"] == "人工确认的标题" and saved[3]["text"] == "独立重试译文"
    assert store.failed_pages(key) == {2: 1}
    with pytest.raises(ValueError, match="有效页码"):
        pipeline.JobRun(key, store.start(key, "准备")).run(failed_pages=[])
    assert len(called) == 1


@pytest.mark.parametrize(
    "src,txt",
    [
        ("The unstable crystal is opaque.", "不稳定的晶体不透明。"),
        ("No discontinuity was found.", "未发现不连续性。"),
        ("Neither feldspar nor quartz was present.", "既不存在长石，也不存在石英。"),
        ("The grains were unidentified.", "颗粒未鉴定。"),
        ("Regardless of temperature, the material was anhydrous.", "无论温度如何，材料均为无水物。"),
    ],
)
def test_scientific_qualifiers_are_matched(src, txt):
    assert not changes(src, txt)


@pytest.mark.parametrize(
    "src,txt",
    [
        ("The phase was unstable.", "该相稳定。"),
        ("The crystal is anhydrous.", "晶体未鉴定。"),
        ("The intensity decreased.", "记录了强度。"),
        ("The stable phase.", "不稳定的相。"),
        ("No discontinuity was found.", "检测到不连续性。"),
        ("The sample was not opaque.", "样品不透明。"),
    ],
)
def test_safety_qualifier_or_trend_not_omitted(src, txt):
    assert changes(src, txt)


def test_second_opinion_routes_abstract_symbol_term_and_long_sentences():
    for src in ("Abstract. A mineral.", "未知 XRD", "Several samples contained α", "Long clause, " * 50):
        assert pipeline.review_reasons(dict(kind="text", src=src))
    assert not pipeline.review_reasons(dict(kind="text", src="A simple paragraph."))
