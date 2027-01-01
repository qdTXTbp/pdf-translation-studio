"""Test overflow against PDF text and navigation, not just the export manifest."""

from copy import deepcopy

import pymupdf as fitz
import pytest

from studio import layout, settings
from studio.paths import digest
from studio.quality import accept

from .samples import document
from .test_layout import populated


def test_migrate_layout_once(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    assert settings.snapshot(settings.preferences())["mode"] == "complete"
    for mode in ("smart", "strict"):
        settings.remember({"mode": mode})
        prefs = settings.preferences()
        assert prefs["mode"] == ("complete" if mode == "smart" else "strict")
        prefs["mode"] = mode
        settings.remember(prefs)
        assert settings.preferences()["mode"] == mode


def test_complete_overflow(tmp_path):
    path = document(tmp_path / "source.pdf")
    sha = digest(path)
    doc = populated(path)
    head = next(b for b in doc["blocks"] if not b.get("preserve"))
    cell = next(b for b in doc["blocks"] if b.get("cell"))
    tail = doc["blocks"][-1]
    for b, n in [(head, 260), (cell, 8), (tail, 36)]:
        accept(
            b,
            "".join(f"第{i}条测量 Fe²⁺ 和 𝛼 降低 3.5 wt.%。" for i in range(n))
            + "这是唯一末句"
            + b["id"][-4:],
        )
    before = deepcopy(doc)
    folder, m = layout.render(path, doc, tmp_path, 2)
    assert sha == digest(path) and doc == before
    assert m["continuation_pages"] >= 3 and not m["overflow_blocks"]
    assert {head["id"], cell["id"], tail["id"]} <= set(m["continued_blocks"])
    assert not m["partial"]
    assert m["outputs"]["mono"]["origins"] == m["outputs"]["dual"]["origins"]
    for name, out in m["outputs"].items():
        seq = out["origins"]
        assert sorted(seq) == seq and set(seq) == {0, 1}
        assert out["coverage"]["visible"] == out["coverage"]["expected"] > out["coverage"]["original_visible"]
        with fitz.open(folder / out["file"]) as pdf:
            assert len(pdf) == 2 + m["continuation_pages"]
            assert pdf.get_toc()[-1][2] == seq.index(1) + 1
            assert any(link.get("page") == seq.index(1) for link in pdf[0].get_links())
            for b in (head, cell, tail):
                spans = out["locations"][b["id"]]
                assert spans[-1]["method"] == "anchor"
                pieces = []
                for span in spans[:-1]:
                    assert span["method"] == "continuation"
                    p = pdf[span["page"]]
                    assert seq[p.number] == b["page"]
                    assert any(link.get("page") == seq.index(b["page"]) for link in p.get_links())
                    pieces.append(p.get_textbox(fitz.Rect(span["rect"]) + (-1, -2, 1, 2)))
                assert "".join("".join(pieces).split()) == "".join(b["text"].split())
            assert not any(list(pg.annots()) for pg in pdf)


def test_complete_no_extra_pages_and_cancel(tmp_path):
    path = document(tmp_path / "source.pdf")
    doc = populated(path)
    folder, m = layout.render(path, doc, tmp_path, 1, mode="complete")
    assert m["page_locked"] and m["continuation_pages"] == 0
    accept(doc["blocks"][-1], "很长的译文。" * 1000)
    cancelled = False

    def emit(i, n, status):
        nonlocal cancelled
        if "排入完整译文" in status:
            cancelled = True

    with pytest.raises(InterruptedError):
        layout.render(path, doc, tmp_path, 2, mode="complete", emit=emit, stop=lambda: cancelled)
    assert (folder / "mono.pdf").exists() and not list(tmp_path.glob(".writing-*"))
