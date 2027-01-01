from copy import deepcopy

import pymupdf as fitz
import pytest

from studio import artwork, figure_ocr, figures, inventory


def label(text, x=10, y=10, w=30, confidence=0.99):
    rect = [x, y, x + w, y + 7]
    return dict(
        src=text,
        text=text,
        rect=rect,
        lines=[rect],
        kind="figure",
        size=5,
        page=0,
        ocr=True,
        label_uncertain=confidence < 0.82,
        confidence=confidence,
        inside_art=True,
        preserve=True,
        legend_only=True,
        source_rows=[dict(text=text, rect=rect, origin="ocr", confidence=confidence)],
    )


def test_small_figure_refinement_needs_independent_text_and_geometry():
    rows = [
        label("Sulfonated"),
        label("spunodo", y=16, confidence=0.52),
        label("Sulfonated", x=60),
        label("compounds", x=60, y=16),
        label("H2O", y=40, confidence=0.56),
    ]
    original = deepcopy(rows)
    extra = [
        label("compounds", y=16),
        label("compounds", y=60),
        label("Unrelated", y=78),
        label("compounds", y=40),
        label("compounds", y=90, confidence=0.6),
    ]
    out = figure_ocr.refine(fitz.Rect(0, 0, 100, 100), rows, lambda _: extra, lambda: False)
    assert original == rows
    assert len(out) == 6 and out[-1]["detail"] == "补检"
    assert out[1]["detail"] == "复识" and out[1]["first"] == "spunodo" and out[1]["src"] == "compounds"
    assert out[4]["src"] == "H2O"
    assert figure_ocr.refine(fitz.Rect(0, 0, 100, 100), rows[:2], pytest.fail, lambda: False) == rows[:2]
    with pytest.raises(InterruptedError):
        figure_ocr.refine(fitz.Rect(0, 0, 100, 100), rows, pytest.fail, lambda: True)


def test_small_chart_detail_limit_and_fallback(monkeypatch):
    from studio import analysis

    with fitz.open() as doc:
        page = doc.new_page(width=300, height=1300)
        region = [0, 0, 250, 1220]
        rows = [label("compounds", y=10 + 140 * i) for i in range(9)]
        sampled = {tuple(region): rows}
        calls = []

        def extra(*args):
            calls.append(args[4])
            return []

        monkeypatch.setattr(analysis, "recognize", extra)
        blocks = []
        assert not figures.image_labels(page, blocks, [region], sampled, "auto", None, False, lambda: False)
        assert len(calls) == 4 and len(blocks) == len(rows)
        blocks.clear()

        def unavailable(*args):
            raise MemoryError

        monkeypatch.setattr(analysis, "recognize", unavailable)
        assert not figures.image_labels(page, blocks, [region], sampled, "auto", None, False, lambda: False)
        assert len(blocks) == len(rows)


def test_stacked_labels_bind_only_their_own_second_line():
    a, b = label("Sulfonated"), label("Nitrogenated", x=60)
    items = figure_ocr.group(
        [a, b, label("compounds", x=60, y=16), label("compounds", y=17), label("1.0%", y=25)]
    )
    assert [b["src"] for b in items] == ["Sulfonated compounds", "Nitrogenated compounds", "1.0%"]
    assert len(inventory.anchors(a, "sample")) == 2
    assert len(set(inventory.anchors(a, "sample") + inventory.anchors(b, "sample"))) == 4
    assert a["rect"][2] < b["rect"][0]
    assert not artwork.label_text(label("Muz-1r"))
    ambiguous = [label("Organic"), label("compounds", y=16), label("compounds", y=17)]
    assert len(figure_ocr.group(ambiguous)) == 3


@pytest.mark.parametrize("unit", ["", "-2", "-3", "1", "+1"])
def test_missing_or_other_exponent_is_never_inferred_from_axis_name(unit):
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((10, 26), "Wavenumber, cm", fontsize=10)
        if unit:
            page.insert_text((88, 21), unit, fontsize=5)
        b = label("Wavenumber,cm", x=10, y=20, w=78)
        figure_ocr.group([b], page)
        assert "⁻¹" not in b["src"] and "指数待核" in b["axis_term"] and b["label_uncertain"]


def test_raised_minus_and_one_have_separate_printed_evidence():
    with fitz.open() as doc:
        p = doc.new_page(width=150, height=90)
        p.insert_text((10, 35), "Raman shift, cm", fontsize=10)
        x = 10 + fitz.get_text_length("Raman shift, cm", fontsize=10)
        p.draw_rect(fitz.Rect(x + 1, 28, x + 3.4, 28.5), color=None, fill=(0, 0, 0))
        p.draw_rect(fitz.Rect(x + 5, 26.5, x + 5.5, 29.8), color=None, fill=(0, 0, 0))
        p.draw_rect(fitz.Rect(x + 4.2, 27, x + 5.1, 27.5), color=None, fill=(0, 0, 0))
        b = label("Ramanshift,", x=10, y=28, w=57)
        c = label("cm", x=66, y=28, w=x - 66)
        assert figure_ocr.group([b, c], p) == [b]
        assert b["src"] == "Raman shift, cm⁻¹" and b["axis_term"] == "拉曼位移，cm⁻¹"
        assert len(b["source_rows"]) == 2 and b["source_rows"][1]["exponent_rect"]


def test_document_term_limited_to_supported_doi_and_printed_composition():
    cfg = dict(target="zh")
    doi = "10.3390/min15090890"
    b = label("Sulfonated compounds")
    c = label("Sulfonated compounds (H₂S-C₁₃H₂₂S)")
    c.update(kind="cell", cell=[2, 3, 1])
    for row in (b, c):
        artwork.allow_label(row)
    figures.caption_terms([b, c], cfg, doi="10.1234/unrelated")
    figures.caption_terms([b], cfg, doi=doi)
    figures.caption_terms([b, c], dict(cfg, vocabulary="manual"), doi=doi)
    assert not b["text"] and not c["text"]
    manual = dict(b, exact_term="自选译法")
    locked = dict(b, locked=True, text="已有译法")
    figures.caption_terms([b, c, manual, locked], cfg, doi=doi)
    assert b["text"] == "含硫化合物" and "H₂S" in b["document_term"]["basis"]
    assert c["text"] == "含硫化合物（原文 sulfonated compounds） (H₂S-C₁₃H₂₂S)"
    assert manual["text"] == "自选译法" and locked["text"] == "已有译法"
