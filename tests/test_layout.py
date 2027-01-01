import pymupdf as fitz
import pytest
from pypdf import PdfReader

from studio.documents import parse
from studio.layout import render
from studio.paths import digest
from studio.quality import accept
from studio.typesetting import wrap

from .samples import REPEAT, document, short


def populated(path):
    record = parse(path, "off")
    for b in record["blocks"]:
        if not b["preserve"]:
            accept(b, "测量项目")
    return record


def test_complex_order_and_cells(tmp_path):
    path = document(tmp_path / "复杂样本.pdf", variant=2)
    r = parse(path)
    items = r["blocks"]
    cells = [b for b in items if b.get("cell")]
    assert len(cells) == 28
    assert [b["src"] for b in cells if b.get("repeat_header")] == ["Specimen", "Measurement results"]
    assert sum(1 for b in items if b["src"] == REPEAT) == 2
    assert len({b["id"] for b in items}) == len(items)
    assert [b["id"] for b in parse(path)["blocks"]] == [b["id"] for b in items]

    def find(s):
        return next(i for i, b in enumerate(items) if b["src"].startswith(s))

    assert find("Left column ends") < find("Right column starts") < find("Table 2.")
    assert items[find("Intensity")]["preserve"]
    assert [v["src"] for v in items if v.get("cell") == [1, 4, 2]] == ["0.25", "0.25"]


def test_edit_same_text_smart_preserves_graph_and_links(tmp_path):
    path = document(tmp_path / "输入.pdf")
    sha = digest(path)
    r = populated(path)
    same = [b for b in r["blocks"] if b["src"] == REPEAT]
    accept(same[0], "相同条件测定")
    accept(same[1], "第二处已经过修改")
    folder, m = render(path, r, tmp_path, 3)
    assert digest(path) == sha
    assert not m["warnings"]
    for f in (folder / "mono.pdf", folder / "dual.pdf"):
        assert len(PdfReader(f).pages) == 2
        with fitz.open(f) as out:
            s = out[0].get_text()
            assert s.count("第二处已经过修改") == 1 and s.count("相同条件测定") == 1
            assert "E = mc²" in s and "0.25" in s
            assert len(out.get_toc()) == 2
    with fitz.open(path) as source, fitz.open(folder / "mono.pdf") as mono:
        assert mono[0].get_links()[0]["page"] == 1
        for clip in [(63, 567, 296, 724), (218, 464, 259, 495), (42, 235, 134, 264)]:
            assert (
                source[0].get_pixmap(clip=fitz.Rect(clip)).samples
                == mono[0].get_pixmap(clip=fitz.Rect(clip)).samples
            )


def test_strict_no_fit_is_explicit(tmp_path):
    src = short(tmp_path / "strict.pdf")
    record = populated(src)
    item = record["blocks"][0]
    accept(item, "保留全文的超长译文" * 150)
    folder, manifest = render(src, record, tmp_path, 12, mode="strict")
    assert item["id"] in manifest["overflow_blocks"]
    for key in ("mono", "dual"):
        with fitz.open(folder / (key + ".pdf")) as d:
            assert item["src"] in d[0].get_text()
            assert not any(list(p.annots()) for p in d)
            assert len(d) == 1
            coverage = manifest["outputs"][key]["coverage"]
            assert coverage["visible"] + 1 == coverage["expected"]
            assert [gap["block"] for gap in coverage["details"]] == [item["id"]]
            assert manifest["partial"] and manifest["draft"]
            assert not d[0].search_for("保留全文的超长译文")


@pytest.mark.parametrize("pair", ["repeat", "paragraph", "fixed"])
def test_legacy_layout_preserves_complete_overflow_in_record_only(pair, tmp_path):
    src = document(tmp_path / "continuation.pdf")
    rec = populated(src)
    tail = rec["blocks"][-1]
    accept(tail, "请继续阅读这一段，直到看见最后一句。" * 330 + "这就是最后一句。")
    folder, m = render(src, rec, tmp_path, 7, mode="reading", dual=pair)
    assert m["revision"] == 7
    for kind in ("mono", "dual"):
        details = m["outputs"][kind]
        assert set(details["locations"]) == {b["id"] for b in rec["blocks"]}
        assert set(details["origins"]) == {0, 1}
        with fitz.open(folder / (kind + ".pdf")) as pdf:
            assert len(pdf) == len(details["origins"])
            assert details["origins"][-1] == 1
            assert len(pdf) == 2 and details["origins"] == [0, 1]
            assert "这就是最后一句。" not in "".join(pdf[-1].get_text().split())
            assert tail["src"] in pdf[-1].get_text()
            assert not any(list(p.annots()) for p in pdf)
            assert m["partial"] and m["page_locked"] and m["dual_mode"] == "repeat"
            assert details["locations"][tail["id"]][0]["method"] == "overflow"
            entry = next(i for i in m["inventory"]["items"] if i["block"] == tail["id"])
            assert entry["translation"] == tail["text"] and tail["text"].endswith("这就是最后一句。")


