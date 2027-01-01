from copy import deepcopy

import numpy as np
import pymupdf as fitz
import pytest

from studio import chart_labels, figure_ocr, figures, journal, journal_tables, journal_type, layout


def mark(src, txt, box, *, rotated=False):
    return dict(
        id=src,
        src=src,
        text=txt,
        initial=txt,
        rect=list(box),
        lines=[list(box)],
        page=0,
        kind="figure",
        size=10,
        ocr=True,
        legend_only=True,
        art_label=True,
        rotated=rotated,
        inside_art=True,
        preserve=False,
        journal=True,
        source_rows=[dict(text=src, rect=list(box), origin="ocr", confidence=0.97)],
        issues=[],
        terms=[],
        conflicts=[],
    )


def rgb(page, rect, scale=3):
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=fitz.Rect(rect), alpha=False, annots=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)


def bitmap(tmp_path):
    path = tmp_path / "plot.pdf"
    with fitz.open() as original, fitz.open() as outer:
        page = original.new_page(width=360, height=340)
        page.draw_rect((25, 20, 330, 252), color=None, fill=(0.97, 0.94, 0.89))
        page.draw_polyline(
            [(55, 182), (120, 114), (185, 155), (220, 72), (294, 100)], color=(0.05, 0.25, 0.9), width=1
        )
        page.draw_line((52, 37), (52, 216))
        page.draw_line((52, 216), (315, 216))
        page.insert_text((41, 162), "Absorbance", rotate=90, fontsize=10)
        page.insert_text((146, 239), "Time, min", fontsize=10)
        page.insert_text((226, 144), "Start", color=(0.04, 0.22, 0.80), fontsize=10)
        page.insert_text((223, 165), "10.27", fontsize=10)
        page.insert_text((145, 228), "270", fontsize=9)
        params = [
            ("Absorbance", "吸光度", True),
            ("Time, min", "时间 / min", False),
            ("Start", "初始", False),
        ]
        items = [mark(src, dst, page.search_for(src)[0], rotated=rot) for src, dst, rot in params]
        canvas = outer.new_page(width=360, height=340)
        canvas.insert_image(canvas.rect, pixmap=page.get_pixmap(matrix=fitz.Matrix(4, 4)))
        outer.save(path)
    meta = dict(w=360, h=340, journal=True, images=[[25, 20, 330, 252]], warnings=[])
    return path, dict(blocks=items, pages=[meta], journal=True, target="zh")


@pytest.mark.parametrize("mode", ["smart", "strict", "reading"])
def test_bitmap_label_on_same_page_keeps_data_and_curve(tmp_path, mode):
    path, record = bitmap(tmp_path)
    saved = deepcopy(record)
    dest, report = layout.render(path, record, tmp_path, 1, mode, "paragraph", continuation=True)
    assert record == saved
    assert report["page_locked"] and report["dual_mode"] == "repeat"
    assert not report["overflow_blocks"] and report["coverage"]["visible"] == 3
    for name, out in report["outputs"].items():
        with fitz.open(path) as src, fitz.open(dest / out["file"]) as pdf:
            assert len(pdf) == len(src) == 1 and not list(pdf[0].annots())
            offset = 0 if name == "mono" else 360
            assert pdf[0].rect.width == 360 + offset
            # Render both whole media boxes. A renderer may resample a clipped image
            # differently depending on the previous clip in the pixmap cache.
            frame = rgb(src[0], src[0].rect)
            spread = rgb(pdf[0], pdf[0].rect)
            if offset:
                assert np.array_equal(frame, spread[:, : offset * 3])
            translated = spread[:, offset * 3 :]
            for b in record["blocks"]:
                (loc,) = out["locations"][b["id"]]
                assert loc["method"] == "replace" and loc["journal_role"] == "chart_label"
                spot = fitz.Rect(b["rect"]) + (offset, 0, offset, 0)
                assert spot.intersects(fitz.Rect(loc["rect"]))
                assert b["text"].replace(" ", "") in "".join(
                    pdf[0].get_textbox(spot + (-4, -4, 4, 4)).split()
                )
            for box in [(47, 38, 306, 121), (47, 121, 216, 199), (219, 154, 257, 171), (51, 200, 322, 229)]:
                x, y, w, h = (v * 3 for v in box)
                assert np.array_equal(frame[y:h, x:w], translated[y:h, x:w])
            assert not out["audit"][0]["issues"]


