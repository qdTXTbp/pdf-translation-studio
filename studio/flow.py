"""Paginate actual lines. A source page owns every continuation it generates."""

from __future__ import annotations

import pymupdf as fitz

from . import artwork, scientific_fonts
from .annotations import reading_navigation
from .documents import boxlist, combine, coverage
from .quality import mostly_formula
from .typesetting import draw, place_copy, wrap

W, H = 595.28, 841.89
X, TOP, BOTTOM = 44.0, 66.0, H - 56.0
WIDTH = W - 2 * X
INK = (0.129, 0.118, 0.106)
GRAY = (0.32, 0.3, 0.27)
RED = (0.45, 0.18, 0.17)


def transfer_toc(source, out, origins):
    by_page = {}
    for i, p in enumerate(origins):
        by_page.setdefault(p, i + 1)
    toc = []
    for level, title, p in source.get_toc():
        target = by_page.get(p - 1)
        if target:
            toc.append([min(level, toc[-1][0] + 1 if toc else 1), title, target])
    if toc:
        out.set_toc(toc)


def _items(meta, blocks):
    # Group intact diagrams with the labels contained in them.
    groups = {}
    for b in blocks:
        if b.get("cell"):
            groups.setdefault(b["cell"][0], []).append(b)
    items = []
    for key, row in groups.items():
        box = fitz.Rect(combine([c["bound"] for c in row])) + (-1, -1, 1, 1)
        items.append(("table", box, row))
    taken = set()
    for im in meta.get("images", []):
        r = fitz.Rect(im)
        if r.width < 17 or r.height < 14 or any(coverage(r, b) > 0.65 for _, b, _ in items):
            continue
        labels = [
            b
            for b in blocks
            if artwork.protected(b)
            and not b.get("cell")
            and b["id"] not in taken
            and coverage(b["rect"], r) > 0.45
        ]
        taken.update(v["id"] for v in labels)
        items.append(("graphic", r, labels))
    # Anchor illustrations relative to the source blocks without sorting the columns again.
    before = {}
    handled = set()
    for kind, box, group in items:
        handled.update(b["id"] for b in group)
        index = (
            blocks.index(group[0])
            if group
            else next(
                (
                    i
                    for i, b in enumerate(blocks)
                    if b["rect"][1] >= box.y0 and b["rect"][0] < box.x1 + 5 and b["rect"][2] > box.x0 - 5
                ),
                len(blocks),
            )
        )
        before.setdefault(index, []).append((kind, box, group))
    for idx in range(len(blocks) + 1):
        yield from before.get(idx, [])
        if idx == len(blocks):
            break
        b = blocks[idx]
        if b["id"] in handled:
            continue
        if artwork.protected(b) or b.get("preserve") and (b.get("rich") or mostly_formula(b["src"])):
            yield ("graphic", fitz.Rect(b["rect"]) + (-0.5, -0.5, 0.5, 0.5), [b])
        else:
            yield ("text", fitz.Rect(b["rect"]), [b])


