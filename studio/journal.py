"""Fit scholarly text and indices inside a page without flattening its graphics."""

from __future__ import annotations

import re
from statistics import median

import pymupdf as fitz

from . import chart_labels, journal_tables
from . import journal_type as jt
from .documents import boxlist


def _split(value, sizes):
    """Split only a display copy. Prefer full sentences over a proportional cut."""
    chunks = []
    for index, n in enumerate(sizes[:-1]):
        aim = round(len(value) * n / max(1, sum(sizes[index:])))
        if aim < 1 or aim >= len(value):
            return []

        def score(i, aim=aim, value=value):
            return abs(i - aim) / max(len(value), 1) + (
                0 if value[i - 1] in "。！？" else 0.065 if value[i - 1] in "，；：" else 0.16
            )

        options = [
            j
            for j in range(1, len(value))
            if abs(j - aim) < max(15, len(value) * 0.32)
            and (
                value[j - 1] in "。！？；，："
                or re.match("[一-龥]", value[j - 1])
                and re.match("[一-龥]", value[j])
            )
        ]
        if not options:
            return []
        pos = min(options, key=score)
        chunks.append(value[:pos])
        value = value[pos:]
    return chunks + [value]


def restore_columns(record):
    """Feed translations back to every physical region of joined prose."""
    from .typesetting import supported

    blocks = {b["id"]: b for b in record["blocks"]}
    for b in blocks.values():
        parts = b.get("segments", [])
        if (
            not b.get("journal")
            or len(parts) < 2
            or b.get("preserve")
            or not b.get("text")
            or b["text"] == b["src"]
            or not supported(b["text"])
            or any(
                b.get(k)
                for k in ("force_flow", "unresolved_word", "error", "unrenderable", "skip", "paper_segment")
            )
        ):
            continue
        group = [blocks.get(x["block"]) for x in parts]
        if group[0] is not b or any(
            not x or x["kind"] != "text" or x.get("ocr") or not eligible(record["pages"][x["page"]])
            for x in group
        ):
            continue
        if any(
            x.get("joined_to") != b["id"]
            or x.get("locked")
            or x.get("confirmed")
            or not str(x.get("skip", "")).startswith("合译见原第 ")
            for x in group[1:]
        ):
            continue
        pieces = _split(b["text"], [len(p["src"]) for p in parts])
        if not pieces or "".join(pieces) != b["text"] or not all(re.search("[一-龥]", p) for p in pieces):
            continue
        b["full_translation"] = b["text"]
        for row, piece, part in zip(group, pieces, parts):
            row.pop("skip", None)
            row.update(text=piece, paper_segment=b["id"], paper_source=part["src"], preserve=False)


def eligible(meta):
    return (
        meta.get("journal")
        and meta.get("policy", "inherit") != "strict"
        and not any(meta.get(k) for k in ("skip", "scan", "backdrop", "original_only", "rot"))
    )


def _body(b):
    return b.get("reference") or (
        b["kind"] == "text"
        and not b.get("art_label")
        and len(b["src"]) > 85
        and not b.get("running")
        and not b.get("byline")
        and not b.get("cell")
    )


def _display(b):
    ref = b.get("reference")
    if not ref:
        return b["text"]
    return ref["prefix"] + b["text"] + ref["suffix"]


def _cut(box):
    r = fitz.Rect(box)
    return r + (min(0.52, r.width * 0.21), r.height * 0.36, -min(0.52, r.width * 0.21), -r.height * 0.36)