def test_mixed_ocr(tmp_path):
    doc = document(tmp_path / "mixed.pdf", variant=1)
    parsed = parse(doc)
    assert [p["ocr"] for p in parsed["pages"]] == [False, False, True]
    assert any("125" in b["src"] and b.get("ocr") for b in parsed["blocks"])
    assert any("測定値" in b["src"] for b in parsed["blocks"])
    assert any("实验数据" in b["src"] for b in parsed["blocks"])


def test_wrap_roundtrip():
    t = "Source text 12.345 ± 0.1 mm。双语排版不遗漏文字。" + "A" * 106
    assert "".join(t.split()) == "".join("".join(wrap(t, 85, 10)).split())


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_rotation(tmp_path, angle):
    src = short(tmp_path / "short.pdf")
    path = tmp_path / "rotated.pdf"
    with fitz.open(src) as original:
        original[0].set_rotation(angle)
        original.save(path)
    data = populated(path)
    folder, manifest = render(path, data, tmp_path, 4)
    assert not manifest["warnings"]
    with (
        fitz.open(path) as original,
        fitz.open(folder / "mono.pdf") as mono,
        fitz.open(folder / "dual.pdf") as dual,
    ):
        assert mono[0].rotation == angle
        assert len(dual[0].search_for("测量项目")) == 2
        assert len(mono[0].search_for("测量项目")) == 2
        assert round(original[0].rect.width * 2) == round(dual[0].rect.width)
        assert round(original[0].rect.height) == round(dual[0].rect.height)


def test_output_failure_keeps_previous(tmp_path, monkeypatch):
    import studio.layout as module

    src = short(tmp_path / "doc.pdf")
    edit = populated(src)
    previous, _ = render(src, edit, tmp_path, 1)
    product = previous / "mono.pdf"
    sha = digest(product)
    real_write = module._write

    def fail_second(doc, path):
        if path.name == "dual.pdf":
            raise OSError("simulated second file failure")
        real_write(doc, path)

    monkeypatch.setattr(module, "_write", fail_second)
    with pytest.raises(OSError):
        render(src, edit, tmp_path, 2)
    assert not list(tmp_path.glob("r00002-*"))
    assert not list(tmp_path.glob(".writing-*"))
    assert digest(product) == sha


def test_scanned_grid_and_inset(tmp_path):
    src = document(tmp_path / "src.pdf", variant=1)
    with fitz.open(src) as d, fitz.open() as o:
        page = o.new_page(width=d[0].rect.width, height=d[0].rect.height)
        page.insert_image(page.rect, stream=d[0].get_pixmap(matrix=fitz.Matrix(2, 2)).tobytes("png"))
        pix = d[2].get_pixmap(matrix=fitz.Matrix(1.8, 1.8), clip=fitz.Rect(20, 30, 540, 320))
        a = o.new_page()
        a.insert_text((40, 55), "The following figure contains a scanned laboratory note.")
        a.insert_image(fitz.Rect(40, 230, 560, 520), stream=pix.tobytes("png"))
        o.save(tmp_path / "scan.pdf")
    r = parse(tmp_path / "scan.pdf")
    assert r["pages"][1]["partial_ocr"]
    assert any(b.get("cell") == [1, 4, 2] and "0.25" in b["src"] for b in r["blocks"])
    assert sum(b["page"] == 1 and not b["ocr"] for b in r["blocks"]) == 1
    assert sum(b["page"] == 1 and b["ocr"] for b in r["blocks"]) >= 3


def test_borderless_table(tmp_path):
    with fitz.open() as pdf:
        page = pdf.new_page()
        for i, row in enumerate(
            [("Group", "Length", "Mass"), ("Sample A", "1.35", "23.8"), ("Sample B", "1.64", "34.6")]
        ):
            for x, t in zip((77, 224, 370), row):
                page.insert_text((x, 110 + i * 26), t)
        pdf.save(tmp_path / "free.pdf")
    parsed = parse(tmp_path / "free.pdf")
    assert sum(bool(b.get("cell")) for b in parsed["blocks"]) == 9