class Reader:
    def __init__(self, src, fixed, mapping, paired, stop, *, supplement=False):
        self.original = src
        self.fixed = fixed
        self.replaced = mapping
        self.paired = paired
        self.columns = 2 if paired else 1
        self.supplement = supplement
        self.doc = fixed if supplement else fitz.open()
        self.origins = []
        self.locations = {}
        self.intact = {}
        self.stop = stop

    def new_sheet(self):
        if self.stop():
            raise InterruptedError()
        pos = len(self.origins) if self.supplement and len(self.origins) < len(self.doc) else -1
        self.sheet = self.doc.new_page(pno=pos, width=self.columns * W, height=H)
        self.origins.append(self.index)
        self.sequence += 1
        header = fitz.TextWriter(self.sheet.rect)
        for col in range(self.columns):
            x = col * W + X
            label = "补充译文" if self.supplement else "原文" if self.paired and col == 0 else "译文"
            title = f"{label}     /     原第 {self.index + 1} 页"
            if self.sequence > 1:
                title += f"    ·    续 {self.sequence - 1}"
            draw(header, [title], x, 27, 9, 12)
            draw(header, [str(len(self.origins))], x + WIDTH - 24, H - 35, 9, 12)
            self.sheet.draw_line((x, 47), (x + WIDTH, 47), color=(0.73, 0.70, 0.67), width=0.5)
        if self.paired:
            self.sheet.draw_line((W, 0), (W, H), color=(0.83, 0.81, 0.78), width=0.7)
        if self.supplement:
            draw(header, ["返回原页"], W - X - 50, 27, 9, 12)
            self.sheet.insert_link(
                {
                    "kind": fitz.LINK_GOTO,
                    "from": fitz.Rect(W - X - 54, 20, W - X, 42),
                    "page": self.anchor_page,
                    "to": fitz.Point(0, 0),
                }
            )
        header.write_text(self.sheet, color=GRAY)
        self.y = TOP

    def record(self, b, r, method, **meta):
        self.locations.setdefault(b["id"], []).append(
            {
                "page": self.sheet.number,
                "rect": boxlist(r),
                "method": method,
                "continued": self.sequence > 1,
                **meta,
            }
        )

    def paragraph(self, b):
        title = b["kind"] == "title"
        size = 16.0 if title else 10.5 if b["kind"] in ("caption", "cell") else 12.0
        step = size * 1.63
        txt = b["text"] or b["src"]
        legend = b.get("art_label") and txt != b["src"]
        if legend and not self.paired:
            txt = b["src"] + "　→　" + txt
        if legend and b.get("panel") and not self.supplement:
            txt = b["panel"] + "　" + txt
        original = b["src"]
        if ref := b.get("reference"):
            original = ref["original"]
            if self.supplement:
                txt = f"[{ref['number']}]  " + b["src"] + "\n" + txt
            else:
                txt = ref["prefix"] + txt + ref["suffix"]
        source = wrap(original, WIDTH, size) if self.paired else []
        target = wrap(txt, WIDTH, size)
        count = max(len(source), len(target))
        ix = 0
        while ix < count:
            capacity = int((BOTTOM - self.y) / step)
            if capacity < min(2, count - ix):
                self.new_sheet()
                capacity = int((BOTTOM - self.y) / step)
            take = min(count - ix, capacity)
            if count - ix - take == 1 and take > 2:
                take -= 1
            writer = fitz.TextWriter(self.sheet.rect)
            if self.paired:
                draw(writer, source[ix : ix + take], X, self.y, size, step)
            x = X + (self.columns - 1) * W
            draw(writer, target[ix : ix + take], x, self.y, size, step)
            scientific_fonts.finish(writer, self.sheet, color=RED if title else INK)
            new_y = self.y + step * take
            # Paired continuations can carry only the longer source column.
            # Preserve the navigation anchor without claiming translated ink there.
            n_target = max(0, min(take, len(target) - ix))
            self.record(
                b,
                (x, self.y, x + WIDTH, self.y + step * n_target if n_target else new_y),
                ("legend" if legend else "paragraph") if n_target else "source_continuation",
                size=size,
            )
            self.y = new_y
            ix += take
        self.y += 8 if title else 10

    def figure(self, box, group, table):
        page = self.original[self.index]
        box &= fitz.Rect(0, 0, page.cropbox.width, page.cropbox.height)
        if box.is_empty:
            for b in group:
                self.paragraph(b)
            return
        view = box * page.rotation_matrix
        scale = min(WIDTH / view.width, (BOTTOM - TOP - 4) / view.height, 1.5 if table else 1.18)
        ww, hh = view.width * scale, view.height * scale
        if self.y + hh > BOTTOM:
            self.new_sheet()
        for col in range(self.columns):
            x = col * W + X + (WIDTH - ww) / 2
            dst = fitz.Rect(x, self.y, x + ww, self.y + hh)
            changed = any(self.replaced[v["id"]][0]["method"] == "replace" for v in group)
            doc = self.original if not changed or self.paired and col == 0 else self.fixed
            place_copy(self.sheet, dst, doc, self.index, clip=box)
        for b in group:
            current = self.replaced[b["id"]][0]
            part = (fitz.Rect(current["rect"]) * page.rotation_matrix) * view.torect(dst)
            extra = {"size": round(scale * current["size"], 3)} if current.get("size") else {}
            self.record(b, part, "table" if current["method"] == "replace" else "graphic", **extra)
        self.y += hh + 10
        for b in group:
            if self.replaced[b["id"]][0]["method"] == "overflow":
                self.paragraph(b)

    def append(self, i, meta, blocks):
        self.index = i
        self.sequence = 0
        if meta.get("skip") or meta.get("original_only"):
            # Out-of-range and unsupported pages must keep their native geometry.
            src = self.original[i]
            size = src.rect
            self.sheet = self.doc.new_page(width=self.columns * size.width, height=size.height)
            self.origins.append(i)
            shift = (self.columns - 1) * size.width
            self.intact[i] = shift
            for col in range(self.columns):
                delta = col * size.width
                place_copy(self.sheet, size + (delta, 0, delta, 0), self.original, i)
            for block in blocks:
                area = fitz.Rect(block["rect"]) * src.rotation_matrix
                self.record(block, area + (shift, 0, shift, 0), "source")
            return
        self.new_sheet()
        if not blocks or meta["scan"] or meta["rot"] or meta.get("partial_ocr"):
            # Complex scans have no reliable image/text separation. Retain a facsimile
            # including all non-text detail and append the editable reading paragraphs.
            retained = [b for b in blocks if artwork.protected(b)]
            self.figure(fitz.Rect(0, 0, meta["w"], meta["h"]), retained, False)
            for b in blocks:
                if not artwork.protected(b):
                    self.paragraph(b)
            return
        for kind, box, group in _items(meta, blocks):
            if kind == "text":
                self.paragraph(group[0])
            else:
                self.figure(box, group, kind == "table")


