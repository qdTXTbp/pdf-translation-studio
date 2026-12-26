import json

import pytest

from studio import library, pipeline, store, structure, worker

from .test_tasks import Fake, create, run


def ready(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    key = create(tmp_path)
    run(key)
    old = store.record(key)["blocks"]
    rev = store.edit(key, old[1]["id"], "人工修订", "已核准的译文")
    return key, store.record(key)["blocks"], rev


def test_structure_undo_and_race(tmp_path, monkeypatch):
    key, old, rev = ready(tmp_path, monkeypatch)
    new = structure.revise(key, 0, rev, "更正原文", old[0]["id"], src="The corrected sample.")
    rows = store.record(key)["blocks"]
    assert rows[0]["id"] == new and not rows[0]["text"] and rows[1:] == old[1:]
    with pytest.raises(ValueError):
        structure.revise(key, 0, rev, "下移", new)
    assert store.job(key)["revision"] == rev + 1
    store.undo(key)
    assert store.record(key)["blocks"] == old
    assert store.products(key)[1]["revision"] < store.job(key)["revision"]


def test_ocr_only_read(tmp_path, monkeypatch):
    key = create(tmp_path)
    monkeypatch.setattr(pipeline, "Engine", lambda *a: pytest.fail("network"))
    worker.execute(dict(op="read", job=key, attempt=store.start(key, "准备")), lambda *a: None, lambda: False)
    assert store.job(key)["revision"] == 1 and store.job(key)["calls"] == 0
    assert store.job(key)["state"] == "已暂停"
    old = store.record(key)
    monkeypatch.setattr(structure.documents, "_ocr", lambda page: [])
    with pytest.raises(ValueError):
        structure.revise(key, 0, 1, "重新识别")
    assert old == store.record(key)


def test_tmx_scopes_and_notes(tmp_path, monkeypatch):
    key, blocks, _ = ready(tmp_path, monkeypatch)
    library.describe(key, "<script>alert()</script>", "10.1111/x", "")
    library.annotate(key, 0, blocks[0]["id"], "test & <img>")
    assert library.collect(key) == (1, 0)
    assert library.collect(key) == (0, 0)
    prefs = store.job(key)["settings"]
    assert library.candidates(key, prefs, blocks[1])[0]["exact"]
    assert not library.candidates(key, dict(prefs, target="it"), blocks[1])
    assert not library.candidates("another", prefs, blocks[1])
    assert library.candidates("another", prefs, blocks[1], True)
    assert not library.candidates(key, prefs, dict(blocks[1], cell=[1, 1, 2]))
    path = tmp_path / "test.tmx"
    library.export_tmx(path, library.entries(key))
    assert library.import_tmx(path, "学术论文") == (1, 0)
    library.retire(key)
    assert not library.entries(key)
    assert not library.candidates(key, prefs, blocks[1], True)[0]["exact"]
    for ext in ("jsonl", "html", "md", "tsv"):
        txt = library.exchange(key, tmp_path, ext).read_text("utf8")
        assert blocks[1]["id"] in txt
        if ext == "html":
            assert "<script>" not in txt and "<img>" not in txt
        if ext == "jsonl":
            assert json.loads(txt.splitlines()[0])["page"] == 1


def test_merge_split(tmp_path, monkeypatch):
    key, blocks, rev = ready(tmp_path, monkeypatch)
    merged = structure.revise(key, 0, rev, "合并下段", blocks[0]["id"])
    assert len(store.record(key)["blocks"]) == len(blocks) - 1
    structure.revise(key, 0, rev + 1, "拆分", merged, src="1")
    assert [b["src"] for b in store.record(key)["blocks"]] == [b["src"] for b in blocks]
    store.undo(key)
    store.undo(key)
    assert store.record(key)["blocks"] == blocks


def test_three_columns_and_manual_direction_preserve_translation(tmp_path, monkeypatch):
    import pymupdf as fitz

    src = tmp_path / "three.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=600, height=800)
        page.insert_text(
            (60, 65), "A long full-width heading spanning all the columns of the article", fontsize=16
        )
        for i in range(3):
            for name, x in zip(("Left", "Centre", "Right"), (30, 222, 415)):
                page.insert_text((x, 122 + i * 19), f"{name} paragraph {i}.", fontsize=11)
        doc.save(src)
    monkeypatch.setattr(pipeline, "Engine", Fake)
    key = store.create(
        src,
        {
            "source": "en",
            "target": "zh",
            "engine": "argos-en-zh",
            "genre": "学术论文",
            "mode": "smart",
            "dual": "repeat",
        },
    )
    run(key)
    old = store.record(key)["blocks"]
    assert [b["column"] for b in old] == [0, 1, 1, 1, 2, 2, 2, 3, 3, 3]
    assert old[1]["column_bounds"][1] <= old[4]["rect"][0]
    rev = store.edit(key, old[4]["id"], "人工修订", "保留本文")
    before = store.record(key)["blocks"]
    selected = structure.revise(key, 0, rev, "反转栏序", old[1]["id"])
    assert selected == old[1]["id"]
    assert store.record(key)["blocks"] == before[:1] + before[7:] + before[4:7] + before[1:4]
    store.undo(key)
    assert store.record(key)["blocks"] == before


def test_memory_priority_is_opt_in_strict_and_reversible(tmp_path, monkeypatch):
    from .samples import short

    first, blocks, _ = ready(tmp_path, monkeypatch)
    library.collect(first)
    prefs = dict(store.job(first)["settings"], tm_scope="global")
    second = store.create(short(tmp_path / "copy.pdf"), prefs)
    monkeypatch.setattr(pipeline, "Engine", lambda *x: pytest.fail("unexpected model call"))
    run(second)
    assert store.job(second)["calls"] == 0
    block = store.record(second)["blocks"][0]
    assert block["text"] == blocks[1]["text"] and block["memory"]["origin"].startswith("人工确认")
    assert not block.get("confirmed")
    empty = dict(block, text="")
    assert library.strict_match(second, prefs, empty)
    for change in ({"tm_scope": "document"}, {"tm_scope": "off"}, {"source": "auto"}, {"genre": "其他"}):
        assert not library.strict_match(second, {**prefs, **change}, empty)
    for change in (
        {"cell": [1, 1, 3]},
        {"terms": [["Design", "测试"]]},
        {"risk": "OCR"},
        {"confirmed": True},
    ):
        assert not library.strict_match(second, prefs, {**empty, **change})
    library.add([(None, library.pair(prefs), prefs["genre"], "", empty["src"], "存在冲突", "TMX 候选")])
    assert not library.strict_match(second, prefs, empty)
    library.retire(None)
    assert library.strict_match(second, prefs, empty)
    library.retire(first)
    assert not library.strict_match(second, prefs, empty)
    assert store.record(second)["blocks"][0] == block


def test_machine_candidate_is_not_verification(tmp_path, monkeypatch):
    key, blocks, _ = ready(tmp_path, monkeypatch)
    prefs = dict(store.job(key)["settings"], tm_scope="document")
    b = dict(blocks[0], text="")
    for target in ("设计原则 999", "设计原则"):
        library.add(
            [(key, library.pair(prefs), prefs["genre"], library.context(b), b["src"], target, "机器候选")]
        )
        assert not library.strict_match(key, prefs, b)
        library.retire(key)
    library.add(
        [
            (
                key,
                library.pair(prefs),
                prefs["genre"],
                library.context(b),
                b["src"],
                "设计原则 999",
                "人工确认 · r2",
            )
        ]
    )
    assert not library.strict_match(key, prefs, b)
    library.retire(key)
    library.collect(key, include_machine=True)
    store.edit(key, blocks[0]["id"], "确认译文", "设计原则")
    # The second paragraph has a different, confirmed target for this same source.
    assert library.collect(key) == (1, 1)
    assert not library.strict_match(key, prefs, b)


def test_review_resumes_only_unfinished_risks(tmp_path, monkeypatch):
    from .samples import short

    log = []

    class Review(Fake):
        def __init__(self, settings, *args):
            super().__init__(settings, *args)
            self.name = settings["engine"]

        def translate(self, src, *args, **kwargs):
            self.calls += 1
            log.append(self.name)
            return "设计原则 1" if self.name == "hy-18" else "新版设计原则 1"

    monkeypatch.setattr(pipeline, "Engine", Review)
    key = store.create(
        short(tmp_path / "review.pdf", "Design principle 1"),
        dict(
            engine="hy-18",
            review_engine="hy-3-7",
            target="zh",
            genre="普通文档",
            source="en",
            mode="smart",
            dual="repeat",
        ),
    )
    op = pipeline.JobRun(key, store.start(key, "准备"), stop=lambda: "hy-3-7" in log)
    with pytest.raises(InterruptedError):
        op.run()
    store.set_state(key, "已暂停")
    run(key)
    assert log == ["hy-18", "hy-3-7", "hy-3-7"]
    assert all(
        b.get("second_opinion") and b["text"] == "设计原则 1"
        for b in store.record(key)["blocks"]
        if not b.get("preserve")
    )


def test_local_citations_are_staged_and_scoped(tmp_path):
    p = tmp_path / "Zotero.json"
    p.write_text(
        json.dumps(
            [
                dict(
                    title="Optics",
                    DOI="https://doi.org/10.9999/test",
                    id="http://zotero.org/users/12/items/ABC12345",
                ),
                dict(
                    title="Methods",
                    uri="https://www.zotero.org/groups/34/items/ABC12345",
                    attachments=[{"path": "not-opened"}],
                ),
                dict(title="Microscope", id="file:///item", DOI="javascript:alert(1)"),
                dict(id=12),
            ]
        ),
        encoding="utf-8",
    )
    items = library.citations(p)
    assert items == [
        ("Optics", "10.9999/test", "zotero://select/library/items/ABC12345"),
        ("Methods", "", "zotero://select/groups/34/items/ABC12345"),
        ("Microscope", "", ""),
    ]
    assert library.ZOTERO.fullmatch("zotero://open-pdf/library/items/ABCDEFGH?page=2&annotation=BBCC1122")
    for value in (
        "zotero://select/path/../../item",
        "https://example.org",
        "zotero://select/library/items/ABC12345?arg=malformed",
    ):
        with pytest.raises(ValueError, match="Zotero"):
            library.describe("x", "", "", value)
    p.write_text("null")
    with pytest.raises(ValueError):
        library.citations(p)


def test_navigation_uses_original_outline_and_lazy_source_evidence(qtbot):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QTreeWidget, QVBoxLayout, QWidget

    from studio import outline

    src = "XRD at 2θ = 25°. Compare Fig. 2."
    b = dict(
        id="k",
        src=src,
        page=0,
        kind="caption",
        source_rows=[dict(text=src, rect=[0, 1, 2, 3], origin="ocr", confidence=0.97)],
    )
    info = dict(page=1, id="next", src="Pressure", cell=(2, 1, 3), kind="cell", repeat_header=True)
    record = dict(pages=[{}, {}], toc=[[1, "Methods", 1], [2, "Results", 2], [1, "Wrong destination", 7]])
    assert list(outline.chapters(record)) == [(0, ("Methods",)), (1, ("Methods", "Results"))]
    assert "XRD" in outline.label_for(b) and "跨页表头" in outline.label_for(info)
    assert [k for k, v in outline.regions([b, info])] == ["图表题注", "表 2"]
    parts, lines = outline.evidence(b)
    assert len(parts) == 2 and "25" in parts[0]["protected"]["数值"] and lines[0][0] == "OCR 97%"
    assert all(src[x["start"] : x["end"]] == x["text"] for x in parts)
    r = SimpleNamespace(
        data=record,
        value=dict(name="sample", revision=3),
        idx=0,
        by_page={0: ["k"], 1: ["next"]},
        blocks={"k": b, "next": info},
        current="k",
    )
    w = QWidget()
    qtbot.addWidget(w)
    events = []
    outline.populate(QVBoxLayout(w), r, lambda *a: events.append(a))
    tree = w.findChild(QTreeWidget)
    node = tree.currentItem()
    assert node.text(1) == src and not node.childCount()
    node.setExpanded(True)
    assert node.childCount() == 3
    tree.setCurrentItem(node.child(0))
    tree.itemActivated.emit(node.child(0), 0)
    assert events == [(0, "k")]
