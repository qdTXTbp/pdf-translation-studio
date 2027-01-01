"""Deterministic line breaking and safe editing regions in unrotated coordinates."""

from __future__ import annotations

import re
from functools import lru_cache

import pymupdf as fitz

from . import artwork, scientific_fonts
from .documents import boxlist, coverage

_SCRIPT = r"₀-₉⁰¹²³⁴-⁹"
_WORD = rf"[A-Za-zÀ-ɏ0-9{_SCRIPT}]+(?:[⁺⁻]|(?<=[₀-₉A-Z])\+(?![A-Za-z0-9]))?"
TOKEN = re.compile(
    r"[ \t]+|[（(【《「『“‘]?(?:"
    r"[+\-−]?\d+(?:[.,]\d+)*(?:[%％]|[ ]?(?:Å|μm|µm|nm|mm|km|mL|kPa|MPa|GPa|°[CF]?|cm|K)(?![A-Za-z])[⁺⁻⁰¹²³⁴-⁹]*)"
    rf"|{_WORD}(?:[.,:/_'\-–]{_WORD})*"
    r"|[^\n])[、，。？！：；”’】）》」』.,:;!?)%％]*"
)
CLOSING = frozenset("、，。？！：；”’】）》」』.,:;!?)]}%％")
OPENING = frozenset("“‘【（《「『([{")


def face():
    return scientific_fonts.font(-1)


@lru_cache(8192)
def glyph_ok(char):
    return scientific_fonts.available(char)


def supported(text):
    return all(map(glyph_ok, set(text)))


@lru_cache(16384)
def length(s):
    return sum(
        scientific_fonts.font(index).text_length(run, fontsize=1) for index, run in scientific_fonts.runs(s)
    )


def wrap(text, width, size):
    """Avoid a lone Chinese character on a final line without increasing line count."""
    lines = _wrap(text, width, size)
    if (
        len(lines) > 1
        and "\n" not in text
        and width >= 14 * size
        and length(lines[-1]) * size < 0.24 * width
        and re.search(r"[\u3400-\u9fff]", text)
    ):
        for ratio in (0.94, 0.88, 0.82, 0.76):
            test = _wrap(text, width * ratio, size)
            if len(test) > len(lines):
                break
            if length(test[-1]) > length(lines[-1]):
                lines = test
            if length(lines[-1]) * size >= 0.32 * width:
                break
    return lines


def _wrap(text, width, size, measure=length):
    """Measure the same typeface used on the PDF. Break long identifiers losslessly."""
    limit = max(0.1, (width - 0.12) / size)
    lines = []
    for para in text.replace("\r\n", "\n").replace("\t", "  ").split("\n"):
        line = ""
        used = 0.0
        for token in TOKEN.findall(para):
            if not line and not token.strip():
                continue
            delta = measure(token)
            if used + delta <= limit:
                line += token
                used += delta
                continue
            if token.isspace():
                if line:
                    lines.append(line.rstrip())
                line = ""
                used = 0
                continue
            if line:
                line = line.rstrip()
                tail = ""
                if len(line) > 1 and (token[0] in CLOSING and not line[-1].isalnum() or line[-1] in OPENING):
                    tail = line[-1]
                    line = line[:-1]
                lines.append(line.rstrip())
                line = tail
                used = measure(tail)
            if used + delta <= limit:
                line += token
                used += delta
            else:
                for char in token:
                    adv = measure(char)
                    if line and used + adv > limit:
                        lines.append(line.rstrip())
                        line = ""
                        used = 0
                    line += char
                    used += adv
        if line or not para.strip():
            lines.append(line.rstrip())
    return lines or [""]


