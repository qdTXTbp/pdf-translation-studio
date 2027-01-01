"""Read-only PDF geometry, per-page OCR and stable source addressing."""

from __future__ import annotations

import re

import pymupdf as fitz

from . import fragments, performance
from .analysis import FLAGS, analyze, math_font, recognize, uncovered, undecoded
from .paths import fingerprint
from .quality import display_equation, keep


def area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def boxlist(box):
    return [round(float(v), 3) for v in box]


def combine(rects):
    r = fitz.Rect()
    for rect in rects:
        r.include_rect(rect)
    return boxlist(r)


def coverage(a, b):
    dx = min(a[2], b[2]) - max(a[0], b[0])
    if dx <= 0:
        return 0.0
    dy = min(a[3], b[3]) - max(a[1], b[1])
    return dx * max(0, dy) / max(0.00001, area(a))


def joined(parts):
    text = ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        gap = (
            " "
            if text and not (re.search(r"[\u3400-\u9fff]$", text) and re.match(r"[\u3400-\u9fff]", p))
            else ""
        )
        if text.endswith(("-", "\u00ad")):
            # A line-final soft hyphen is optional. Protect names, orbitals,
            # identifier suffixes and pre-existing scientific compounds.
            if text.endswith("\u00ad") or (
                p[0].islower()
                and re.search(r"[a-z]{2}-$", text)
                and not re.search(r"(?:https?://|10\.\d{4,9}/)\S+-$", text, re.I)
                and not re.search(
                    r"\b(?:mixed|high|low|well|spin|iron|room|charge|temperature|non|two|three|cross|in|first|second|time|pressure)-$",
                    text,
                    re.I,
                )
            ):
                text = text[:-1]
            gap = ""
        text += gap + p
    return text


def _ocr(page, clip=None, *, sideways=False, detail=False):
    performance.require_memory(512)
    import numpy as np

    global _rapid
    if "_rapid" not in globals():
        from rapidocr_onnxruntime import RapidOCR

        _rapid = RapidOCR(intra_op_num_threads=performance.current().threads or 4, inter_op_num_threads=1)
    if detail and clip is not None:
        tile = fitz.Rect(clip)
        sc = min(4.2, 1200 / max(1, tile.width, tile.height))
    else:
        sc = min(2.6, 2500 / max(page.rect.width, page.rect.height))
    px = page.get_pixmap(
        matrix=fitz.Matrix(sc, sc),
        clip=fitz.Rect(clip) * page.rotation_matrix if clip is not None else None,
        colorspace=fitz.csRGB,
        alpha=False,
        annots=False,
    )
    data = np.frombuffer(px.samples_mv, dtype=np.uint8).reshape(px.height, px.width, 3)[:, :, ::-1].copy()
    dx, dy = px.x, px.y
    height = px.height
    del px
    if sideways:
        data = np.ascontiguousarray(np.rot90(data, -1))
    rows, _ = _rapid(data)
    lines = []
    for poly, txt, score in rows or []:
        if sideways:
            poly = [(y, height - x) for x, y in poly]
        xx, yy = zip(*poly)
        rect = fitz.Rect((min(xx) + dx) / sc, (min(yy) + dy) / sc, (max(xx) + dx) / sc, (max(yy) + dy) / sc)
        rect = rect * page.derotation_matrix
        if not txt.strip():
            continue
        lines.append(
            dict(
                src=txt.strip(),
                rect=boxlist(rect),
                size=round(rect.height * 0.74, 1),
                risk="OCR 置信度低" if float(score) < 0.86 else "",
                ocr=True,
                confidence=round(float(score), 4),
            )
        )
    return lines


def release_ocr():
    """Do not keep the ONNX sessions resident when the translator starts."""
    if performance.current().name == "quiet":
        globals().pop("_rapid", None)
        performance.trim_pdf(fitz, release=True)


def _grid(page):
    cells = []
    if not page.get_drawings():
        return cells
    try:
        tables = page.find_tables(strategy="lines_strict").tables
        for ti, table in enumerate(tables):
            if table.col_count < 2 or table.row_count < 2:
                continue
            for ri, row in enumerate(table.rows):
                for ci, c in enumerate(row.cells):
                    if c:
                        cells.append((list(c), [ti + 1, ri + 1, ci + 1]))
    except (ValueError, RuntimeError, IndexError):
        pass
    return cells


