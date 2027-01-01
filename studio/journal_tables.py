"""Recompose a positively identified, quarter-turned scientific table.

When evidence is incomplete, leave the native PDF alone. Only pure table
rules may be covered, and every printed entry must have a visible plan.
"""

from __future__ import annotations

import re

import pymupdf as fitz

from . import journal_type as jt
from .documents import combine


def ruled_columns(blocks, rules):
    """Infer alignment only in a ruled table with a title and recognised cells."""
    cells = [fitz.Rect(b["rect"]) for b in blocks if b.get("cell") and not b.get("rotated")]
    if not cells:
        return {}
    titles = sorted(
        (
            fitz.Rect(b["rect"])
            for b in blocks
            if b["kind"] == "caption" and re.match(r"^(?:Table|Tab\.)\s*\d+", b["src"], re.I)
        ),
        key=lambda r: r.y0,
    )
    guides = {}
    for i, title in enumerate(titles):
        end = titles[i + 1].y0 if i + 1 < len(titles) else float("inf")
        top = next(
            (q for q in rules if title.y1 - 1 <= q.y0 <= title.y1 + 20 and q.x0 - 1 <= title.x0 < q.x1), None
        )
        if top is None:
            continue
        bottom = [
            q
            for q in rules
            if top.y1 < q.y0 < end
            and abs(q.x0 - top.x0) < 2
            and abs(q.x1 - top.x1) < 2
            and any(q.y0 - 9 < r.y1 < q.y0 + 2 and top.x0 <= r.x0 < top.x1 for r in cells)
        ]
        if not bottom:
            continue
        area = fitz.Rect(top.x0 - 1, top.y0, top.x1 + 1, bottom[-1].y1 + 1)
        entries = [r for r in cells if area.contains(r)]
        if len(entries) < 3:
            continue
        for b in blocks:
            r = fitz.Rect(b["rect"])
            if not area.contains(r) or b["kind"] not in ("cell", "title", "text"):
                continue
            # A column of different-length values sharing the same start is
            # left aligned. Otherwise keep the source centre, not the centre
            # of the (usually asymmetric) free space around a short value.
            widths = [p.width for p in entries if abs(p.x0 - r.x0) < 0.8]
            left = len(widths) >= 3 and max(widths) - min(widths) > b["size"]
            guides[b["id"]] = (top.x0, top.x1, left)
    return guides


def value(b):
    idx = b.get("art_index") or {}
    if idx.get("row") and b.get("text") == b["src"] and not b.get("locked") and not b.get("confirmed"):
        key = idx["row"]
        if key.translate(str.maketrans("ᵃᵇᶜ", "abc")) == b["src"]:
            return key
    if (
        idx.get("header")
        and (not b.get("text") or b["text"] == b["src"])
        and not b.get("locked")
        and not b.get("confirmed")
    ):
        # Reuse the chemistry-aware column label only if it changes glyph
        # placement and no letters or digits. Leave the source record intact.
        label = idx.get("column", "")
        if label.translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")) == b["src"]:
            return label
    return b.get("text") or b["src"]


def _matrix(grid, group):
    columns, rows = grid["columns"], grid["rows"]
    if not (3 <= len(columns) <= 36 and 2 <= len(rows) <= 120) or grid.get("ambiguous"):
        return
    by_id = {b["id"]: b for b in group}
    header = [b for b in group if b.get("art_index", {}).get("header")]
    header.sort(key=lambda b: -b["rect"][3])
    if [b["art_index"]["column"] for b in header] != columns:
        return
    if len(grid["cells"]) != len(rows) or any(len(line) != len(columns) for line in grid["cells"]):
        return
    keys = [[e["block"] for cell in row for e in cell] for row in grid["cells"]]
    if any(not line or any(k not in by_id for k in line) for line in keys):
        return
    data = [[[by_id[e["block"]] for e in cell] for cell in row] for row in grid["cells"]]
    if any(len(line[0]) != 1 for line in data):
        return
    used = {b["id"] for b in header} | {k for line in keys for k in line}
    if len(used) != len(header) + sum(map(len, keys)):
        return
    # A final wrapped cell may fall below the last row's first baseline.
    # Only attach it when aligned with an evidenced column, inside the last row,
    # and still above the long footnotes in the sample-number column.
    last = max(by_id[k]["rect"][2] for k in keys[-1])
    first = min(b["rect"][0] for b in header)
    centers = [(b["rect"][1] + b["rect"][3]) / 2 for b in header]
    title = []
    notes = []
    for b in sorted(group, key=lambda row: row["rect"][0]):
        if b["id"] in used:
            continue
        r = fitz.Rect(b["rect"])
        if r.x1 < first + 1.5 and re.match(r"^(?:Table|Tab\.)\s*\d+", b["src"], re.I):
            title.append(b)
        elif r.x0 > last - 1 and (r.height > 66 or re.match(r"^[a-zᵃᵇᶜ*]\s", b["src"])):
            notes.append(b)
        elif last - 12 <= r.x0 <= last + 1.5:
            distances = sorted((abs(y - (r.y0 + r.y1) / 2), i) for i, y in enumerate(centers))
            if distances[0][0] > max(8, r.height * 0.46) or distances[1][0] - distances[0][0] < 1:
                return
            data[-1][distances[0][1]].append(b)
        else:
            return
    if len(title) != 1:
        return
    for row in data:
        for cell in row:
            cell.sort(key=lambda b: b["rect"][0])
    return title[0], [[[b] for b in header], *data], notes