def _regions(b, blocks, meta, strict, rectangles=None):
    """Allow growth only into empty space within a column or a table cell."""
    r = fitz.Rect(b["rect"])
    origin = fitz.Rect(0, 0, meta["w"], meta["h"])
    if b.get("bound"):
        cell = fitz.Rect(b["bound"]) + (2.5, 1.5, -2.5, -1.5)
        # A scanned grid can have several printed rows inside one ruled cell.
        # Each block must keep its own row, including preserved numeric neighbours.
        shared = any(v["id"] != b["id"] and v.get("bound") == b["bound"] for v in blocks)
        if shared:
            cell &= fitz.Rect(cell.x0, r.y0, cell.x1, r.y1)
            for v in blocks:
                if v["id"] == b["id"] or v.get("bound") != b["bound"]:
                    continue
                peer = fitz.Rect(v["rect"])
                if peer.x1 <= r.x0 or peer.x0 >= r.x1:
                    if peer.y1 > r.y0 and peer.y0 < r.y1:
                        cell &= r
        if not cell.is_empty:
            r = cell
    r &= origin
    if r.is_empty:
        return
    rectangles = rectangles or {v["id"]: fitz.Rect(v["rect"]) for v in blocks}
    other = [box for key, box in rectangles.items() if key != b["id"]]
    other += [fitz.Rect(v) for v in meta.get("strokes", [])]
    other += [fitz.Rect(v) for v in meta.get("images", []) if coverage(r, v) < 0.5]
    if any(coverage(r, p) > 0.14 or coverage(p, r) > 0.16 for p in other):
        return
    yield r
    if b.get("bound") or b.get("inset") or strict:
        return
    right = meta["w"] - min(max(6, r.x0 * 0.09), 30)
    if b.get("column_bounds"):
        right = min(right, max(r.x1, b["column_bounds"][1] - 2))
    elif b.get("column") == 1:
        right = min(right, max(r.x1, meta["w"] * 0.496))
    if b.get("kind") == "title":
        right = min(right, r.x1 + min(35, r.width * 0.2))
    bottom = min(meta["h"] - 4, r.y1 + max(r.height * 1.15, 48))
    for p in other:
        if p.x0 >= r.x1 - 1 and p.y0 < r.y1 and p.y1 > r.y0:
            right = min(right, p.x0 - 2)
    right = max(r.x1, right)
    for p in other:
        if p.x0 < right and p.x1 > r.x0 and p.y0 >= r.y1 - 1.5:
            bottom = min(bottom, p.y0 - 1.2)
    room = fitz.Rect(r.x0, r.y0, right, max(r.y1, bottom)) & origin
    if room != r:
        yield room