def _arrange(items, width, height):
    """Find column flow between full-width bands. Narrow tables travel with their column."""
    tables = {}
    units = []
    for item in items:
        item["column"] = 0
        item.pop("column_bounds", None)
        item.pop("column_group", None)
        if item.get("cell"):
            tables.setdefault(item["cell"][0], []).append(item)
        else:
            units.append(dict(rect=item["rect"], members=[item]))
    for cells in tables.values():
        box = combine(v["bound"] for v in cells)
        ordered = sorted(cells, key=lambda b: (b["cell"][1], b["cell"][2], b["rect"][1]))
        units.append(dict(rect=box, members=ordered))

    def reading(b):
        return round(b["rect"][1] / 3), b["rect"][0]

    def flatten(group, col=0):
        out = []
        for unit in sorted(group, key=reading):
            for b in unit["members"]:
                b["column"] = col
                out.append(b)
        return out

    group_id = 0

    def columns(buckets):
        nonlocal group_id
        group_id += 1
        out = []
        edges = [0.0]
        for before, after in zip(buckets, buckets[1:]):
            edges.append((max(v["rect"][2] for v in before) + min(v["rect"][0] for v in after)) / 2)
        edges.append(float(width))
        for i, bucket in enumerate(buckets):
            ordered = flatten(bucket, i + 1)
            for b in ordered:
                b["column_group"] = group_id
                b["column_bounds"] = [round(edges[i], 3), round(edges[i + 1], 3)]
            out.extend(ordered)
        return out

    def triple(group):
        if len(group) < 6:
            return None
        # Uniformly narrow units alone are not evidence of a third column.
        # Require two genuine gutters and overlapping body text on all three sides.
        for start, end in ((0.35, 0.65), (0.33, 0.67), (0.38, 0.67), (0.33, 0.62), (0.37, 0.63)):
            buckets = [[], [], []]
            for item in group:
                left, _, right, _ = item["rect"]
                if right <= width * start + 2:
                    buckets[0].append(item)
                elif left >= width * start - 2 and right <= width * end + 2:
                    buckets[1].append(item)
                elif left >= width * end - 2:
                    buckets[2].append(item)
                else:
                    break
            else:
                if any(
                    sum(v["rect"][2] - v["rect"][0] >= width * 0.10 for v in bucket) < 2 for bucket in buckets
                ):
                    continue
                rects = [fitz.Rect(combine(v["rect"] for v in bucket)) for bucket in buckets]
                if min(r.y1 for r in rects) - max(r.y0 for r in rects) < 12 or any(
                    a.x1 + 3 > b.x0 for a, b in zip(rects, rects[1:])
                ):
                    continue
                return buckets
        return None

    def order(group):
        if grid := triple(group):
            return columns(grid)
        # Some producers report a slight overlap at a zero-width gutter.
        # Both columns must have multiple vertically overlapping blocks.
        viable = []
        for ratio in (0.5, 0.48, 0.52, 0.46, 0.54, 0.44, 0.56, 0.42, 0.58, 0.40, 0.60):
            mid = width * ratio
            left, right = [], []
            for u in group:
                x0, _, x1, _ = u["rect"]
                if x1 <= mid + 2:
                    left.append(u)
                elif x0 >= mid - 2:
                    right.append(u)
                else:
                    break
            if len(left) < 2 or len(right) < 2 or len(left) + len(right) != len(group):
                continue
            a = fitz.Rect(combine(x["rect"] for x in left))
            b = fitz.Rect(combine(x["rect"] for x in right))
            overlap = min(a.y1, b.y1) - max(a.y0, b.y0)
            if overlap < 10 or b.x0 - a.x1 < -2.1:
                continue
            viable.append((overlap - abs(mid - width * 0.5) * 0.2, left, right))
        if viable:
            _, left, right = max(viable, key=lambda v: v[0])
            return columns([left, right])
        return flatten(group)

    # A large, uninterrupted gap permits the abstract and body to use different grids.
    ordered = sorted(units, key=reading)
    result = []
    body = []
    bottom = 0
    tripartite = triple(
        [
            u
            for u in units
            if u["rect"][2] - u["rect"][0] < 0.36 * width
            and u["rect"][1] > 0.065 * height
            and u["rect"][3] < 0.925 * height
        ]
    )
    for u in ordered:
        x, y, x1, y1 = u["rect"]
        top_or_bottom = y1 < 0.065 * height or y > 0.925 * height
        spans = (x1 - x > width * 0.36) if tripartite else (x < width * 0.43 and x1 > width * 0.54)
        if spans or top_or_bottom or y - bottom > max(25, height * 0.042):
            result.extend(order(body))
            body = []
        if spans or top_or_bottom:
            result.extend(flatten([u]))
        else:
            body.append(u)
        bottom = max(bottom, y1)
    return result + order(body)