def test_uncertain_or_unsafe_label_never_removed(tmp_path):
    path, record = bitmap(tmp_path)
    b = record["blocks"][0]
    with fitz.open(path) as doc:
        p = doc[0]
        before = rgb(p, p.rect)
        for flags in [
            dict(label_uncertain=True),
            dict(src="Reading 332"),
            dict(src="Spectral line (III)"),
            dict(text="过长的单个图签" * 180),
            dict(source_unverified=True),
        ]:
            result, why = chart_labels.raster(p, dict(b, **flags), record["blocks"])
            assert result is None and why
        assert np.array_equal(before, rgb(p, p.rect))


def test_white_plot_clears_downsampled_word_and_keeps_pale_series():
    with fitz.open() as source, fitz.open() as doc:
        src = source.new_page(width=205, height=90)
        src.insert_text((45, 49), "Absorption coefficient", fontsize=10)
        src.draw_line((23, 50.9), (171, 51.6), color=(0.84, 0.89, 1.0), width=0.23)
        src.draw_line((23, 38.6), (171, 38.6), color=(0.04, 0.26, 0.82), width=0.64)
        p = doc.new_page(width=205, height=90)
        p.insert_image(p.rect, pixmap=src.get_pixmap(matrix=fitz.Matrix(5, 5)))
        b = mark("Absorption coefficient", "吸收", src.search_for("Absorption coefficient")[0])
        before = rgb(p, p.rect, 5)
        data, reason = chart_labels.raster(p, b, [b])
        assert data, reason
        chart_labels.paint(p, {b["id"]: data})
        assert "吸收" in p.get_text()
        fine = rgb(p, p.rect, 5)
        colour = np.ptp(before, axis=2) > 3
        assert colour[250:260].any() and np.array_equal(fine[colour], before[colour])
        # At normal viewing size the raster is resampled before applying the
        # vector patch. The ends of the longer old word should be clear.
        small = rgb(p, p.rect, 1)
        assert small[40:50, 45:72].min() >= 245
        assert small[40:50, 115:141].min() >= 245


def test_ruled_page_header_does_not_shrink_body_or_displace_table_columns():
    with fitz.open() as doc:
        p = doc.new_page(width=350, height=440)
        blocks = []

        def add(src, dst, x, y, size, kind="text", **flags):
            p.insert_text((x, y), src, fontsize=size)
            r = p.search_for(src)[-1]
            b = dict(
                id=src,
                src=src,
                text=dst or src,
                size=size,
                kind=kind,
                page=0,
                rect=list(r),
                lines=[list(r)],
                preserve=not dst,
                **flags,
            )
            blocks.append(b)
            return b

        add("Journal", "期刊", 30, 22, 8, running=True)
        add("4 of 6", "", 290, 22, 8)
        p.draw_line((25, 30), (325, 30), width=0.6)
        body = add(
            "Properties of the individual specimens.",
            "各个样品的特性。",
            85,
            55,
            11,
            running=True,
        )
        title = add("Table 2. Results", "表 2. 结果", 30, 94, 9, "caption", running=True)
        for y in (99, 119, 174):
            p.draw_line((25, y), (325, y), width=0.5)
        add("Specimen", "样品", 30, 113, 9, "title")
        add("Treatment", "处理", 247, 113, 9, "title")
        values = [("Aster", "紫菀"), ("Campanula", "风铃草"), ("Lotus", "莲")]
        rows = []
        for i, (word, translated) in enumerate(values):
            y = 133 + i * 17
            rows.append(add(word, translated, 30, y, 9, "cell", cell=[1, i + 1, 1]))
        centre = add("Cold", "冷", 254, 133, 9, "cell", cell=[1, 1, 2], bound=[253, 121, 320, 137])
        assert not journal_tables.ruled_columns(blocks, [])
        saved = deepcopy(blocks)
        out = journal.compose(p, blocks, dict(w=350, h=440, journal=True))
        assert blocks == saved
        assert all(out[b["id"]][0]["method"] == "replace" for b in blocks if not b["preserve"])
        assert out["Journal"][0]["size"] == 8
        assert out[body["id"]][0]["size"] == 11
        for b in [body, title, *rows]:
            assert out[b["id"]][0]["rect"][0] == pytest.approx(b["rect"][0], abs=0.1)
        rect = fitz.Rect(out[centre["id"]][0]["rect"])
        assert fitz.Rect(centre["bound"]).contains(rect)
        assert rect.x0 + rect.x1 == pytest.approx(centre["rect"][0] + centre["rect"][2], abs=0.1)


