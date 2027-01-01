from copy import deepcopy

import pymupdf as fitz
import pytest

from studio import artwork, documents, layout, pipeline
from studio.quality import accept

from .samples import document


def test_legacy_art_is_never_sent_to_any_engine(tmp_path, monkeypatch):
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
    assert info["protected_art"] >= 28 and info["artwork_labels"] == [first["id"]]
    for side, output in info["outputs"].items():
        with fitz.open(src) as original_doc, fitz.open(folder / output["file"]) as doc, fitz.open() as spread:
            text = " ".join(page.get_text() for page in doc)
            assert "旧机译" not in text and "危险候选" not in text
            assert "No visible cracks" in text and "Intensity" in text
            assert len(doc) == len(original_doc) == 2 and output["origins"] == [0, 1]
            label = output["locations"][first["id"]][0]
            assert label["method"] == "replace" and label["page"] == 0
            assert "表内没有观察到裂纹" in text
            assert not any(list(p.annots()) for p in doc)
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
                import numpy as np

                original = np.frombuffer(before.samples, np.uint8).reshape(before.height, before.width, 3)
                final = np.frombuffer(after.samples, np.uint8).reshape(after.height, after.width, 3)
                roi = (fitz.Rect(label["rect"]) | fitz.Rect(label["source_rect"])) + (-1, -2, 1, 2)
                y, x = np.nonzero(np.any(original != final, axis=2))
                assert all(
                    roi.contains(fitz.Point(int(u) + before.x, int(v) + before.y)) for u, v in zip(x, y)
                )


def test_native_label_on_flat_background_moves_in_place(tmp_path):
    src = tmp_path / "full.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=150, height=120)
        page.draw_rect(page.rect, color=None, fill=(0.15, 0.6, 0.95))
        page.insert_text((10, 17), "Key")
        doc.save(src)
    record = documents.parse(src, "off")
    record["pages"][0].update(bitmaps=[[0, 0, 150, 120]])
    b = record["blocks"][0]
    b.update(kind="figure", art_label=True)
    accept(b, "图例")
    folder, manifest = layout.render(src, record, tmp_path, 7)
    assert manifest["outputs"]["mono"]["locations"][b["id"]][0]["method"] == "replace"
    with fitz.open(src) as original, fitz.open(folder / "mono.pdf") as out:
        assert not any(list(p.annots()) for p in out)
        assert len(out) == 1 and "图例" in out[0].get_text() and "Key" not in out[0].get_text()
        for clip in ((0, 23, 150, 120), (40, 0, 150, 23)):
            assert original[0].get_pixmap(clip=clip).samples == out[0].get_pixmap(clip=clip).samples
