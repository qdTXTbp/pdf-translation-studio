from copy import deepcopy

import pymupdf as fitz
import pytest

from studio import (
    artwork,
    documents,
    inventory,
    layout,
    outline,
    pipeline,
    quality,
    references,
    settings,
    store,
    structure,
    visibility,
)
from studio.export_policy import needs_translation, project


def block(source="Source text", text="", key="a", p=0):
    rect = [35, 45, 380, 60]
    return dict(
        id=key,
        page=p,
        rect=rect,
        lines=[rect],
        source_rows=[dict(rect=rect, text=source, origin="pdf")],
        src=source,
        text=text,
        preserve=False,
        issues=[],
        kind="text",
        size=11,
        color=0,
        terms=[],
    )


class Model:
    pair = None

    def __init__(self, *answers):
        self.answers = iter(answers)
        self.questions = []

    def translate(self, source, terms, retry=False, context=""):
        self.questions.append((source, retry, context))
        return next(self.answers)


@pytest.mark.parametrize(
    "src,target,after,problem",
    [
        (
            "The sample was heated at 70 °C for 2 min.",
            "样品在 2 °C 下加热 70 min。",
            "样品在 70 °C 下加热 2 min。",
            "数值与单位配对",
        ),
        ("The light intensity declined.", "光强升高。", "光强降低。", "比较方向"),
        ("The result may be stable.", "结果稳定。", "结果可能稳定。", "可能性"),
        (
            "We recorded the new spectrum.",
            "We recorded the new spectrum.",
            "我们记录了新的光谱。",
            "残留未译句",
        ),
    ],
)
def test_focused_retry_preserves_both_neighbours(src, target, after, problem):
    b = block("The sample was red. " + src + " The results agree.")
    old = "样品为红色。" + target + "结果一致。"
    engine = Model(old, after)
    pipeline._translate(b, dict(target="zh", prefer_complete=True), engine)
    assert len(engine.questions) == 2
    source, retry, context = engine.questions[1]
    assert source == src and retry and problem in context and target in context
    assert b["text"] == "样品为红色。" + after + "结果一致。" and not b.get("pending")
    assert b["auto"][-1][:2] == [old, b["text"]]


def test_unchanged_sentence_still_exported_and_remains_retryable():
    b = block("The sample was red. We recorded the new spectrum.")
    partial = "样品为红色。We recorded the new spectrum."
    engine = Model(partial, "We recorded the new spectrum.")
    pipeline._translate(b, dict(target="zh", prefer_complete=True), engine)
    assert needs_translation(b, "zh")
    view, meta = project(dict(target="zh", blocks=[b], pages=[{}]), True, True)
    assert view["blocks"][0]["text"] == partial and meta["partial"] and meta["missing"] == ["a"]
    c = visibility.measure([{}], {"a": b}, {"a": [dict(method="replace")]}, [], "zh")
    assert c["visible"] == 0 and c["details"][0]["reason"] == "残留未译句"
    b["confirmed"] = True
    assert not needs_translation(b, "zh")


def test_readable_duplicate_is_a_warning_not_a_veto():
    repeated = "同一测量条件下结果相近。" * 5
    b = block()
    b["pending"] = repeated
    view, meta = project(dict(target="zh", blocks=[b], pages=[{}]), True, True)
    assert view["blocks"][0]["text"] == repeated and not meta["missing"]
    assert meta["unresolved"] == ["a"] and not b["issues"]


def test_split_stays_one_unit_until_all_parts_are_present():
    old = block("First row. Second row.")
    first = block("First row.", "第一行")
    first["id"] = "b"
    first["rect"] = [35, 45, 380, 52]
    second = block("Second row.", "", "c")
    second["rect"] = [35, 52, 380, 60]
    new = dict(meta={}, blocks=[first, second])
    inventory.map_revision(dict(meta={}, blocks=[old]), new, "source", "拆分")
    rows = {r["id"]: r for r in new["blocks"]}
    assert first["coverage_id"] == second["coverage_id"] and first["previous_ids"] == second["previous_ids"]
    where = {"b": [dict(method="replace")], "c": [dict(method="continuation")]}
    c = visibility.measure([{}], rows, where, [], "zh")
    assert c["visible"] == 0 and c["expected"] == 1 and c["details"][0]["block"] == "c"
    second["text"] = "第二行"
    c = visibility.measure([{}], rows, where, [], "zh")
    assert c["visible"] == 1 and c["expected"] == 1 and c["original_visible"] == 0
    assert visibility.measure([{}], {}, {}, [], "zh")["full_rate"] is None