def paginate(src, fixed, mapping, pages, groups, paired, stop, emit):
    reader = Reader(src, fixed, mapping, paired, stop)
    for i, meta in enumerate(pages):
        emit(i, len(pages), "逐段对照" if paired else "阅读排版")
        reader.append(i, meta, groups[i])
    transfer_toc(src, reader.doc, reader.origins)
    reading_navigation(
        src, reader.doc, reader.origins, groups, reader.locations, W if paired else 0, stop, reader.intact
    )
    return reader.doc, reader.origins, reader.locations


def supplements(src, fixed, mapping, pages, groups, stop, emit):
    """Insert visible overflow only. Never paint on an unsafe original region."""
    reader = Reader(src, fixed, mapping, False, stop, supplement=True)
    for i, meta in enumerate(pages):
        if stop():
            raise InterruptedError()
        emit(i, len(pages), "排入补充译页")
        base = len(reader.origins)
        reader.origins.append(i)
        reader.index = i
        reader.anchor_page = base
        reader.sequence = 0
        for number, b in enumerate(groups[i], 1):
            key = b["id"]
            first = dict(mapping[key][0], page=base)
            if first["method"] != "overflow":
                reader.locations[key] = [first]
                continue
            if not reader.sequence or reader.y + 74 > BOTTOM:
                reader.new_sheet()
            marker = fitz.TextWriter(reader.sheet.rect)
            label = f"原第 {i + 1} 页  ·  第 {number} 段    /    返回原段"
            if b.get("art_label"):
                field = b.get("art_index", {})
                where = " · ".join(str(v) for v in (field.get("row"), field.get("column")) if v)
                if b.get("figure"):
                    where = f"图 {b['figure']} " + b.get("panel", "")
                label = f"图表译名 {number}   {where[:33]}    /    返回原第 {i + 1} 页"
            draw(marker, [label], X, reader.y, 9, 12)
            scientific_fonts.finish(marker, reader.sheet, color=RED)
            # Navigate to the original paragraph in this edition, including
            # the right pane of a bilingual spread. Source links stay intact.
            target = fitz.Point(*b["rect"][:2]) * src[i].rotation_matrix
            reader.sheet.insert_link(
                dict(
                    kind=fitz.LINK_GOTO,
                    **{"from": fitz.Rect(X, reader.y - 2, X + 205, reader.y + 15)},
                    page=base,
                    to=target,
                )
            )
            reader.y += 20
            reader.paragraph(b)
            for row in reader.locations[key]:
                row.update(
                    method="legend" if b.get("art_label") else "continuation",
                    origin_rect=b["rect"],
                    ordinal=number,
                )
            first.update(method="anchor", ordinal=number)
            reader.locations[key].append(first)
    transfer_toc(src, reader.doc, reader.origins)
    return reader.origins, reader.locations