def _split_glyphs(line, cells):
    """Recover distinct cell contents even when exported as a single run of text."""
    row = fitz.Rect(line["bbox"])
    intersecting = [fitz.Rect(bound) for bound, _ in cells if row.intersects(bound)]
    chars = [(glyph, s) for s in line["spans"] for glyph in s.get("chars", [])]
    split_gaps = len(re.findall(r" {3,}", "".join(c["c"] for c, s in chars))) >= 2
    current = []
    spaces = []
    last_cell = None
    for glyph, span in chars:
        if glyph["c"].isspace():
            spaces.append((glyph, span))
            continue
        box = fitz.Rect(glyph["bbox"])
        if len(intersecting) >= 2:
            centre = (box.tl + box.br) * 0.5
            cell = next((i for i, b in enumerate(intersecting) if centre in b), None)
        else:
            cell = None
        if current:
            gap = box.x0 - current[-1][0]["bbox"][2]
            if (cell is not None and last_cell is not None and cell != last_cell) or (
                split_gaps and len(spaces) >= 3 and gap > max(12, span["size"] * 1.3)
            ):
                yield current
                current = []
            else:
                current.extend(spaces)
        spaces = []
        current.append((glyph, span))
        if cell is not None:
            last_cell = cell
    if current:
        yield current


def _text_lines(page, cells, raw=None):
    result = []
    from .font_evidence import resolve, scripts

    if raw is None:
        raw = page.get_text("rawdict", flags=FLAGS)
        resolve(page, raw)
    for group in raw.get("blocks", []):
        if group.get("type") != 0:
            continue
        for line in group["lines"]:
            scripts(line)
            for chars in _split_glyphs(line, cells):
                main = max((s for _, s in chars), key=lambda s: len(s["chars"]))
                box = combine(g["bbox"] for g, _ in chars)
                raw_line = "".join(g["c"] for g, s in chars)
                leading = len(raw_line) - len(raw_line.lstrip())
                src = raw_line.strip()
                if not src:
                    continue
                result.append(
                    dict(
                        src=src,
                        rect=box,
                        size=round(main["size"], 2),
                        color=main["color"],
                        scripts=[
                            dict(offset=i - leading, rect=boxlist(g["bbox"]), **g["script"])
                            for i, (g, _) in enumerate(chars)
                            if "script" in g
                        ],
                        font_evidence=[
                            dict(offset=i - leading, rect=boxlist(g["bbox"]), **g["font_evidence"])
                            for i, (g, _) in enumerate(chars)
                            if "font_evidence" in g
                        ],
                        unknown_glyphs=[
                            dict(offset=i - leading, font=s["font"], rect=boxlist(g["bbox"]))
                            for i, (g, s) in enumerate(chars)
                            if undecoded(g["c"])
                        ],
                        opaque_math=any(undecoded(g["c"]) and math_font(s["font"]) for g, s in chars),
                        hidden=all(s.get("alpha", 255) == 0 for _, s in chars),
                        mixed_hidden=any(s.get("alpha", 255) == 0 for _, s in chars)
                        and any(s.get("alpha", 255) > 0 for _, s in chars),
                        bold=bool(main["flags"] & 16),
                        group=group.get("number", -1),
                        rot=abs(line["dir"][1]) > 0.1 or line["dir"][0] < 0,
                        direction=list(line["dir"]),
                        rich=any(s["flags"] & 1 or "script" in g for g, s in chars),
                    )
                )
    return result


