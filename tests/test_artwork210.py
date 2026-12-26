from copy import deepcopy

import pymupdf as fitz
import pytest

from studio import artwork, documents, layout, pipeline
from studio.quality import accept
from studio.typesetting import _margin_notes

from .samples import document


def test_art_is_never_sent_to_any_engine(tmp_path, monkeypatch):
    src = document(tmp_path / "art.pdf")
    record = documents.parse(src, "off")
    settings = dict(engine="deepseek", target="zh", source="en", auto_fix=False)
    pipeline.configure(record, settings)
    art = [b for b in record["blocks"] if artwork.protected(b)]
    assert {b["src"] for b in art} >= {"No visible cracks", "Intensity", "Specimen", "Uniform"}
    assert all(b["text"] == b["src"] and b["preserve"] for b in art)
    assert any(b["src"].startswith("Figure 1.") and not b["preserve"] for b in record["blocks"])
    # Pre-upgrade task interrupted before translating its table.
    for b in art:
        b.update(text="", preserve=False)
    record["blocks"] = art
    runner = object.__new__(pipeline.JobRun)
    runner.settings = dict(settings, review_engine="hy-7")
    runner.key = "test"
    runner.stop = lambda: False
    monkeypatch.setattr(runner, "prepare", lambda: record)
    monkeypatch.setattr(pipeline.store, "ensure_original", lambda *_: src)
    monkeypatch.setattr(pipeline.store, "record", lambda *_: record)
    monkeypatch.setattr(pipeline, "Engine", lambda *_: pytest.fail("protected text reached engine"))
    blocks, rev = runner._translate_document(None)
    runner.second_pass(blocks, rev)
    with pytest.raises(ValueError, match="图表"):
        runner.translate_one(art[0]["id"], 1)


@pytest.mark.parametrize(
    "mode,dual",
    [
        ("smart", "repeat"),
        ("strict", "repeat"),
        ("reading", "repeat"),
        ("reading", "fixed"),
        ("reading", "paragraph"),
    ],
)
def test_old_and_new_table_and_art_in_all_exports(tmp_path, mode, dual):
    src = document(tmp_path / "table.pdf", variant=2)
    record = documents.parse(src, "off")
    for b in record["blocks"]:
        if artwork.protected(b):
            b.update(preserve=False, text="旧机译", pending="图表危险候选")
        else:
            if not b.get("preserve"):
                accept(b, "这是完整的图表外说明。")
    first = next(b for b in record["blocks"] if b["src"] == "No visible cracks")
    accept(first, "表内没有观察到裂纹")
    original = deepcopy(record)
    folder, info = layout.render(src, record, tmp_path, 2, mode, dual, skip_review=True, use_candidates=True)
    assert record == original
    assert info["protected_art"] >= 28 and info["artwork_notes"] == [first["id"]]
    for side, output in info["outputs"].items():
        with fitz.open(src) as original_doc, fitz.open(folder / output["file"]) as doc, fitz.open() as spread:
            text = " ".join(page.get_text() for page in doc)
            assert "旧机译" not in text and "危险候选" not in text
            assert "No visible cracks" in text and "Intensity" in text
            if mode != "reading" or side == "dual" and dual == "fixed":
                assert "表内没有观察到裂纹" not in text
                assert any("表内没有观察到裂纹" in a.info["content"] for a in doc[0].annots())
                shift = original_doc[0].rect.width if side == "dual" else 0
                # Match the sub-pixel origin of the A4 right pane exactly.
                reference = original_doc[0]
                if shift:
                    target = spread.new_page(width=2 * shift, height=reference.rect.height)
                    target.show_pdf_page(reference.rect + (shift, 0, shift, 0), original_doc, 0)
                    reference = target
                for clip in ((45, 347, 547, 525), (63, 567, 296, 724)):
                    window = fitz.Rect(clip) + (shift, 0, shift, 0)
                    before = reference.get_pixmap(clip=window)
                    after = doc[0].get_pixmap(clip=window)
                    assert before.samples == after.samples
            else:
                assert "表内没有观察到裂纹" in text


def test_full_bleed_image_is_not_obscured_by_note_icon():
    with fitz.open() as doc:
        page = doc.new_page(width=150, height=120)
        page.draw_rect(page.rect, color=None, fill=(0.15, 0.6, 0.95))
        before = page.get_pixmap(annots=True).samples
        entry = {"reason": "图表"}
        block = dict(src="Key", text="图例", kind="figure", rect=[5, 5, 80, 21])
        _margin_notes(page, [(block, entry)], [page.rect])
        assert entry.get("sidebar_only")
        assert "图例" in next(page.annots()).info["content"]
        assert before == page.get_pixmap(annots=True).samples
