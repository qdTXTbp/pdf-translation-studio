"""Synthetic multi-layer scans with a cropped ink image and hidden OCR."""

from __future__ import annotations

import pymupdf as fitz
import pytest

from studio import documents, pipeline, scans, store, worker
from studio.typesetting import make_plan, wrap
from studio.visibility import measure

from .test_desktop import window
from .test_tasks import Fake

TEXT = (
    "The field samples were recorded over a period of time.",
    "We compared the two materials under similar conditions.",
    "The published data were checked independently by readers.",
    "The measured sample has a uniform colour and texture.",
)


def layered(tmp_path):
    path = tmp_path / "Layered study.pdf"
    with fitz.open() as original, fitz.open() as doc:
        base = original.new_page(width=400, height=500)
        sheet = doc.new_page(width=400, height=500)
        sheet.insert_image(sheet.rect, pixmap=base.get_pixmap())
        for i, line in enumerate(TEXT):
            base.insert_text((42, 96 + i * 14), line, fontsize=11)
        crop = fitz.Rect(32, 65, 370, 260)
        sheet.insert_image(crop, pixmap=base.get_pixmap(matrix=fitz.Matrix(2, 2), clip=crop))
        for i, line in enumerate(TEXT):
            sheet.insert_text((42, 96 + i * 14), line, fontsize=11, render_mode=3)
        doc.save(path)
    return path


def found(page):
    return [
        dict(rect=[41, 86 + i * 14, 345, 99 + i * 14], size=10, src=s, ocr=True, risk="")
        for i, s in enumerate(TEXT)
    ]


@pytest.mark.parametrize("eid", ["deepseek", "argos-en-zh", "hy-18", "hy-7"])
def test_shared_scan_path_produces_visible_pdf(tmp_path, monkeypatch, eid):
    path = layered(tmp_path)
    assert worker.inspect_files([str(path)])[0]["scans"] == 1
    monkeypatch.setattr(documents, "_ocr", found)
    monkeypatch.setattr(pipeline, "Engine", Fake)
    opts = dict(engine=eid, source="auto", target="zh", ocr="auto", genre="学术论文", skip_review=True)
    key = store.create(path, opts)
    pipeline.JobRun(key, store.start(key, "准备")).run()
    rec = store.record(key)
    assert rec["pages"][0]["layered"] and rec["pages"][0]["ocr"]
    assert not rec["pages"][0]["images"]
    assert " ".join(b["src"] for b in rec["blocks"]) == " ".join(TEXT)
    assert all(b["kind"] != "figure" and b["ocr"] and not b["preserve"] for b in rec["blocks"])
    folder, m = store.products(key)
    assert not m["coverage_alert"] and m["coverage"]["visible"] == len(rec["blocks"])
    for key, offset in (("mono", 0), ("dual", 400)):
        with fitz.open(folder / (key + ".pdf")) as pdf:
            page = pdf[0]
            assert "设计原则" in page.get_text(clip=fitz.Rect(offset, 0, offset + 400, 500))
            # A strip through the last original line must be paper white,
            # independent of the visibility of the new extracted text.
            strip = page.get_pixmap(clip=(offset + 120, 126, offset + 245, 140))
            assert min(strip.samples) >= 245


def test_ocr_disabled_uses_hidden_words_but_masks_print(tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "_ocr", lambda page: pytest.fail("disabled OCR ran"))
    rec = documents.parse(layered(tmp_path), "off")
    assert rec["pages"][0]["backdrop"] and not rec["pages"][0]["ocr"]
    assert any(b["ocr"] and not b["preserve"] for b in rec["blocks"])


def test_ocr_failure_retains_usable_native_rows(tmp_path, monkeypatch):
    def unavailable(page):
        raise RuntimeError("missing model")

    monkeypatch.setattr(documents, "_ocr", unavailable)
    rec = documents.parse(layered(tmp_path))
    assert rec["pages"][0]["warnings"]
    assert TEXT[1] in " ".join(b["src"] for b in rec["blocks"])
    assert all(b["kind"] != "figure" for b in rec["blocks"])


def test_merge_uses_native_spaces_without_duplicating_print():
    hidden = [
        {"src": "Mineral sample", "rect": [1, 1, 80, 12]},
        {"src": "Another line", "rect": [1, 16, 80, 26]},
    ]
    found_rows = [{"src": "Mineralsample", "rect": [1, 1, 80, 12]}]
    rows = scans.combine_layers(hidden, found_rows)
    assert [v["src"] for v in rows] == ["Mineral sample", "Another line"]
    assert found_rows[0]["src"] == "Mineralsample"