def _bounds(rect, obstacles, w, h, *, extend=14, drop=14, rise=2):
    """Grow only into unoccupied space; unrelated columns and drawings are boundaries."""
    r = fitz.Rect(rect)
    side = min(extend, 14)
    x0 = max(3, r.x0 - side)
    x1 = min(w - 3, r.x1 + extend)
    for other in obstacles:
        if other.y0 >= r.y1 - 0.5 or other.y1 <= r.y0 + 0.5:
            continue
        if other.x1 <= r.x0 + 0.6:
            x0 = max(x0, (other.x1 + r.x0) / 2 + 0.65)
        elif other.x0 >= r.x1 - 0.6:
            x1 = min(x1, (other.x0 + r.x1) / 2 - 0.65)
    x0 = min(x0, r.x0)
    x1 = max(x1, r.x1)
    y0 = max(0.75, r.y0 - rise)
    y1 = min(h - 0.75, r.y1 + drop)
    for other in obstacles:
        if other.x0 >= x1 - 0.1 or other.x1 <= x0 + 0.1:
            continue
        if other.y1 <= r.y0 + 2.1:
            y0 = max(y0, (other.y1 + r.y0) / 2 + 0.32)
        elif other.y0 >= r.y1 - 2.1:
            y1 = min(y1, (other.y0 + r.y1) / 2 - 0.32)
    return fitz.Rect(x0, y0, x1, y1)


def _cohorts(blocks, w):
    """Join vertical runs within one column only; set headings and tables independently."""
    groups = []
    for b in sorted(blocks, key=lambda el: (el["rect"][1], el["rect"][0])):
        r = fitz.Rect(b["rect"])
        if not _body(b) or r.width < w * 0.27:
            continue
        for g in reversed(groups):
            prev = g[-1]
            p = fitz.Rect(prev["rect"])
            if (
                b.get("column") == prev.get("column")
                and bool(b.get("reference")) == bool(prev.get("reference"))
                and abs(b["size"] - prev["size"]) < 1.1
                and abs(p.x0 - r.x0) < 10
                and abs(p.x1 - r.x1) < 25
                and -2.7 < r.y0 - p.y1 < 9
            ):
                g.append(b)
                break
        else:
            groups.append([b])
    return [g for g in groups if len(g) > 1]


def _flow(group, area):
    ref = bool(group[0].get("reference"))
    nominal = median([b["size"] for b in group])
    size = min(8.5, max(7.4, nominal)) if ref else min(11.4, max(8.7, nominal * 1.045))
    minimum = 6.2 if ref else max(6.7, nominal * 0.76)
    while size >= minimum - 0.01:
        chunks = [jt.wrapped(_display(b), area.width, size) for b in group]
        n = sum(map(len, chunks))
        gap = 1.25 if ref else 2.1
        step = min(
            size * (1.34 if ref else 1.45),
            (area.height - gap * (len(group) - 1) - size * len(group)) / max(1, n - len(group)),
        )
        need = (n - len(group)) * step + len(group) * size + (len(group) - 1) * gap
        if (
            need <= area.height + 0.04
            and (n == len(group) or step > size * (1.10 if ref else 1.15))
            and all(jt.length(s) * size <= area.width + 0.01 for lines in chunks for s in lines)
        ):
            # Preserve a vertical gap also for a paragraph that occupies a single line.
            y = area.y0
            plans = {}
            extra = max(0, min(size * 0.42, (area.height - need) / (len(group) - 1)))
            for b, lines in zip(group, chunks):
                h = (len(lines) - 1) * step + size
                region = fitz.Rect(area.x0, y, area.x1, y + h)
                plans[b["id"]] = jt.plan(lines, region, size, step, justify=not ref)
                y += h + gap + extra
            return plans
        size -= 0.18
    return {}