def _weights(matrix, size, width):
    """Choose widths from the measured entries rather than distributing evenly."""
    pref = []
    lower = []
    for col in zip(*matrix):
        spans = [jt.length(value(b), i == 0) * size for i, cell in enumerate(col) for b in cell]
        if not spans:
            return
        numeric = [
            v
            for cell in col[1:]
            for b in cell
            if re.fullmatch(
                r"[\d.−+\-–<>∼% ()]+(?:ppm)?|[A-Z0-9\-]+[a-cᵃᵇᶜ]?|E\s*[⊥∥║‖~∼|]+\s*[abc]", (v := value(b))
            )
        ]
        n = max((jt.length(s) * size for s in numeric), default=0)
        low = max(2.1 * size, n + 0.5) + 3
        if len(matrix[0]) <= 10:
            # Keep short labels intact. Do not let a single long place name
            # or wrapped footnote crowd all other columns out of the table.
            low = max(low, min(max(spans), 4.1 * size) + 3.2)
        lower.append(low)
        pref.append(max(low, min(max(spans), 11.8 * size) + 3.8))
    if sum(lower) > width:
        return
    spare = width - sum(lower)
    total = sum(a - b for a, b in zip(pref, lower))
    widths = [b + (a - b) * min(1, spare / max(total, 0.01)) for a, b in zip(pref, lower)]
    extra = (width - sum(widths)) / len(widths)
    return [w + extra for w in widths]


def _sections(entries):
    """Recover subrows only from matching anchors in two different columns.

    A sample has shared fields, then e.g. two orientations and two figure
    numbers. Wrapped lines between these anchors belong to the same subrow.
    """
    whole = (len(entries), [(entries, max(h for _, h in entries))])
    start = next((i for i, (cell, _) in enumerate(entries) if len(cell) > 1), len(entries))
    if start < 1 or start >= len(entries) - 1:
        return whole
    marks = [b["rect"][0] for b, _, _ in entries[start][0]]
    ends = [b["rect"][0] for b, _, _ in entries[-1][0]]
    if len(marks) != len(ends) or any(abs(x - z) > 2.2 for x, z in zip(marks, ends)):
        return whole
    if any(z - x < 6 for x, z in zip(marks, marks[1:])):
        return whole
    groups = [[] for _ in marks]
    for items, _ in entries[start:]:
        bins = [[] for _ in marks]
        for item in items:
            x = item[0]["rect"][0]
            idx = sum(x >= mark - 3.25 for mark in marks) - 1
            if idx < 0:
                return whole
            bins[idx].append(item)
        if not all(bins):
            return whole
        for group, cell in zip(groups, bins):
            group.append((cell, sum(item[2] for item in cell)))
    return start, [(group, max(total for _, total in group)) for group in groups]


def _panel(matrix, width, size):
    widths = _weights(matrix, size, width)
    if not widths:
        return
    heights = []
    body = []
    for i, row in enumerate(matrix):
        entries = []
        for w, cell in zip(widths, row):
            items = []
            for b in cell:
                lines = jt.wrapped(value(b), w - 2.8, size, i == 0)
                if not lines or any(jt.length(s, i == 0) * size > w - 2.4 for s in lines):
                    return
                ht = (len(lines) - 1) * size * 1.21 + size + 0.85
                items.append((b, lines, ht))
            entries.append((items, sum(v[2] for v in items)))
        split, groups = _sections(entries)
        shared = max((h for _, h in entries[:split]), default=0)
        minimum = max(shared, sum(h for _, h in groups) + 2.8 * (len(groups) - 1))
        heights.append(minimum + (4 if not i else 2.8))
        body.append((entries[:split], groups if len(groups) > 1 else []))
    return widths, heights, body


def _partition(matrix, width, available):
    n = len(matrix[0])
    # Repeat the row key in each panel so sparse analyses remain traceable.
    for size in (9, 8.6, 8.2, 7.8, 7.4, 7.1, 6.8, 6.5, 6.2):
        for parts in range(1, min(6, n - 1) + 1):
            if parts * (len(matrix) * (size + 3.5) + 6) > available + 2:
                break
            if not parts == 1 and n < 10:
                break
            cols = [
                [0, *range(1 + round((n - 1) * i / parts), 1 + round((n - 1) * (i + 1) / parts))]
                for i in range(parts)
            ]
            panels = [_panel([[r[j] for j in cc] for r in matrix], width, size) for cc in cols]
            if any(v is None for v in panels):
                continue
            used = sum(sum(p[1]) for p in panels) + 8 * (parts - 1)
            if used <= available:
                return size, panels, min(7.0, (available - used) / (len(panels) * len(matrix)))