@pytest.mark.parametrize(
    ("mode", "dual"),
    [("smart", "repeat"), ("reading", "paragraph"), ("reading", "repeat"), ("reading", "fixed")],
)
def test_navigation_rebuilt_after_continuations(tmp_path, mode, dual):
    original = document(tmp_path / "demo.pdf")
    path = tmp_path / "nav.pdf"
    with fitz.open(original) as d:
        p = d[0]
        area = p.search_for("Abstract")[0]
        note = p.add_highlight_annot(area)
        note.set_info(content="read this section")
        note.update()
        p.insert_link({"kind": fitz.LINK_URI, "uri": "https://example.org/summary", "from": area})
        p.insert_link(
            {"kind": fitz.LINK_GOTO, "to": fitz.Point(42, 344), "page": 1, "from": p.search_for("Results")[0]}
        )
        d.save(path)
    rec = populated(path)
    second = next(b for b in rec["blocks"] if b["page"] == 1 and b["src"].startswith("A second"))
    last = rec["blocks"][-1]
    accept(second, "阅读此段文字。" * 760)
    folder, m = render(path, rec, tmp_path, 1, mode, dual)
    for key in ["mono", "dual"]:
        details = m["outputs"][key]
        count = 1 if key == "mono" else 2
        first = details["origins"].index(1)
        end = details["locations"][last["id"]][0]["page"]
        with fitz.open(folder / (key + ".pdf")) as d:
            p = d[0]
            links = p.get_links()
            assert sum(link.get("uri") == "https://example.org/summary" for link in links) == count
            assert sum(link.get("page") == first for link in links) >= count
            assert any(link.get("page") == end for link in links)
            assert sum(a.info.get("content") == "read this section" for a in p.annots()) == count
            assert d.get_toc()[-1][2] == first + 1


def test_adjacent_columns_touching_heading_and_narrow_caption():
    from studio.documents import _arrange

    def block(x, y, x1, y1, kind="text", size=11):
        return {"rect": [x, y, x1, y1], "kind": kind, "size": size}

    left = [
        block(58, 67, 307, 120, "title", 24),
        block(58, 130, 306, 230),
        block(60, 250, 280, 275, "caption"),
    ]
    right = [block(306, 67, 530, 100), block(306, 115, 540, 209), block(307, 225, 527, 315, "title", 18)]
    result = _arrange(right + left, 612, 792)
    assert result == left + right
    assert [b["column"] for b in result] == [1] * 3 + [2] * 3


def test_multiple_cells_in_one_text_run(tmp_path):
    path = tmp_path / "shared_text_object.pdf"
    with fitz.open() as doc:
        p = doc.new_page()
        for x in (60, 180, 300, 420):
            p.draw_line((x, 65), (x, 130))
        for y in (65, 95, 130):
            p.draw_line((60, y), (420, y))
        # The first two headings are part of one continuous PDF line.
        p.insert_text((70, 85), "Alpha" + " " * 34 + "Beta", fontsize=10)
        p.insert_text((310, 85), "Gamma", fontsize=10)
        for x, t in zip((70, 190, 310), ("25", "31", "18")):
            p.insert_text((x, 116), t)
        doc.save(path)
    r = parse(path)
    assert [b["src"] for b in r["blocks"]] == ["Alpha", "Beta", "Gamma", "25", "31", "18"]
    assert [b["cell"] for b in r["blocks"][:3]] == [[1, 1, n] for n in range(1, 4)]
    for cell, name in zip(r["blocks"][:3], ("甲", "乙", "丙")):
        accept(cell, name)
    folder, m = render(path, r, tmp_path, 3)
    assert not m["warnings"]
    with fitz.open(folder / "mono.pdf") as out:
        assert len(out) == 1 and not any(list(p.annots()) for p in out)
        assert all(t not in out[0].get_text() for t in ("Alpha", "Beta", "Gamma"))
        for i, label in enumerate(("甲", "乙", "丙")):
            window = fitz.Rect(60 + 120 * i, 65, 180 + 120 * i, 95)
            assert label in out[0].get_textbox(window)
            assert ("25", "31", "18")[i] in out[0].get_textbox(window + (0, 30, 0, 35))
            entry = m["outputs"]["mono"]["locations"][r["blocks"][i]["id"]]
            assert len(entry) == 1 and entry[0]["method"] == "replace"
            assert window.contains(fitz.Rect(entry[0]["rect"]))
        assert m["coverage"]["expected"] == m["coverage"]["visible"] == 3


@pytest.mark.parametrize(
    ("media", "crop", "angle"),
    [
        ((0, 0, 612, 792), (0, 36, 576, 792), 0),
        ((0, 0, 600, 800), (18, 20, 570, 735), 90),
        ((10, 15, 610, 815), (30, 20, 581, 744), 0),
        ((-24, -15, 576, 785), (-1, 30, 569, 745), 270),
    ],
)
def test_asymmetric_page_crop(tmp_path, media, crop, angle):
    path = tmp_path / "cropped.pdf"
    with fitz.open() as d:
        p = d.new_page()
        p.set_mediabox(fitz.Rect(media))
        p.set_cropbox(fitz.Rect(crop))
        p.insert_text((98, 134), "Short description", fontsize=11)
        p.set_rotation(angle)
        d.save(path)
    record = populated(path)
    folder, m = render(path, record, tmp_path, 1)
    assert not m["warnings"]
    for key in ("mono", "dual"):
        with fitz.open(folder / (key + ".pdf")) as doc:
            area = doc[0].search_for("测量项目")[0]
            span = m["outputs"][key]["locations"][record["blocks"][0]["id"]][0]
            assert fitz.Rect(span["rect"]).intersects(area)
            if key == "mono":
                assert abs(area.y0 - record["blocks"][0]["rect"][1]) < 4
                assert doc[0].cropbox == fitz.Rect(crop)