def make_plan(b, blocks, meta, strict, occupied, rectangles=None):
    if b.get("rotated") or b.get("kind") == "figure" and not b.get("art_label"):
        return None
    text = b.get("text", "")
    if not text or b["src"] == text:
        return None
    if not supported(text):
        return None
    start = min(68.0, max(5.0, b["size"]))
    center = False
    if b.get("backdrop") and not b.get("cell"):
        r = fitz.Rect(b["rect"])
        pitch = r.height / max(1, len(b["lines"]))
        heading = b["kind"] == "title" or b["src"].isupper() and len(b["src"]) <= 128
        center = (
            (heading or b["kind"] == "caption")
            and not re.match(r"^Figure\s+\d+\s+[a-z]", b["src"])
            and abs(r.x0 + r.x1 - meta["w"]) < meta["w"] * 0.21
        )
        if 6 <= pitch <= 26 and not strict:
            # On scans an isolated capital or descender can skew the first OCR box.
            # Use the reconstructed line pitch for more even text across paragraphs.
            if len(b["lines"]) >= 2:
                start = pitch * (0.94 if heading else 0.80)
            elif center:
                start = max(start, min(pitch * 0.83, 12))
    start = max(6.8, start)
    floor = max(6.8, start * (0.90 if strict else 0.82 if meta.get("readable") else 0.71))
    boxes = list(_regions(b, blocks, meta, strict, rectangles))
    size = start
    while size > floor - 0.01:
        for box in boxes:
            if box.width < size * 0.6:
                continue
            lines = wrap(text, box.width, size)
            if not lines or any(length(t) * size > box.width + 0.12 for t in lines):
                continue
            for scale in (1.28, 1.16, 1.08):
                leading = size * scale
                needed = (len(lines) - 1) * leading + size
                if needed > box.height + 0.25:
                    continue
                y = box.y0 + min(
                    max(0, (box.height - needed) / 2), max(1, (fitz.Rect(b["rect"]).height - size) / 2)
                )
                width = max(length(t) for t in lines) * size
                x = box.x0
                if b.get("cell"):
                    src_box = fitz.Rect(b["rect"])
                    # Retain alignment and paddings instead of snapping to the grid edge.
                    margin = src_box.x0 - box.x0
                    trailing = box.x1 - src_box.x1
                    if abs(margin - trailing) < 3:
                        x = box.x0 + (box.width - width) / 2
                    elif trailing < margin * 0.4:
                        x = max(box.x0, box.x1 - max(0, trailing) - width)
                    else:
                        x = min(max(box.x0, src_box.x0), box.x1 - width)
                    y = min(max(box.y0, (src_box.y0 + src_box.y1 - needed) / 2), box.y1 - needed)
                if center and width < r.width:
                    x = r.x0 + (r.width - width) / 2
                bounds = fitz.Rect(x, y, x + width, y + needed)
                if any(_overlap(bounds, v) > 0.75 for v in occupied):
                    continue
                return dict(
                    rect=boxlist(bounds),
                    lines=lines,
                    size=round(size, 3),
                    step=leading,
                    centered=center,
                    adjust="缩小字号"
                    if size < start - 0.01
                    else "利用空白"
                    if len(lines) > len(b["lines"]) or bounds.x1 > b["rect"][2] + 0.5
                    else "",
                )
        if size <= floor + 0.01:
            break
        size = max(floor, size - 0.5)
    return None


def draw(writer, lines, x, y, size, step, centered=False):
    longest = max(map(length, lines)) if centered else 0
    for row, text in enumerate(lines):
        if text:
            left = x + (longest - length(text)) * size / 2 if centered else x
            baseline = y + row * step + size * 0.84
            for index, run in scientific_fonts.runs(text):
                font = scientific_fonts.font(index)
                writer.append((left, baseline), run, font=font, fontsize=size)
                left += font.text_length(run, fontsize=size)


def _overlap(a, b):
    return max(0, min(a.x1, b.x1) - max(a.x0, b.x0)) * max(0, min(a.y1, b.y1) - max(a.y0, b.y0))


def place_copy(dest, rect, source, index, clip=None):
    """MuPDF imports page contents without /Rotate. Apply it exactly once here."""
    page = source[index]
    rotation = page.rotation
    if not page.get_contents():
        return
    if rotation:
        page.set_rotation(0)
    try:
        dest.show_pdf_page(rect, source, index, clip=clip, rotate=-rotation)
    finally:
        if rotation:
            page.set_rotation(rotation)


def replace(page, blocks, meta, strict):
    rotation = page.rotation
    if rotation:
        page.set_rotation(0)
    try:
        return _replace(page, blocks, meta, strict)
    finally:
        if rotation:
            page.set_rotation(rotation)


