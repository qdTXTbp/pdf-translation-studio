from pathlib import Path

import pymupdf as fitz

from studio import analysis, documents, worker


def fourth(tmp_path):
    font = Path("C:/Windows/Fonts/arial.ttf")
    if not font.exists():
        font = tmp_path / "test.ttf"
        font.write_bytes(fitz.Font("notos").buffer)
    out = tmp_path / "encoding.pdf"
    with fitz.open() as doc:
        for i in range(4):
            page = doc.new_page()
            if i < 3:
                page.insert_text((50, 60), "Valid text on a normal first page.")
            else:
                page.insert_text(
                    (50, 60),
                    "Research measurements under constant conditions",
                    fontfile=str(font),
                    fontname="Custom",
                )
                doc.xref_set_key(page.get_fonts()[-1][0], "ToUnicode", "null")
        doc.save(out)
    return out


def test_fourth_page_and_ocr_identity(tmp_path, monkeypatch):
    path = fourth(tmp_path)
    check = worker.inspect_files([str(path)])[0]
    assert check["scans"] == 1 and check["risks"][3]["unknown"] > 10
    calls = []

    def detect(page):
        calls.append(page.number)
        return [
            dict(
                src="Research measurements under constant conditions",
                rect=[50, 48, 300, 65],
                size=11,
                ocr=True,
            )
        ]

    monkeypatch.setattr(documents, "_ocr", detect)
    monkeypatch.setattr(analysis, "model_id", lambda: "model-A")
    for sha in ("a", "a", "b"):
        rec = documents.parse(path, cache=(tmp_path, sha))
        assert rec["pages"][3]["analysis"] == check["risks"][3]
        assert rec["blocks"][-1]["ocr"]
    assert calls == [3, 3]
    monkeypatch.setattr(analysis, "model_id", lambda: "model-B")
    documents.parse(path, cache=(tmp_path, "b"))
    documents.parse(path, spec="1-3")
    assert calls == [3, 3, 3]
    monkeypatch.setattr(documents, "_ocr", lambda page: [])
    failed = documents.parse(path)
    assert failed["blocks"][-1]["preserve"] and failed["pages"][3]["warnings"]


def test_cjk_and_blank():
    with fitz.open() as doc:
        p = doc.new_page()
        assert analysis.analyze(p).labels == ["空白"]
        p.insert_text((50, 60), "堇青石与矿物的光学性质", fontname="china-s")
        p.set_rotation(90)
        result = analysis.analyze(p)
        assert result.route == "native" and "旋转" in result.labels
        assert analysis.uncovered(result.witnesses, [])


def test_unprinted_layer_not_sent(tmp_path):
    from studio import pipeline

    path = tmp_path / "nothing.pdf"
    with fitz.open() as d:
        p = d.new_page()
        p.insert_text((50, 50), "Only present in the hidden text layer.", render_mode=3)
        d.save(path)
    result = worker.inspect_files([str(path)])[0]
    assert "无图隐藏文字" in result["risks"][0]["labels"]
    rec = pipeline.configure(documents.parse(path), dict(engine="hy-18", source="en", target="zh"))
    assert rec["pages"][0]["warnings"]
    assert rec["blocks"][0]["preserve"] and rec["blocks"][0]["issues"]
    assert rec["blocks"][0]["source_rows"][0]["origin"] == "hidden"


def test_hidden_text_over_blank_not_used(tmp_path, monkeypatch):
    path = tmp_path / "blank.pdf"
    with fitz.open() as d:
        p = d.new_page()
        p.insert_image(p.rect, pixmap=p.get_pixmap())
        p.insert_text((50, 50), "Hidden content with no printed evidence.", render_mode=3)
        d.save(path)
    monkeypatch.setattr(documents, "_ocr", lambda page: [])
    rec = documents.parse(path)
    assert rec["blocks"][0]["preserve"] and "墨迹" in rec["blocks"][0]["risk"]


def test_repeated_boxes_do_not_overstate_source_coverage():
    witnesses = [[0, 0, 100, 10], [0, 80, 250, 90]]
    lines = [[0, 0, 20, 10]] * 10 + [[0, 77, 220, 95]]
    assert analysis.uncovered(witnesses, [{"lines": lines}]) == [witnesses[0]]