def test_title_uses_physical_column_and_keeps_subtitle_break():
    head = "不同实验温度下多组分溶液中微量元素的变化规律："
    subtitle = "多组平行实验的测量结果"
    width = journal_type.length(head, True) * 16 + 1
    r = fitz.Rect(37, 66, 37 + width, 116)
    first, second = fitz.Rect(r), fitz.Rect(r)
    first.y1, second.y0 = 85, 90
    second.x1 -= 50
    b = dict(
        paper_title=True,
        size=18,
        text=head + subtitle,
        kind="title",
        lines=[list(first), list(second)],
    )
    room = r + (-14, -4, 30, 4)
    item = journal._fit_block(b, r, room, r.x1 + 37)
    assert [row[2] for row in item["entries"]] == [head, subtitle]
    assert all(row[0] == pytest.approx(r.x0) for row in item["entries"])
    assert r.contains(fitz.Rect(item["rect"]))
    # Where the physical title width is too small, the original wider
    # fallback must remain accessible.
    narrow = fitz.Rect(r.x0, r.y0, r.x0 + 28, r.y1)
    item = journal._fit_block(b, narrow, room, r.x1 + 37)
    assert item and "".join(row[2] for row in item["entries"]) == b["text"]


def test_hyphen_scalar_and_compatibility_aliases_after_subsetting():
    with fitz.open() as doc:
        p = doc.new_page(width=445, height=252)
        text = "图例·图例 Fe²⁺→⁵Eg π 𝛼 1.2 Å - ‑ … ⋯"
        journal_type.draw(
            p,
            [
                journal_type.fit(text, p.rect + (22, y, -22, y - 200), 12, bold=bold)
                for y, bold in [(20, False), (90, True)]
            ],
        )
        doc.subset_fonts()
        with fitz.open("pdf", doc.tobytes(garbage=3, deflate=True)) as saved:
            assert saved[0].get_text().splitlines() == [text, text]