def _fit_block(b, r, room, w, guide=None):
    text = _display(b)
    size = b["size"]
    if b.get("paper_title"):
        nominal = max(15, min(21, size))
        inset = fitz.Rect(max(room.x0, r.x0), room.y0, min(room.x1, r.x1), room.y1)
        rows = b.get("lines", [])
        flush = (
            len(rows) > 1
            and all(abs(q[0] - r.x0) < 1.5 for q in rows)
            and any(q[2] < r.x1 - 12 for q in rows)
        )
        style = dict(bold=True, align="left" if flush else "center", center=True, leading=1.18)
        # Keep subtitle punctuation with the preceding phrase. Shrink a
        # little if it allows both phrases to fit their own complete lines.
        if text.count("：") == 1 and "\n" not in text and jt.length(text, True) * nominal > inset.width:
            head, _, sub = text.partition("：")
            if head.strip() and sub.strip():
                wide = max(jt.length(head + "：", True), jt.length(sub, True))
                preferred = min(nominal, (inset.width - 0.5) / wide)
                floor = max(11.6, nominal * 0.84)
                if preferred >= floor:
                    item = jt.fit(head + "：\n" + sub, inset, preferred, floor, **style)
                    if item and len(item["entries"]) == 2:
                        return item
        item = jt.fit(text, inset, nominal, max(11.6, nominal * 0.9), **style)
        return item or jt.fit(text, room, nominal, 11.6, bold=True, align="center", center=True, leading=1.18)
    if b.get("running") and b["kind"] != "caption":
        return jt.fit(text, room, max(6.3, min(size, 8.6)), 6.05, align="center", color=jt.SUB, center=True)
    if b.get("reference"):
        return jt.fit(text, room, max(7.4, min(size, 9.1)), 6.2, leading=1.23)
    if guide:
        start, end, left = guide
        area = fitz.Rect(max(room.x0, start), room.y0, min(room.x1, end), room.y1)
        if b.get("bound"):
            area &= fitz.Rect(b["bound"]) + (0.5, 0.3, -0.5, -0.3)
        if left:
            area.x0 = max(area.x0, r.x0)
        item = jt.fit(
            text,
            area,
            min(10.4, max(7.1, size)),
            6.0,
            bold=b["kind"] == "title",
            align="left" if left else "center",
            center=True,
        )
        if item:
            if not left:
                box = fitz.Rect(item["rect"])
                offset = (r.x0 + r.x1 - box.x0 - box.x1) / 2
                dx = max(area.x0 - box.x0, min(area.x1 - box.x1, offset))
                item["rect"] = boxlist(box + (dx, 0, dx, 0))
                item["entries"] = [(x + dx, *rest) for x, *rest in item["entries"]]
            return item
    if b["kind"] == "caption" and re.match(r"^(?:Table|Tab\.)\s*\d+", b["src"], re.I):
        inset = fitz.Rect(max(room.x0, r.x0), room.y0, min(room.x1, r.x1 + 1), room.y1)
        item = jt.fit(text, inset, max(8, size), 6.4, center=True, bold=len(b["src"]) < 42)
        if item:
            return item
    if b.get("section_heading") or b["kind"] == "title" and len(b["src"]) < 83:
        centered = abs(r.x0 + r.x1 - w) < 20 or (
            b.get("column") and r.width < w * 0.26 and b["src"].isupper()
        )
        if not centered:
            room.x0 = max(room.x0, r.x0 - 1)
        return jt.fit(
            text,
            room,
            min(14, max(9.8, size)),
            6.6,
            bold=True,
            align="center" if centered else "left",
            center=True,
        )
    if b.get("cell") or b.get("art_label") or len(b["src"]) < 42 and size <= 10:
        if b.get("bound"):
            bound = fitz.Rect(b["bound"])
            if not (bound & r).is_empty:
                room &= bound + (0.5, 0.3, -0.5, -0.3)
        return jt.fit(text, room, min(10.4, max(7.1, size)), 6.0, align="center", center=True)
    caption = b["kind"] == "caption"
    small = caption or size < 7.6
    default = min(11.5, max(7.1 if small else 8.7, size))
    if r.width > w * 0.30:
        inset = fitz.Rect(max(room.x0, r.x0), room.y0, min(room.x1, r.x1 + 1), room.y1)
        first = jt.fit(text, inset, default, default * 0.9, justify=True)
        if first:
            return first
    return jt.fit(text, room, default, 6.15 if small else max(6.6, size * 0.73), justify=True)