def _graphic_groups(page, strokes):
    """Bound disconnected overbars individually, never by the union of distant formulae."""
    drawings = []
    for path in page.get_drawings():
        items = path["items"]
        if (
            1 < len(items) <= 32
            and path["rect"].height > 24
            and all(
                item[0] == "l" and abs(item[1].y - item[2].y) < 0.05 and abs(item[1].x - item[2].x) < 18
                for item in items
            )
            and path["rect"].height > 8 * len(items)
        ):
            for _, a, b in items:
                strokes.append(boxlist(fitz.Rect(min(a.x, b.x) - 1, a.y - 2, max(a.x, b.x) + 1, a.y + 2)))
            continue
        drawings.append(path)
    return page.cluster_drawings(drawings=drawings) if drawings else []


def _prose_inset(extra):
    from .scans import prose

    # Axis titles plus scattered tick marks are not a paragraph. Require enough
    # continuous language and a coherent text margin, not just two long strings.
    sentences = [v for v in extra if prose(v["src"])]
    if len(extra) < 3 or len(sentences) < max(2, len(extra) * 0.5):
        return False
    return any(
        abs(a["rect"][0] - b["rect"][0]) < max(20, a.get("size", 10) * 2)
        and abs(a["rect"][1] - b["rect"][1]) > 3
        for i, a in enumerate(sentences)
        for b in sentences[i + 1 :]
    )


