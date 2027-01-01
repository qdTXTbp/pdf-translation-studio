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


def test_sparse_bad_font_isolated_from_reliable_page(tmp_path, monkeypatch):
    path = tmp_path / "mixed-encoding.pdf"
    font = Path("C:/Windows/Fonts/arial.ttf")
    if not font.exists():
        font = tmp_path / "test.ttf"
        font.write_bytes(fitz.Font("notos").buffer)
    with fitz.open() as d:
        p = d.new_page()
        for i in range(6):
            p.insert_text(
                (40, 55 + 22 * i), "The specimens were examined repeatedly using optical microscopy."
            )
        p.insert_text((40, 244), "Sample ABC", fontfile=str(font), fontname="NoMap")
        d.xref_set_key(p.get_fonts()[-1][0], "ToUnicode", "null")
        d.save(path)
    check = worker.inspect_files([str(path)])[0]
    assert check["risks"][0]["route"] == "region"

    def detect(page, clip):
        assert clip[1] > 200
        return [dict(src="Sample ABC", rect=clip, confidence=0.99, size=11, ocr=True)]

    monkeypatch.setattr(documents, "_ocr", detect)
    rec = documents.parse(path)
    assert rec["pages"][0]["partial_ocr"]
    assert sum(b["ocr"] for b in rec["blocks"]) == 1
    assert all(not b["preserve"] for b in rec["blocks"] if "microscopy" in b["src"])
    disabled = documents.parse(path, "off")
    assert disabled["blocks"][-1]["preserve"] and disabled["blocks"][-1]["source_unverified"]
    assert all(not b["preserve"] for b in disabled["blocks"] if "microscopy" in b["src"])


def test_disconnected_overbars_do_not_form_a_giant_illustration():
    with fitz.open() as doc:
        page = doc.new_page()
        shape = page.new_shape()
        for x, y in ((280, 140), (150, 240), (280, 408)):
            shape.draw_line((x, y), (x + 5, y))
        shape.finish(width=0.5, closePath=False)
        shape.commit()
        page.insert_text((160, 310), "This sentence is body text.", fontsize=9)
        page.insert_text((125, 450), "Ltest = Lmechanical+Lwring+Lplaten phase-Lblock phase .", fontsize=6)
        blocks, page_data = documents.extract(page, "off")
        assert page_data["images"] == []
        assert len(page_data["strokes"]) == 3
        assert not blocks[0]["preserve"]
        assert blocks[1]["kind"] == "formula" and blocks[1]["preserve"]


def test_inset_requires_language_instead_of_axis_ticks():
    def rows(labels):
        return [dict(src=label, rect=[45, 20 + i * 22, 250, 38 + i * 22]) for i, label in enumerate(labels)]

    assert not documents._prose_inset(
        rows(["Standard uncertainty", "1.5", "0.9", "0.3", "Nominal Length (inches)"])
    )
    assert documents._prose_inset(
        rows(["Scanned page", "The sample was collected in May.", "The total length is 125 mm."])
    )


def test_overflow_preserves_existing_annotation_without_adding_any():
    from studio.typesetting import replace

    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((70, 100), "Measurement")
        page.insert_text((240, 100), "Different text")
        page.add_text_annot((3, 90), "Previous")
        blocks, meta = documents.extract(page, "off")
        for b in blocks:
            b.update(text="超长译文" * 60)
        mapping = replace(page, blocks, meta, True)
        assert len(mapping) == 2
        assert all(v[0]["method"] == "overflow" for v in mapping.values())
        markers = [a.rect for a in page.annots()]
        assert len(markers) == 1
        assert next(page.annots()).info["content"] == "Previous"
        assert all(not r.intersects(fitz.Rect(b["rect"])) for r in markers for b in blocks)
        assert all(not r.intersects(other) for i, r in enumerate(markers) for other in markers[i + 1 :])