def _room_clear(plan, barriers):
    if not plan:
        return False
    r = fitz.Rect(plan["rect"])
    return all((r & other).width < 0.54 or (r & other).height < 0.54 for other in barriers)


def _captions(moving, blocks, limits, w, h):
    """Place a separate caption number on the same line as its own caption.

    The original page can interleave chart OCR between two native spans.
    Pair by baseline and proximity. Only an unedited final molecular formula
    on the next line may follow a caption into its new location.
    """
    from .quality import is_chemical

    used = set()
    for lead in moving:
        if lead["kind"] != "caption" or not re.fullmatch(
            r"(?:Figure|Table|Fig\.)\s*\d+[.:]", lead["src"], re.I
        ):
            continue
        a = fitz.Rect(lead["rect"])
        matches = [
            b
            for b in moving
            if b["kind"] == "text"
            and b["id"] not in used
            and b.get("lines")
            and not b.get("cell")
            and not b.get("reference")
            and abs(b["lines"][0][1] - a.y0) < 1
            and -0.5 < b["lines"][0][0] - a.x1 < 1.25 * lead["size"]
            and abs(b["size"] - lead["size"]) < 1
            and len(b["src"]) > 24
        ]
        if len(matches) != 1:
            continue
        text = matches[0]
        r = a | fitz.Rect(text["rect"])
        tails = []
        if not re.search(r"[.?!。]$", text["src"]):
            for b in blocks:
                if not b.get("preserve") or b["kind"] != "text" or b["src"] != b.get("text"):
                    continue
                if any(
                    b.get(k)
                    for k in (
                        "skip",
                        "locked",
                        "confirmed",
                        "source_unverified",
                        "ocr",
                        "cell",
                        "inside_art",
                        "rotated",
                        "error",
                        "pending",
                    )
                ):
                    continue
                if -0.5 < b["rect"][1] - r.y1 < text["size"] and abs(b["rect"][0] - r.x0) < 2:
                    m = re.fullmatch(r"\(([A-Za-z0-9₀-₉]+)\)[.]?", b["src"])
                    if m and is_chemical(m[1]):
                        tails.append(b)
        if len(tails) > 1:
            continue
        if tails:
            r |= fitz.Rect(tails[0]["rect"])
        members = [lead, text, *tails]
        keys = {b["id"] for b in members}
        barriers = limits(keys)
        bounds = _bounds(r, barriers, w, h, extend=1.5, drop=6, rise=1)
        if any((bounds & other).get_area() > 1 for other in barriers):
            continue
        content = lead["text"] + "   " + text["text"] + (tails[0]["src"] if tails else "")
        item = jt.fit(content, bounds, min(10.4, max(8.6, text["size"])), 6.75, leading=1.36, justify=True)
        if not _room_clear(item, barriers) or not item["entries"][0][2].startswith(lead["text"]):
            continue
        plans = {text["id"]: item}
        item["cluster"] = keys
        for b, n in [(lead, 0)] + [(t, -1) for t in tails]:
            x, baseline, line, gaps, gap = item["entries"][n]
            size = item["size"]
            if n == -1:
                if not line.endswith(b["src"]):
                    break
                x += jt.length(line[: -len(b["src"])]) * size + len(gaps) * gap
            y = baseline - 0.87 * size
            plans[b["id"]] = dict(
                item, entries=[], rect=boxlist([x, y, x + jt.length(b["text"]) * size, y + size])
            )
        if len(plans) == len(keys):
            used.update(keys)
            yield plans