def extract(page, ocr_mode="auto", *, cache=None, refresh=False, include_labels=False, stop=lambda: False):
    """Return normalized blocks in unrotated PDF coordinates and page metadata."""
    from . import scans

    raw = page.get_text("rawdict", flags=FLAGS)
    evidence = analyze(page, raw=raw)
    w, h = page.cropbox.width, page.cropbox.height
    image_rects = [list(x["bbox"]) for x in page.get_image_info() if x.get("bbox")]
    scanned = any(area(r) > 0.64 * w * h for r in image_rects)
    cells = _grid(page)
    lines = _text_lines(page, cells, raw)
    del raw
    layered = bool(image_rects) and (evidence.hidden or scans.hidden_layer(lines, image_rects))
    unprinted = [v for v in lines if (v.get("hidden") and not layered) or v.get("mixed_hidden")]
    for line in unprinted:
        line.update(unsafe=True, risk="隐藏文字缺少可核对的印刷证据，已保留")
    scanned = scanned or layered
    data = "".join(x["src"] for x in lines)
    unreadable = bool(evidence.unknown or evidence.suspect)
    need = not data or unreadable or scanned and len(data) < 25
    ocr = (
        ocr_mode == "always"
        or ocr_mode != "off"
        and evidence.route == "page"
        and (bool(image_rects) or unreadable or bool(page.get_drawings()))
    )
    warns = []
    restored = sum(len(line.get("font_evidence", [])) for line in lines)
    if restored:
        warns.append(f"已按内嵌字体编码还原 {restored} 个数学符号，请对照原页核对")
        for row in lines:
            if row.get("font_evidence") and not row.get("unsafe"):
                row["risk"] = "按内嵌字形名称还原数学符号，需核对"
    if unprinted:
        warns.append("含未核验的隐藏文字，未直接作为可译正文")
    partial = False
    protected_insets = []
    sampled = {}
    if unreadable and not ocr:
        # A broken symbol font must not turn a reliable two-column page into a scan.
        for line in lines:
            if not undecoded(line["src"]):
                continue
            if ocr_mode == "auto" and not line.get("opaque_math") and not line.get("unsafe"):
                clip = boxlist((fitz.Rect(line["rect"]) + (-2, -1, 2, 1)) & fitz.Rect(0, 0, w, h))
                try:
                    candidates = recognize(page, _ocr, ocr_mode, cache, clip, refresh)
                except InterruptedError:
                    raise
                except (RuntimeError, ValueError, OSError, ImportError):
                    candidates = []
                if (
                    len(candidates) == 1
                    and not undecoded(candidates[0]["src"])
                    and candidates[0].get("confidence", 0) >= 0.90
                    and coverage(candidates[0]["rect"], clip) > 0.8
                    and coverage(line["rect"], candidates[0]["rect"]) > 0.50
                ):
                    line.update(
                        src=candidates[0]["src"],
                        ocr=True,
                        confidence=candidates[0]["confidence"],
                        risk="异常行已局部识别，请核对原页",
                    )
                    partial = True
                    continue
            line.update(
                unsafe=True,
                risk="数学符号映射不明，原行保留" if line.get("opaque_math") else "原文字行未能解码，已保留",
            )
    # Text on an illustration is not automatically prose. A scanned inset needs
    # multiple lines of evidence and must not duplicate the selectable layer.
    if not ocr and ocr_mode == "auto" and lines and evidence.route == "region":
        eligible = evidence.regions
        if eligible:
            try:
                for region in eligible:
                    if stop():
                        raise InterruptedError()
                    detected = recognize(page, _ocr, ocr_mode, cache, region, refresh)
                    sampled[tuple(boxlist(region))] = detected
                    extra = [
                        v
                        for v in detected
                        if coverage(v["rect"], region) > 0.89
                        and not any(coverage(v["rect"], line["rect"]) > 0.18 for line in lines)
                    ]
                    if _prose_inset(extra):
                        for v in extra:
                            v["risk"] = v.get("risk") or "核对混排扫描区域"
                            v["inset"] = boxlist(region)
                        lines.extend(extra)
                        partial = True
                    elif extra:
                        protected_insets.append(boxlist(region))
                if protected_insets:
                    warns.append(f"{len(protected_insets)} 处图像已保留，请核对已识别的文字或框选识别")
            except InterruptedError:
                raise
            except Exception as exc:
                warns.append("混合图文识别未完成：" + type(exc).__name__)
    if ocr:
        try:
            detected = recognize(page, _ocr, ocr_mode, cache, refresh=refresh)
            if detected:
                lines = scans.combine_layers(lines, detected) if layered and not unreadable else detected
            else:
                warns.append("OCR 未识别出可编辑文字")
        except InterruptedError:
            raise
        except Exception as e:
            warns.append("OCR 不可用：" + type(e).__name__)
    elif need and image_rects and not unreadable:
        warns.append("本页可能需要 OCR")
    if unreadable:
        unresolved = 0
        for line in lines:
            if undecoded(line["src"]):
                unresolved += 1
                line.update(unsafe=True, risk=line.get("risk") or "字符映射异常，已保留")
            elif line.get("ocr"):
                line["risk"] = line.get("risk") or "异常编码改用 OCR，需核对"
        if unresolved:
            warns.append(f"{unresolved} 行字符映射不明，已保留并标出，请对照原页修订")
    from . import tables

    drawings = []
    strokes = []
    backdrop = bool(scanned and (layered or ocr) and lines)
    if backdrop:
        image_rects = scans.background_images(image_rects, lines, w, h)
    if (ocr or partial or layered) and lines:
        try:
            detected, drawings = tables.scanned(page, lines)
            if detected and not cells:
                cells = detected
        except (ValueError, RuntimeError, ImportError):
            warns.append("扫描表格结构需要核查")
    if backdrop:
        lines, graphics = scans.prepare(page, lines, cells)
        drawings.extend(graphics)
        # OCR engines often interleave the two columns line by line. Establish
        # reading order before joining prose; a row spanning the gutter resets it.
        if all(
            sum(scans.prose(row["src"]) and side(row["rect"]) for row in lines) >= 3
            for side in (lambda r: r[2] < 0.52 * w, lambda r: r[0] > 0.48 * w)
        ):
            lines = _arrange(lines, w, h)
        for v in lines:
            v["art"] = any(coverage(v["rect"], g) > 0.65 for g in graphics)
    cells.extend(tables.unruled(page, [v for v in lines if not v.get("art")], cells))
    if not scanned:
        try:
            for rect in _graphic_groups(page, strokes):
                if rect.width < 30 or rect.height < 24 or rect.get_area() > 0.65 * w * h:
                    continue
                if any(coverage(c[0], rect) > 0.5 for c in cells):
                    continue
                # Include short axis labels adjacent to the graphic without absorbing captions.
                expanded = fitz.Rect(rect)
                for text_line in lines:
                    x = fitz.Rect(text_line["rect"])
                    if (
                        len(text_line["src"]) < 28
                        and not re.match(r"(?:fig|table|图|表)", text_line["src"], re.I)
                        and coverage(x, rect + (-15, -13, 15, 19)) > 0.72
                    ):
                        expanded.include_rect(x)
                drawings.append(boxlist(expanded))
        except (RuntimeError, ValueError):
            warns.append("矢量图区域需核查")
    # Rule out cells before joining fragments. Preserve each component's original coordinates.
    if cells:
        for line in lines:
            cell = next(((b, c) for b, c in cells if coverage(line["rect"], b) > 0.56), None)
            if cell:
                line["cell"] = cell[1]
                line["bound"] = cell[0]
    if not backdrop:
        lines = fragments.stitch(lines, image_rects + drawings)
        fragments.bibliography(lines)
    parts = []
    seen = set()
    for i, line in enumerate(lines):
        r = fitz.Rect(line["rect"])
        if r.is_empty or r.is_infinite:
            continue
        key = tuple(round(a) for a in r) + (line["src"],)
        if key in seen:
            continue
        seen.add(key)
        segments = parts[-1] if parts else None
        if segments:
            prev = segments[-1]
            pr = fitz.Rect(prev["rect"])
            # Keep distinct blocks, captions, table cells and separate columns independent.
            same = line.get("group", i) == prev.get("group", -1) or line.get("ocr") and prev.get("ocr")
            close = (
                r.y0 - pr.y1 < max(4, line["size"] * 0.66)
                and r.y0 > pr.y0 + line["size"] * 0.4
                and abs(pr.x0 - r.x0) < max(18, 1.6 * line["size"])
                and abs(line["size"] - prev["size"]) <= max(2, 0.18 * line["size"])
            )
            reference = bool(prev.get("reference") and prev["reference"] == line.get("reference"))
            if prev.get("reference") or line.get("reference"):
                same = reference
            if backdrop:
                same = True
                close = scans.continues(prev, line)
            if bool(prev.get("unsafe")) != bool(line.get("unsafe")) or prev.get("inset") != line.get("inset"):
                close = False
            if (
                same
                and close
                and (backdrop or line.get("bold") == prev.get("bold"))
                and not line.get("cell")
                and not prev.get("cell")
                and (reference or not keep(prev["src"]) and not keep(line["src"]))
            ) or (line.get("cell") and line.get("cell") == prev.get("cell") and close):
                segments.append(line)
                continue
        parts.append([line])
    blocks = []
    for rows in parts:
        a = rows[0]
        rect = combine([v["rect"] for v in rows])
        src = joined([v["src"] for v in rows])
        if not src:
            continue
        formula = any(v.get("rich") for v in rows)
        in_figure = (
            not a.get("inset")
            and (not backdrop or not scans.prose(src))
            and any(area(k) < 0.63 * w * h and coverage(rect, k) > 0.62 for k in image_rects + drawings)
        )
        kind = (
            "cell"
            if a.get("cell")
            else "figure"
            if in_figure or a.get("rot")
            else "title"
            if a["size"] > 15
            or a.get("bold")
            and len(src) < 80
            or backdrop
            and src.isupper()
            and len(src) <= 128
            else "text"
        )
        if kind not in {"cell", "figure"} and a.get("reference"):
            kind = "references"
        if kind not in {"cell", "figure"} and display_equation(src):
            kind = "formula"
        if kind not in {"cell", "figure"} and scans.CAPTION.match(src):
            kind = "caption"
        preserve = (
            any(v.get("unsafe") for v in rows)
            or keep(src)
            or kind in ("figure", "cell")
            or bool(a.get("rot"))
        )
        risk = next((x["risk"] for x in rows if x.get("risk")), "")
        if a.get("rot") and not keep(src):
            risk = "旋转或竖排文字保留原样"
        if a.get("ocr") and re.search(r"[a-z][A-Z][a-z]|[a-z]{16,}", src):
            risk = risk or "OCR 分词需核查"
        if formula and not preserve:
            risk = risk or "含上下标，核对原文"
        if "\ufffd" in src:
            risk = risk or "字符映射异常"
        item = dict(
            src=src,
            source_unverified=any(v.get("unsafe") for v in rows),
            text=src if preserve else "",
            preserve=preserve,
            rect=rect,
            lines=[v["rect"] for v in rows],
            source_rows=[
                dict(
                    text=v["src"],
                    rect=v["rect"],
                    confidence=v.get("confidence"),
                    **({"unknown_glyphs": v["unknown_glyphs"]} if v.get("unknown_glyphs") else {}),
                    **({"scripts": v["scripts"]} if v.get("scripts") else {}),
                    **({"font_evidence": v["font_evidence"]} if v.get("font_evidence") else {}),
                    **({"fragments": v["fragments"]} if v.get("fragments") else {}),
                    origin="hidden"
                    if v.get("hidden") or v.get("mixed_hidden")
                    else "ocr"
                    if v.get("ocr")
                    else "pdf",
                )
                for v in rows
            ],
            size=a["size"],
            kind=kind,
            ocr=bool(a.get("ocr")),
            backdrop=backdrop,
            color=a.get("color", 0),
            rich=formula,
            risk=risk,
            issues=[risk] if risk else [],
            page=page.number,
            rotated=bool(a.get("rot")),
            direction=a.get("direction", [1, 0]),
        )
        if a.get("inset"):
            item["inset"] = a["inset"]
        if a.get("cell"):
            item.update(cell=a["cell"], bound=a["bound"])
        blocks.append(item)
    image_gaps = []
    if include_labels and ocr_mode != "off" and not backdrop:
        from .figures import image_labels

        image_gaps = image_labels(page, blocks, image_rects, sampled, ocr_mode, cache, refresh, stop)
    blocks = _arrange(blocks, w, h)
    for j, b in enumerate(blocks):
        b["id"] = f"p{page.number + 1:05}-b{j + 1:05}-" + fingerprint([b["rect"], b["src"]])[:10]
    gaps = uncovered(evidence.witnesses, blocks)
    if gaps:
        warns.append(f"有 {len(gaps)} 处原文字行未匹配，需对照原页")
    grids = {}
    for bounds, cell in cells:
        grids.setdefault(cell[0], fitz.Rect()).include_rect(bounds)
    meta = dict(
        table_regions=[boxlist(r) for r in grids.values()],
        analysis=evidence.public(),
        unmapped=gaps,
        image_gaps=image_gaps,
        strokes=strokes,
        protected_insets=protected_insets,
        bitmaps=[boxlist(x) for x in image_rects],
        w=w,
        h=h,
        rot=page.rotation,
        images=[boxlist(x) for x in image_rects if area(x) < 0.64 * w * h] + drawings,
        scan=scanned,
        layered=layered,
        backdrop=backdrop,
        ocr=ocr or partial,
        partial_ocr=partial,
        warnings=warns,
    )
    return blocks, meta