def test_cross_page_revisions_and_undo_do_not_strand_any_source(tmp_path):
    src = tmp_path / "seam.pdf"
    with fitz.open() as pdf:
        for y, s in [
            (644, "The optical intensity of all minerals was recorded at"),
            (82, "different temperatures in the laboratory."),
        ]:
            pdf.new_page(width=500, height=740).insert_text((40, y), s, fontsize=11)
        pdf.save(src)
    prefs = dict(settings.snapshot(settings.defaults()), source="en", target="zh", ocr="off")
    key = store.create(src, prefs)
    rec = documents.parse(store.ensure_original(key), "off")
    pipeline.configure(rec, prefs)
    a, b = rec["blocks"]
    assert b["joined_to"] == a["id"] and artwork.read_only(b)
    store.seed(key, rec, prefs, store.start(key, "准备"))
    store.set_state(key, "已暂停")
    new = structure.revise(key, 0, 1, "更正原文", a["id"], src=a["src"].replace("optical", "observed"))
    head, tail = store.record(key)["blocks"]
    assert head["id"] == tail["joined_to"] == new and len(head["segments"]) == 2
    structure.revise(key, 1, 2, "更正原文", b["id"], src="a variety of temperatures.")
    head, tail = store.record(key)["blocks"]
    assert not head.get("segments") and not tail.get("joined_to")
    assert head["src"] == a["segments"][0]["src"] and store.missing_pages(key) == {0: 1, 1: 1}
    store.undo(key)
    assert store.record(key)["blocks"][1]["joined_to"] == new
    store.undo(key)
    assert store.record(key)["blocks"][1]["joined_to"] == a["id"]


def test_unreadable_glyph_keeps_legible_prose_but_never_hidden_text():
    b = block("The charge of Fe� cannot be determined.")
    b.update(source_unverified=True, preserve=True, text=b["src"])
    hidden = deepcopy(b)
    hidden["source_rows"][0]["origin"] = "hidden"
    pipeline._readable_part(b)
    pipeline._readable_part(hidden)
    assert not b["preserve"] and "□" in b["src"] and b["force_flow"]
    assert hidden["preserve"] and not hidden.get("unverified_original")
    assert needs_translation(b, "zh") and not needs_translation(hidden, "zh")
    b["text"] = "Fe□ 的电荷无法确定。"
    assert inventory.unclassified([dict(w=500, h=600)], {0: [b]})[0]["reason"] == "来源文字未核实"
    glyph = block("Fe⁺ absorption")
    glyph["source_rows"][0].update(
        font_evidence=[dict(offset=2, font="ABC", symbol="⁺", code=1, rect=glyph["rect"])]
    )
    assert structure.without_recovery(glyph) == "Fe� absorption"
    assert outline.evidence(glyph)[1][-1][0] == "字形还原"
    glyph["src"] = "Changed"
    assert not structure.without_recovery(glyph)


def test_printed_doi_wrap_is_linked_without_losing_the_original(tmp_path):
    url = "https://doi.org/10.1234/M.4-9"
    assert references.printed_doi(". Journal. https://doi. org/10. 1234/M. 4-9 (in German).") == url
    for bad in (
        "https://doi.org.evil/10.1234/foo",
        "https://doi.org/10.1234/file additional prose",
        "doi:10.1234/x",
    ):
        assert not references.printed_doi(bad)
    src = tmp_path / "references.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((45, 70), "Smith, A. (1999) Optical spectra of crystals. Journal. " + url + ".")
        pdf.save(src)
    doc = documents.parse(src, "off")
    doc["blocks"][0]["kind"] = "references"
    references.prepare(doc, {0})
    b = doc["blocks"][0]
    assert b["reference"]["doi"] == url
    b["text"] = "晶体的光谱"
    folder, m = layout.render(src, doc, tmp_path, 1)
    for out in m["outputs"].values():
        assert out["navigation"]["printed_dois"] == 1
        assert not out["navigation"]["missing_uris"]
        with fitz.open(folder / out["file"]) as pdf:
            assert any(link.get("uri") == url for page in pdf for link in page.get_links())
            assert not any(list(p.annots()) for p in pdf)


def test_table_labels_are_eligible_but_data_and_ink_stay_protected():
    b = block("Wavelength")
    b.update(kind="figure", preserve=True, text=b["src"])
    assert artwork.label_text(b)
    artwork.allow_label(b)
    box = fitz.Rect(b["rect"])
    assert artwork.safe_label(b, {}, [box], [])
    assert not artwork.safe_label(b, dict(bitmaps=[list(box)]), [box], [])
    assert not artwork.safe_label(b, {}, [box], [box])
    assert not artwork.safe_label(dict(b, rotated=True), {}, [box], [])
    for text in ("E⊥c", "Ni₂O₃", "76 ppm", "GRR571-B", "Fe³⁺", "CIT6359"):
        assert not artwork.label_text(dict(b, src=text))