def test_rotated_table_requires_evidence_and_keeps_rows():
    with fitz.open() as doc:
        p = doc.new_page(width=430, height=430)
        rows = []

        def add(text, x, y, dst=None):
            p.insert_text((x, y), text, rotate=90, fontsize=8)
            r = p.search_for(text)[-1]
            rows.append(
                dict(
                    id=text,
                    src=text,
                    text=dst or text,
                    rect=list(r),
                    lines=[list(r)],
                    page=0,
                    kind="figure",
                    direction=[0, -1],
                    rotated=True,
                    size=8,
                    art_label=bool(dst),
                    preserve=not dst,
                )
            )

        add("Table 2. Measurements", 41, 386, "表 2. 测量结果")
        for label, translated, y in (
            ("Sample", "样品", 365),
            ("Color", "颜色", 268),
            ("Weight", "质量", 116),
        ):
            add(label, 66, y, translated)
        for x, sample, color, value, zh in [
            (84, "PX101", "Green", "38.14", "绿色"),
            (103, "PX102", "Black", "26.09", "黑色"),
        ]:
            add(sample, x, 365)
            add(color, x, 268, zh)
            add(value, x, 116)
        grid = figures._grid(rows)
        assert grid and not grid["ambiguous"]
        meta = dict(w=430, h=430, rotated_tables=[grid], journal=True)
        assert (
            journal_tables.rotated(p, rows, {**meta, "rotated_tables": [dict(grid, ambiguous=["x"])]}) is None
        )
        assert not journal_tables.rotated(p, rows, {**meta, "bitmaps": [[59, 60, 84, 140]]})
        before = p.get_text()
        assert not journal_tables.rotated(p, rows[:-1], meta) and p.get_text() == before
        out = journal.compose(p, rows, meta)
        assert set(out) == {b["id"] for b in rows}
        assert all(o[0]["journal_role"] == "upright_table" for o in out.values())
        assert "测量结果" in p.get_text() and "Measurements" not in p.get_text()
        for row in (("PX101", "绿色", "38.14"), ("PX102", "黑色", "26.09")):
            placed = [p.search_for(t)[0] for t in row]
            assert placed[0].x1 < placed[1].x0 < placed[2].x0
            assert max(r.y0 for r in placed) - min(r.y0 for r in placed) < 2


def test_ocr_series_number_is_left_as_printed():
    with fitz.open() as doc:
        p = doc.new_page(width=220, height=100)
        p.insert_text((35, 47), "North domain, West zone (III)", fontsize=9, fontname="hebo")
        rect = p.search_for("North domain, West zone (III)")[0]
        b = mark("North domain, West zone (ll)", "北区，西部 (ll)", rect)
        figure_ocr.separate_index(b, p)
        assert b["text"] == "北区，西部" and b["src"] == "North domain, West zone"
        assert b["index_ocr"] == "(ll)"
        assert fitz.Rect(b["retained_index"]).intersects(p.search_for("(III)")[0])
        assert b["rect"][2] < b["retained_index"][0]
        assert b["source_rows"][0]["text"].endswith("(ll)")


def test_protected_curve_under_native_label_prevents_redaction():
    with fitz.open() as doc:
        p = doc.new_page(width=300, height=220)
        p.insert_text((60, 90), "Intensity", fontsize=12)
        p.draw_line((40, 85), (210, 85), color=(1, 0, 0))
        b = mark("Intensity", "强度", p.search_for("Intensity")[0])
        b.update(ocr=False, confirmed=True)
        results = {"Intensity": [dict(rect=b["rect"], page=0, method="overflow")]}
        before = rgb(p, p.rect)
        chart_labels.fit_remaining(p, [b], results)
        assert results["Intensity"][0]["method"] == "overflow"
        assert np.array_equal(before, rgb(p, p.rect))


def test_subpixel_fringe_vs_saturated_line_and_photo():
    pixels = np.full((40, 90, 3), 255, np.uint8)
    mask = np.zeros((40, 90), bool)
    for i in range(16, 72, 12):
        pixels[12:25,i] = [230,180,120]
        pixels[12:25,i+1:i+5] = [20,20,20]
        pixels[12:25,i+5] = [120,180,230]
        mask[10:27,i-2:i+8] = True
    painted = np.ptp(pixels,axis=2) > 52
    assert chart_labels._colour_fringe(pixels,painted,mask,20)
    # A coloured data segment that extends even slightly past the mask is distinct.
    pixels[19,5:21] = [120,180,230]
    assert not chart_labels._colour_fringe(pixels,np.ptp(pixels,axis=2)>52,mask,20)
    pixels[19,5:21] = [255,255,255]
    pixels[17:20,18:21] = [0,175,240]
    assert not chart_labels._colour_fringe(pixels,np.ptp(pixels,axis=2)>52,mask,20)
    b=mark("Amplitude","振幅",(8,7,80,27))
    texture=np.random.default_rng(914).integers(80,255,size=(40,90,3),dtype=np.uint8)
    value, reason=chart_labels._choice(b,texture,fitz.Identity,[],[])
    assert value is None and "底" in reason