@pytest.mark.parametrize("pair", ["repeat", "paragraph", "fixed"])
def test_unselected_pages_keep_geometry_ink_and_navigation(tmp_path, pair):
    src = tmp_path / "selection.pdf"
    with fitz.open() as doc:
        p = doc.new_page()
        p.insert_text((70, 70), "Please translate this part.")
        q = doc.new_page(width=440, height=340)
        q.insert_text((80, 100), "Unselected material")
        q.draw_line((20, 245), (416, 185), width=1.2)
        q.insert_link(
            {"kind": fitz.LINK_URI, "from": fitz.Rect(75, 85, 179, 110), "uri": "https://example.org/source"}
        )
        q.set_rotation(90)
        doc.save(src)
    from studio.pipeline import configure

    rec = configure(parse(src, "off"), dict(engine="hy-7", target="zh", source="en", pages="1"))
    accept(rec["blocks"][0], "仅翻译这个段落。")
    folder, result = render(src, rec, tmp_path, 4, mode="reading", dual=pair)
    assert result["coverage"]["expected"] == 1
    with (
        fitz.open(src) as original,
        fitz.open(folder / "mono.pdf") as mono,
        fitz.open(folder / "dual.pdf") as dual,
    ):
        assert original[1].rect == mono[-1].rect
        assert mono[-1].get_pixmap(annots=False).samples == original[1].get_pixmap(annots=False).samples
        assert "Unselected material" in mono[-1].get_text()
        assert len(mono[-1].get_links()) == 1
        assert len(dual[-1].get_links()) == 2
        assert dual[-1].get_text().count("Unselected material") == 2


@pytest.mark.parametrize("mode", ["smart", "reading"])
def test_rtl_is_not_reversed_or_counted_as_success(tmp_path, mode):
    src = tmp_path / "rtl.pdf"
    with fitz.open() as doc:
        doc.new_page().insert_text((60, 80), "Research article")
        doc.save(src)
    rec = parse(src, "off")
    rec["target"] = "ar"
    accept(rec["blocks"][0], "مقال علمي")
    folder, m = render(src, rec, tmp_path, 5, mode=mode)
    assert m["coverage"]["visible"] == 0 and m["coverage"]["gaps"] == [1]
    assert m["draft"] and any("文字方向" in w["reason"] for w in m["warnings"])
    with fitz.open(folder / "mono.pdf") as doc:
        assert "Research article" in doc[0].get_text()


@pytest.mark.parametrize(
    ("mode", "dual"), [("strict", "repeat"), ("smart", "repeat"), ("reading", "paragraph")]
)
def test_figure_label_on_original_plot_protects_lines(tmp_path, mode, dual):
    path = tmp_path / "figure.pdf"
    with fitz.open() as doc:
        p = doc.new_page()
        p.draw_rect((70, 110, 530, 360))
        p.draw_polyline([(74, 330), (174, 152), (242, 326), (500, 264)])
        p.insert_text((210, 160), "Peak label")
        p.insert_text((76, 412), "Figure 1. Spectrum of the two samples.")
        doc.save(path)
    rec = populated(path)
    block = next(b for b in rec["blocks"] if b["src"] == "Peak label")
    assert block["kind"] == "figure" and block["preserve"]
    accept(block, "峰标记")
    out, report = render(path, rec, tmp_path / "out", 1, mode, dual)
    assert not any("回读" in row["reason"] for row in report["warnings"])
    for name, data in report["outputs"].items():
        with fitz.open(out / data["file"]) as pdf, fitz.open(path) as doc:
            p = pdf[0]
            assert len(pdf) == len(doc) == 1 and data["coverage"]["notes"] == 0
            assert not list(p.annots())
            off = 0 if name == "mono" else doc[0].rect.width
            r = fitz.Rect(block["rect"]) + (off, 0, off, 0)
            assert "峰标记" in p.get_textbox(r + (-1, -2, 1, 2)) and "Peak label" not in p.get_textbox(r)
            assert p.get_text().count("Peak label") == int(name == "dual")
            for box in ((70, 110, 207, 360), (207, 173, 530, 360), (280, 110, 530, 173)):
                assert (
                    doc[0].get_pixmap(clip=box).samples
                    == p.get_pixmap(clip=fitz.Rect(box) + (off, 0, off, 0)).samples
                )