def test_axis_terms_match_the_right_panel_without_globally_replacing_start_end():
    from studio import figures

    members = []
    for j, base in enumerate((0, 200)):
        for x, y, t in [
            (93, 85, "Wavelength,nm"),
            (-12, 40, "Absorbance"),
            (57, 15, "Start"),
            (69, 15, "End"),
        ]:
            b = block(t, key=str(len(members)))
            b.update(
                figure=7, art_label=True, rotated=t == "Absorbance", rect=[base + x, y, base + x + 8, y + 10]
            )
            members.append(b)
    panels = figures._spectrum_panels(members, fitz.Rect(-15, 0, 400, 100))
    assert [len(p["labels"]) for p in panels] == [4, 4]
    assert members[5]["panel"] == "右图"
    outside = block("Start")
    figures.caption_terms([*members, outside], dict(target="zh", vocabulary="manual"))
    assert not any(b["text"] for b in members)
    members[-1]["exact_term"] = "终点"
    figures.caption_terms([*members, outside], dict(target="zh"))
    assert [b["text"] for b in members[:4]] == ["波长 / nm", "吸光度", "初始", "终态"]
    assert members[-1]["text"] == "终点" and not outside["text"]


def test_offline_recovery_retains_the_whole_word_and_chemical_dot():
    from studio.engines import _protect, _recover
    from studio.inference import _unknown_source

    pieces = ["▁two", "▁cord", "ier", "ite", "▁crystals"]
    assert _unknown_source(pieces, [0.1, 0.2, 0.6, 0.1, 0], []) == "cordierite"
    assert _unknown_source(pieces, [0.1, 0.2, 0.6, 0.1, 0], [("cordierite", "堇青石")]) == "堇青石"
    assert _unknown_source(pieces, [0.2] * 5, []) == "□"
    assert _unknown_source(["53", "▁", "Å"], [0, 0.1, 0.9], []) == "Å"
    formula = "(Mg,Fe)2Al4Si5O18·nH2O"
    marked, objects = _protect("Composition " + formula + ".")
    assert objects == [formula] and _recover(marked, objects) == "Composition " + formula + "."
    assert quality.changes(formula, formula.replace("·", "-"))


def test_unresolved_word_preserves_partial_text_without_a_false_success():
    b = block("A crystal contains an uncertain quantity.")
    b.update(pending="该晶体含有<unk>组分。", issues=["有未知词"])
    rec = dict(blocks=[b], pages=[{}], target="zh")
    view, manifest = project(rec, True, True)
    out = view["blocks"][0]
    assert out["text"] == "该晶体含有□组分。" and out["force_flow"]
    assert manifest["missing"] == [b["id"]] and manifest["partial"]
    assert needs_translation(b, "zh") and "<unk>" in b["pending"]
    check = visibility.measure([{}], {"a": out}, {"a": [dict(method="continuation")]}, [], "zh")
    assert check["expected"] == 1 and check["visible"] == 0


def test_damaged_api_formula_keeps_the_narration_and_a_gap(monkeypatch):
    import httpx

    from studio import engines

    client = httpx.Client

    def respond(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "我们测得了吸收强度。"}}]})

    monkeypatch.setattr(
        engines.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw)
    )
    monkeypatch.setattr(engines.credentials, "get", lambda *args: "mock")
    b = block("We measured the intensity of NaCl.")
    cfg = dict(
        target="zh",
        engine="openai",
        endpoint="http://127.0.0.1:9611/v1",
        model="test",
        prefer_complete=True,
        qps=100,
    )
    with engines.Engine(cfg) as model:
        pipeline._translate(b, cfg, model)
        assert model.calls == 2
    assert "□" in b["pending"] and "吸收强度" in b["pending"]
    assert needs_translation(b, "zh") and not b.get("confirmed")
    plain, summary = project(dict(blocks=[b], pages=[{}], target="zh"), True, True)
    assert summary["partial"] and plain["blocks"][0]["text"] == b["pending"]


def test_gap_list_opens_the_right_draft_and_only_queues_the_selected_page(qtbot, tmp_path, monkeypatch):
    from studio.outputs import Editions, GapList

    from .test_desktop import window
    from .test_tasks import create

    w = window(qtbot)
    uid = create(tmp_path)
    op = pipeline.JobRun(uid, store.start(uid, "准备"))
    record = op.prepare()
    block = next(b for b in record["blocks"] if not b["preserve"])
    op.export(skip_review=True, use_candidates=True)
    edition = Editions(w, w, uid)
    qtbot.addWidget(edition)
    gaps = GapList(edition)
    qtbot.addWidget(gaps)
    assert gaps.items[0]["page"] == 1 and block["src"] in gaps.detail.toPlainText()
    assert gaps.retry.isEnabled() and gaps.mono.isEnabled() and gaps.dual.isEnabled()
    sent = []
    monkeypatch.setattr(w.queue, "append", sent.append)
    gaps.translate()
    assert sent == [dict(op="translate", job=uid, missing_pages=[0])]
    gaps.open_editor()
    assert w.current == "review" and w.get_page("review").current == block["id"]