def parse(
    path,
    ocr_mode="auto",
    emit=lambda *args: None,
    stop=lambda: False,
    *,
    cache=None,
    spec="",
    include_labels=False,
):
    blocks, pages = [], []
    with fitz.open(path) as doc:
        if doc.needs_pass:
            raise ValueError("PDF 已加密，请先用可读取的副本导入。")
        if not doc.page_count:
            raise ValueError("没有可用的 PDF 页面")
        from .pipeline import page_range

        selected = page_range(spec, len(doc))
        for page in doc:
            if stop():
                raise InterruptedError()
            emit(page.number, len(doc), "读取文字与表格")
            b, meta = extract(
                page,
                ocr_mode if page.number in selected else "off",
                cache=cache,
                include_labels=include_labels,
                stop=stop,
            )
            blocks.extend(b)
            pages.append(meta)
            performance.trim_pdf(fitz, page.number)
        toc = doc.get_toc()
        title = doc.metadata.get("title") or ""
        match = re.search(
            r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", " ".join(b["src"] for b in blocks if b["page"] == 0), re.I
        )
        doi = match.group().rstrip(".,;") if match else ""
    previous = set()
    for n in range(len(pages)):
        headers = {}
        for b in blocks:
            if b["page"] == n and b.get("cell") and b["cell"][1] == 1:
                headers.setdefault(b["cell"][0], []).append(b)
        current = set()
        for row in headers.values():
            label = tuple(v["src"] for v in row)
            current.add(label)
            if label in previous:
                for v in row:
                    v["repeat_header"] = True
        previous = current
    return {"title": title, "doi": doi, "pages": pages, "blocks": blocks, "toc": toc}