def test_multiple_lines_in_a_ruled_cell_have_independent_spaces():
    common = dict(bound=[0, 0, 100, 62], cell=[1, 1, 1], kind="cell", size=9, backdrop=True)
    blocks = [
        dict(
            common,
            id=str(i),
            src="Source",
            text="译文",
            rect=[10, y, 90, y + 11],
            lines=[[10, y, 90, y + 11]],
        )
        for i, y in enumerate((4, 18, 32))
    ]
    occupied = []
    for b in blocks:
        plan = make_plan(b, blocks, dict(w=120, h=80), False, occupied)
        assert plan and fitz.Rect(plan["rect"]).intersects(b["rect"])
        assert all(not fitz.Rect(plan["rect"]).intersects(rect) for rect in occupied)
        occupied.append(fitz.Rect(plan["rect"]))


def test_page_label_does_not_hide_missing_caption():
    blocks = {
        "h": dict(src="Article", text="论文", page=0, kind="title"),
        "c": dict(
            src="Fig. 1. The first experiment and the control.",
            text="图 1　实验与对照。",
            page=0,
            kind="caption",
        ),
    }
    mapping = {"h": [{"method": "replace"}], "c": [{"method": "note"}]}
    check = measure([{}], blocks, mapping, [], "zh")
    assert check["gaps"] == [1] and check["visible"] == 1 and check["notes"] == 1
    mapping["c"][0]["method"] = "replace"
    check = measure([{}], blocks, mapping, [("c", "译文回读异常")], "zh")
    assert check["gaps"] == [1]
    assert not measure([{}], blocks, mapping, [], "zh")["gaps"]
    assert not measure([dict(skip=True)], blocks, mapping, [], "zh")["expected"]


def test_no_content_scan_is_not_a_success_even_with_skip(tmp_path, monkeypatch):
    path = layered(tmp_path)
    # Simulate a page without a hidden or recognizable text layer.
    monkeypatch.setattr(documents, "_text_lines", lambda page, cells, raw=None: [])
    monkeypatch.setattr(documents, "_ocr", lambda page: [])
    key = store.create(path, dict(engine="hy-18", target="zh", skip_review=True))
    pipeline.JobRun(key, store.start(key, "准备")).run()
    m = store.products(key)[1]
    assert m["draft"] and m["coverage"]["gaps"] == [1]
    assert store.job(key)["state"] == "待校对"


def test_reopen_old_scan_does_not_call_a_provider(qtbot, tmp_path, monkeypatch):
    path = layered(tmp_path)
    key = store.create(path, dict(engine="hy-18", source="auto", target="zh"))
    attempt = store.start(key, "准备")
    store.ensure_original(key)
    monkeypatch.setattr(documents, "_ocr", found)
    rec = documents.parse(path)
    rec["pages"][0].pop("backdrop")
    rec["blocks"] = [
        dict(rec["blocks"][0], id=str(n), kind="figure", src=line, text=line, preserve=True)
        for n, line in enumerate(TEXT)
    ]
    store.seed(key, rec, store.job(key)["settings"], attempt)
    store.set_state(key, "已完成", "", attempt)
    assert store.legacy_scan(key, 1)
    w = window(qtbot)
    w.show_task(key)
    history = w.pages["history"]
    assert history.rescan.isVisible() and "误判" in history.alert.text()
    assert history.list.item(0, 1).text() == "疑似漏译"
    history.filter.choose("已完成")
    assert not history.jobs
    history.filter.choose("疑似漏译")
    assert history.current()["id"] == key
    called = []
    monkeypatch.setattr(w.home, "add", lambda paths, **kw: called.append((paths, kw)))
    history.rescan.click()
    assert called == [([str(store.original(key))], {"rescan": True, "original_name": path.name})]
    assert not w.queue.active and len(store.all_jobs()) == 1
    assert store.job(store.create(store.original(key), {}))["name"] == path.name


def test_punctuation_does_not_break_numbers_and_units():
    for width in (70, 85, 112, 135):
        rows = wrap("上述样品（16，20）的离子半径为 0.78 Å。", width, 10)
        assert any("16" in s for s in rows) and any("0.78 Å" in s for s in rows)
        assert not any(s[0] in "，。）" for s in rows if s)