def compose(page, blocks, meta):
    if not eligible(meta) or page.rotation or any(page.annots(types=[fitz.PDF_ANNOT_REDACT])):
        return
    if any(b.get("ocr") and not b.get("legend_only") for b in blocks):
        return
    w, h = meta["w"], meta["h"]
    if w < 210 or h < 250:
        return
    rectangles = {b["id"]: fitz.Rect(b["rect"]) for b in blocks}
    tab = journal_tables.rotated(page, blocks, meta)
    grid = tab["specs"] if tab else {}
    bits = [fitz.Rect(r) for r in meta.get("bitmaps", meta.get("images", ()))]
    masks = (
        bits
        + [fitz.Rect(r) for r in meta.get("images", ())]
        + [fitz.Rect(r) for r in meta.get("protected_insets", ())]
    )
    strokes = []
    for drawing in page.get_drawings():
        r = fitz.Rect(drawing["rect"])
        pad = max(0.28, (drawing.get("width") or 0) / 2)
        strokes.append(r + (-pad, -pad, pad, pad))
    rules = sorted((r for r in strokes if r.width > w * 0.3 and r.height < 2.5), key=lambda r: r.y0)
    guides = journal_tables.ruled_columns(blocks, rules)
    # A first paragraph below a ruled page header can also fall inside the
    # nominal header band. Require a separate printed page number above it.
    page_numbers = [
        rectangles[b["id"]]
        for b in blocks
        if b["rect"][1] < h * 0.1 and re.fullmatch(r"\s*\d+(?:\s*(?:of|/)\s*\d+)?\s*", b["src"], re.I)
    ]
    head = next(
        (
            r
            for r in rules
            if r.width >= w * 0.6
            and r.y1 < h * 0.13
            and any(p.y1 <= r.y0 and r.x0 - 1 <= p.x0 <= r.x1 for p in page_numbers)
        ),
        None,
    )
    barriers = [*masks, *strokes]
    if tab:
        barriers.append(tab["area"])
    table_ids = set(grid)
    frozen = {k: r for k, r in rectangles.items() if k not in table_ids}
    outputs = {}
    moving = []
    labels = []
    for b in blocks:
        key = b["id"]
        if key in grid:
            outputs[key] = [
                dict(
                    page=page.number,
                    method="table",
                    rect=grid[key][0]["rect"],
                    source_rect=b["rect"],
                    size=grid[key][0]["size"],
                    journal_role="upright_table",
                )
            ]
            continue
        loc = dict(page=page.number, rect=b["rect"], method="source")
        outputs[key] = [loc]
        if not b.get("text") or b["src"] == b["text"] or (b.get("preserve") and not b.get("confirmed")):
            continue
        loc.update(method="overflow", reason="原位空间不足，保留原文，请在工作台调整")
        if b.get("force_flow") and not b.get("reference") or b.get("unrenderable"):
            continue
        if (
            b.get("legend_only")
            or b.get("rotated")
            or b.get("ocr")
            or b.get("inside_art")
            and not b.get("cell")
        ):
            if b.get("art_label"):
                labels.append(b)
            continue
        if any(rectangles[key].intersects(r) for r in masks):
            if b.get("art_label"):
                labels.append(b)
            continue
        moving.append(b)
    # Fit text without mutating the page. Keep track of each occupied region,
    # including unchanged graphics and the original location of pending blocks.
    moves = {}

    def obstacles(excluded):
        return [
            *barriers,
            *(r for k, r in frozen.items() if k not in excluded),
            *(fitz.Rect(v["rect"]) for v in moves.values()),
        ]

    for captions in _captions(moving, blocks, obstacles, w, h):
        moves.update(captions)
    for g in _cohorts([b for b in moving if b["id"] not in moves], w):
        keys = {b["id"] for b in g}
        limits = obstacles(keys)
        rect = fitz.Rect(g[0]["rect"])
        for b in g[1:]:
            rect |= fitz.Rect(b["rect"])
        room = _bounds(rect, limits, w, h, extend=15, drop=15, rise=3)
        for pad in (0.0, 0.5, 1.0):
            area = fitz.Rect(
                max(room.x0, rect.x0 - pad * 14), room.y0, min(room.x1, rect.x1 + pad * 14), room.y1
            )
            if area.is_empty or any((area & o).get_area() > 2 for o in limits):
                continue
            spec = _flow(g, area)
            if spec and all(_room_clear(v, limits) for v in spec.values()):
                moves.update(spec)
                break
    for b in sorted(moving, key=lambda b: b["rect"][1]):
        key = b["id"]
        if key in moves:
            continue
        r = rectangles[key]
        limits = obstacles({key})
        if b.get("running") and head is not None and head.y1 < r.y0 < h * 0.18:
            b = dict(b, running=False)
        guide = guides.get(key)
        extend = 55 if guide and guide[2] else 30 if b["kind"] == "title" else 15
        room = _bounds(r, limits, w, h, extend=extend, drop=17, rise=4)
        item = _fit_block(b, r, room, w, guide)
        if not _room_clear(item, limits):
            if b.get("art_label"):
                labels.append(b)
            continue
        moves[key] = item

    drawings = {}
    for b in labels:
        k = b["id"]
        if not b.get("ocr"):
            spec = chart_labels.native(page, b, blocks)
            if spec:
                moves[k] = spec
            continue
        data, reason = chart_labels.raster(page, b, blocks, [plan["rect"] for plan in drawings.values()])
        if not data:
            outputs[k][0]["reason"] = reason + "，原图保留"
            continue
        box = fitz.Rect(data["rect"]) | fitz.Rect(data["cover"])
        if any(box.intersects(fitz.Rect(item["rect"])) for item in moves.values()):
            outputs[k][0]["reason"] = "图例与正文相邻，原图保留"
            continue
        if any(fitz.Rect(data["rect"]).intersects(fitz.Rect(other["rect"])) for other in drawings.values()):
            outputs[k][0]["reason"] = "图例与相邻标签重叠，原图保留"
            continue
        drawings[k] = data
        outputs[k] = [chart_labels.placement(page, b, data)]
    # No removal may intersect the glyph area of a retained block. Iterate if
    # rejecting one move makes its neighbours unsafe to erase.
    lines = {b["id"]: [fitz.Rect(q) for q in b["lines"]] for b in blocks}
    for _ in range(len(moves) + 1):
        rejected = set()
        for k in moves:
            for q in lines[k]:
                cut = _cut(q)
                if any(
                    other not in moves and cut.intersects(r) and any(cut.intersects(x) for x in lines[other])
                    for other, r in frozen.items()
                ):
                    rejected.update(moves[k].get("cluster", {k}))
                    break
        if not rejected:
            break
        for k in rejected:
            moves.pop(k)
    if not (moves or drawings or tab):
        return
    links = page.get_links()
    specs = []
    for k, item in moves.items():
        for r in lines[k]:
            if not r.is_empty:
                page.add_redact_annot(_cut(r), fill=False, cross_out=False)
        specs.append(item)
        outputs[k] = [
            dict(
                page=page.number,
                rect=item["rect"],
                method="replace",
                source_rect=boxlist(rectangles[k]),
                size=item["size"],
                adjust="论文同页重排",
                journal_role="text",
            )
        ]
    if tab:
        page.add_redact_annot(tab["ink"], fill=(1, 1, 1), cross_out=False)
        specs.extend(item for seq in grid.values() for item in seq)
    if moves or tab:
        page.apply_redactions(images=0, graphics=0, text=0)
        remaining = page.get_links()
        for link in links:
            try:
                if not any(x["from"] == link["from"] for x in remaining):
                    page.insert_link(link)
            except (RuntimeError, ValueError):
                pass
    if tab:
        for x, y, u, weight in tab["rules"]:
            page.draw_line(
                (x, y), (u, y), color=(0.21, 0.27, 0.33) if weight > 0.4 else (0.56, 0.63, 0.68), width=weight
            )
    jt.draw(page, specs)
    chart_labels.paint(page, drawings)
    return outputs
