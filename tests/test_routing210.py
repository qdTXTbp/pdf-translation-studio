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


def test_recheck_legacy_science_without_mutating_text_or_history(tmp_path, monkeypatch):
    from studio import library
    from studio.quality import for_delivery

    from .test_tasks import create

    key = create(tmp_path, src="The mineral has space group P 4/nmm.")
    run0 = pipeline.JobRun(key, store.start(key, "准备"))
    blocks = run0.prepare()["blocks"]
    rev = store.next_pass(key, run0.attempt)
    for b in blocks:
        b.update(text="矿物的空间群为 P 4/纳米米。", issues=[])
        store.checkpoint(key, b, rev, run0.attempt, 0, 0)
    store.set_state(key, "已完成", "", run0.attempt)
    before = store.record(key)
    monkeypatch.setattr(pipeline, "Engine", lambda *_: pytest.fail("No model on reflow"))
    op = pipeline.JobRun(key, store.start(key, "试排"))
    folder, info = op.export()
    assert info["draft"] and info["coverage"]["visible"] == 0
    assert len(info["unresolved"]) == 2
    assert any("保存的机器译文" in w["reason"] for w in info["warnings"])
    with fitz.open(folder / "mono.pdf") as doc:
        assert "纳米" not in doc[0].get_text()
    assert store.record(key) == before
    assert library.collect(key, include_machine=True) == (0, 0)
    rows = library.reading_data(key)[2]
    assert [r["status"] for r in rows] == ["待确认", "待确认", "保留"]
    assert all("纳米" not in r["translation"] for r in rows)
    assert rows[-1]["source"] == rows[-1]["translation"] == "E = mc²"
    store.edit(key, blocks[0]["id"], "人工修订", "矿物空间群为 P 4/nmm。")
    after = for_delivery(store.record(key))
    assert after["blocks"][0]["text"] == "矿物空间群为 P 4/nmm。"
    assert not after["blocks"][0].get("recheck_warning")
    assert after["blocks"][1]["pending"] == "矿物的空间群为 P 4/纳米米。"
    with pytest.raises(InterruptedError):
        for_delivery(before, stop=lambda: True)


@pytest.mark.parametrize(
    ("english", "zh"),
    [
        ("The sample was collected in May.", "样本于5月采集."),
        ("Samples collected during March weighed 13 g.", "3月采集的样本重 13 g。"),
        ("In November an additional reading was taken.", "11月又读了一次。"),
    ],
)
def test_calendar_month_is_an_equivalent_not_an_extra_measurement(english, zh):
    assert not changes(english, zh)
    assert not changes(zh, english)


@pytest.mark.parametrize(
    ("english", "zh"),
    [
        ("The sample was collected in May.", "于6月采集。"),
        ("The sample was collected in May.", "于5月采集 5 枚。"),
        ("The sample was collected in May.", "样本值为 5。"),
        ("In May 3 samples were taken.", "3月采集了5个样本。"),
        ("May temperatures vary?", "5月气温变化吗？"),
        ("In May measure 5 mm.", "5月测量 6 mm。"),
        ("In May measure 5 mm.", "5月测量 5 μm。"),
    ],
)
def test_calendar_never_hides_changed_or_invented_number(english, zh):
    assert changes(english, zh)