def _zone(page, blocks, group, meta):
    src = fitz.Rect(combine(b["rect"] for b in group))
    ink = src + (-1.3, -0.4, 1.8, 0.4)
    if not page.rect.contains(ink):
        return
    ids = {b["id"] for b in group}
    left = min(ink.x0, 0.05 * page.rect.width)
    right = max(ink.x1, 0.95 * page.rect.width)
    others = [fitz.Rect(b["rect"]) for b in blocks if b["id"] not in ids]
    others.extend(fitz.Rect(r) for r in meta.get("bitmaps", meta.get("images", [])))
    for path in page.get_drawings():
        r = fitz.Rect(path["rect"]) + (-0.25, -0.25, 0.25, 0.25)
        if r.intersects(ink):
            if (
                r.width > 2.5
                or r.height < 0.68 * ink.height
                or any(item[0] not in ("l", "re") for item in path["items"])
            ):
                return
        else:
            others.append(r)
    for rect in others:
        if rect.y1 <= ink.y0 or rect.y0 >= ink.y1:
            continue
        if rect.intersects(ink):
            return
        if rect.x0 >= ink.x1:
            right = min(right, rect.x0 - 5)
        if rect.x1 <= ink.x0:
            left = max(left, rect.x1 + 5)
    area = fitz.Rect(left, ink.y0, right, ink.y1)
    if area.width < 150 or area.is_empty:
        return
    # Source text lacking a corresponding table block is never erased.
    lines = [fitz.Rect(r) + (-1, -1, 1, 1) for b in group for r in b["lines"]]
    for word in page.get_text("words", clip=ink):
        center = (fitz.Point(*word[:2]) + fitz.Point(*word[2:4])) * 0.5
        if not any(r.contains(center) for r in lines):
            return
    return ink, area


def rotated(page, blocks, meta):
    grids = meta.get("rotated_tables", ())
    if len(grids) != 1 or grids[0].get("direction") != [0, -1]:
        return
    group = [
        b
        for b in blocks
        if b.get("rotated") and b.get("direction") == [0, -1] and not (b.get("legend_only") or b.get("ocr"))
    ]
    if not group or any(b.get("source_unverified") or b.get("force_flow") for b in group):
        return
    m = _matrix(grids[0], group)
    if not m:
        return
    area = _zone(page, blocks, group, meta)
    if not area:
        return
    ink, r = area
    title, matrix, notes = m
    specs = {}
    rules = []
    top = jt.fit(value(title), fitz.Rect(r.x0, r.y0, r.x1, r.y0 + 64), 10, 8, bold=True)
    if not top:
        return
    y = top["rect"][3] + 6
    specs[title["id"]] = [top]
    foot = 0
    for b in notes[::-1]:
        s = jt.fit(value(b), fitz.Rect(r.x0, 0, r.x1, 65), 7.4, 6.5, color=jt.SUB)
        if not s:
            return
        ht = s["rect"][3] + 2
        foot += ht + 1
        region = fitz.Rect(r.x0, r.y1 - foot, r.x1, r.y1 - foot + ht)
        spec = jt.fit(value(b), region, 7.4, 6.5, color=jt.SUB)
        if not spec:
            return
        specs[b["id"]] = [spec]
    split = _partition(matrix, r.width, r.y1 - foot - 6 - y)
    if not split:
        return
    size, panels, space = split
    for widths, heights, body in panels:
        rules.append((r.x0, y, r.x1, 0.8))
        for i, ((shared, groups), ht) in enumerate(zip(body, heights)):
            ht += space
            bands = [(0, y, ht, shared)]
            if groups:
                pad = (ht - sum(h for _, h in groups)) / len(groups)
                baseline = y
                for n, (cells, measure) in enumerate(groups):
                    if n:
                        rules.append((r.x0 + sum(widths[: len(shared)]), baseline, r.x1, 0.16))
                    bands.append((len(shared), baseline, measure + pad, cells))
                    baseline += measure + pad
            for start, top_y, height, cells in bands:
                x = r.x0 + sum(widths[:start])
                for (items, total), width in zip(cells, widths[start:]):
                    v = top_y + (height - total) / 2
                    for b, lines, h in items:
                        rect = fitz.Rect(x + 1.25, v, x + width - 1.25, v + h - 0.85)
                        spec = jt.plan(
                            lines,
                            rect,
                            size,
                            size * 1.21,
                            i == 0,
                            "center",
                            color=jt.SUB if not i else jt.INK,
                        )
                        specs.setdefault(b["id"], []).append(spec)
                        v += h
                    x += width
            y += ht
            rules.append((r.x0, y, r.x1, 0.6 if i in (0, len(heights) - 1) else 0.22))
        y += 8
    if set(specs) != {b["id"] for b in group}:
        return
    return dict(ink=ink, area=r, specs=specs, rules=rules)