def _replace(page, blocks, meta, strict):
    results = {}
    if meta.get("skip") or meta.get("original_only"):
        return {b["id"]: [dict(page=page.number, rect=b["rect"], method="source")] for b in blocks}
    occupied = []
    protected = any(True for _ in page.annots(types=[fitz.PDF_ANNOT_REDACT]))
    plans = []
    vector_ink = []
    if any(b.get("art_label") and not b.get("rotated") for b in blocks):
        for path in page.get_drawings():
            box = fitz.Rect(path["rect"])
            pad = max(0.5, (path.get("width") or 0) / 2)
            vector_ink.append(box + (-pad, -pad, pad, pad))
    rectangles = {v["id"]: fitz.Rect(v["rect"]) for v in blocks}
    ink = {v["id"]: [fitz.Rect(r) for r in v["lines"]] for v in blocks}
    protected_boxes = artwork.regions(meta, blocks)
    for b in blocks:
        key = b["id"]
        base = {"page": page.number, "rect": b["rect"], "method": "source"}
        results[key] = [base]
        if not b.get("text") or b["src"] == b["text"]:
            continue
        plan = (
            None
            if protected or artwork.locked(b) or b.get("force_flow")
            else make_plan(b, blocks, meta, strict or b.get("art_label", False), occupied, rectangles)
        )
        danger = False
        covers = []
        for line in b["lines"]:
            rect = fitz.Rect(line)
            # Intersect the centre of each line. PDF removal works on whole glyphs.
            cut = rect + (
                min(0.45, rect.width / 5),
                rect.height * 0.24,
                -min(0.45, rect.width / 5),
                -rect.height * 0.25,
            )
            if any(
                k != key and cut.intersects(box) and any(cut.intersects(part) for part in ink[k])
                for k, box in rectangles.items()
            ):
                danger = True
            covers.append((cut, rect))
        if plan and not b.get("inset"):
            footprints = [fitz.Rect(plan["rect"]), *(area if b.get("ocr") else cut for cut, area in covers)]
            if b.get("art_label"):
                danger |= not artwork.safe_label(b, meta, footprints, vector_ink)
            elif any(r.intersects(mask) for r in footprints for mask in protected_boxes):
                danger = True
        if not plan or danger:
            why = "原页含待处理密文标记" if protected else "区域重叠" if danger else "原区域容纳不下译文"
            if artwork.protected(b):
                why = "此处翻译可能遮盖图表，请核查原位译区"
            base.update(method="overflow", reason=why)
            continue
        for cut, rect in covers:
            page.add_redact_annot(cut, fill=False, cross_out=False)
        plans.append((b, plan, covers))
        occupied.append(fitz.Rect(plan["rect"]))
        base.update(
            method="replace",
            rect=plan["rect"],
            source_rect=b["rect"],
            size=plan["size"],
            adjust=plan["adjust"],
        )
    if not plans:
        return results
    # Redaction removes links which touch a changed span. Restore the original targets.
    links = page.get_links()
    page.apply_redactions(images=0, graphics=0, text=0)
    remaining = page.get_links()
    for link in links:
        if not any(x["from"] == link["from"] for x in remaining):
            try:
                page.insert_link(link)
            except (RuntimeError, ValueError):
                pass
    writers = {}
    for b, plan, covers in plans:
        if b.get("ocr"):
            for _, r in covers:
                if b.get("bound"):
                    # Leave the printed table rules intact.
                    r = r & (fitz.Rect(b["bound"]) + (0.55, 0.55, -0.55, -0.55))
                if not r.is_empty:
                    page.draw_rect(r, color=None, fill=(1.0, 1.0, 1.0), overlay=True)
        c = b.get("color", 0)
        if c not in writers:
            writers[c] = fitz.TextWriter(page.rect * page.derotation_matrix)
        draw(writers[c], plan["lines"], *plan["rect"][:2], plan["size"], plan["step"], plan["centered"])
    # TextWriter 1.28.2 adds the *top* crop inset to the PDF bottom origin.
    # Map to the actual page transform, accounting for asymmetric crop and media boxes.
    cb = page.cropbox_position
    correction = (
        fitz.Matrix(1, 0, 0, -1, 0, page.rect.height)
        * ~page.transformation_matrix
        * fitz.Matrix(1, 0, 0, 1, -cb.x, -cb.y - page.mediabox.y0)
    )
    for color, writer in writers.items():
        scientific_fonts.finish(writer, page, color=fitz.sRGB_to_pdf(color), matrix=correction)
    return results
