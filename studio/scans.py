"""Keep the scan as artwork and recover text above it, one page at a time."""

from __future__ import annotations

import re

import pymupdf as fitz

from .documents import area, boxlist, coverage

CAPTION = re.compile(r"^(?:fig(?:ure)?|table|图|表)\s*[.．]?\s*\d", re.I)


def invisible_text(page):
    """Quick preflight, before starting OCR or loading image pixels."""
    spans = page.get_texttrace()
    total = sum(len(span["chars"]) for span in spans)
    hidden = sum(len(span["chars"]) for span in spans if span["type"] == 3 or span.get("opacity") == 0)
    return bool(total and hidden >= total * 0.55)


def hidden_layer(lines, images):
    if not images or not lines:
        return False
    hidden = sum(len(v["src"]) for v in lines if v.get("hidden"))
    return hidden > 0 and hidden >= 0.55 * sum(len(v["src"]) for v in lines)


def prose(text):
    return bool(
        len(re.findall(r"[a-zA-ZÀ-ɏ]{2,}", text)) >= 5
        or len(re.findall(r"[\u3400-\u9fffぁ-ヿ가-힣]", text)) >= 10
        or len(text) >= 38
        and sum(c.isalpha() for c in text) > 0.5 * len(text)
    )


def _cy(row):
    return (row["rect"][1] + row["rect"][3]) / 2


def _fold(s):
    return "".join(c for c in s.casefold() if c.isalnum())


def combine_layers(native, detected):
    """Use OCR on the printed page, retaining a native row if OCR missed it."""
    detected = [dict(v) for v in detected]
    result = list(detected)
    for item in native:
        r = fitz.Rect(item["rect"])
        overlaps = []
        for row in detected:
            box = fitz.Rect(row["rect"])
            if abs(_cy(row) - _cy(item)) > max(box.height, r.height) * 0.42:
                continue
            if min(box.x1, r.x1) - max(box.x0, r.x0) >= min(r.width, box.width) * 0.48:
                overlaps.append(row)
        if not overlaps:
            if "\ufffd" not in item["src"]:
                result.append({**item, "ocr": True, "rich": False, "color": 0, "hidden": True})
            continue
        if len(overlaps) != 1:
            continue
        match = overlaps[0]
        box = fitz.Rect(match["rect"])
        if min(box.width, r.width) < 0.8 * max(box.width, r.width):
            continue
        raw, scanned = item["src"], match["src"]
        # Embedded words can recover spaces lost by OCR. Avoid trusting an
        # invisible layer that disagrees with the print or has broken encoding.
        if _fold(raw) == _fold(scanned) and len(raw.split()) > len(scanned.split()):
            if not re.search(r"\b[A-Za-z] [a-z]{1,3} [a-z]", raw):
                match["src"] = raw
        elif prose(raw) and not prose(scanned) and len(scanned) < 0.45 * len(raw):
            match["src"] = raw
            match["risk"] = "核对原有文字层"
    return result


def background_images(images, lines, w, h):
    """Separate scan layers, including cropped masks, from independent figures."""
    page_area = w * h
    visible = []
    for img in images:
        if area(img) >= 0.64 * page_area:
            continue
        inside = [v for v in lines if coverage(v["rect"], img) > 0.72]
        wide = fitz.Rect(img).width >= 0.65 * w
        if area(img) >= 0.10 * page_area and (
            sum(prose(v["src"]) for v in inside) >= 3 or wide and len(inside) >= 8
        ):
            continue
        visible.append(img)
    return visible


def _ink(page):
    import numpy as np

    scale = min(3, 3000 / max(page.rect.width, page.rect.height))
    matrix = page.derotation_matrix * fitz.Matrix(scale, scale)
    pix = page.get_pixmap(matrix=matrix, colorspace=fitz.csGRAY, alpha=False, annots=False)
    gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    return gray < 155, scale


def _graphics(ink, scale, lines, cells):
    """Locate continuous artwork, avoiding prose, table rules and captions."""
    import numpy as np

    dense = ink.sum(axis=1) > max(3, 0.004 * ink.shape[1])
    edges = np.where(np.diff(np.r_[False, dense, False].astype(int)))[0].reshape(-1, 2)
    regions = []
    for start, end in edges:
        if end - start < 54 * scale:
            continue
        y0, y1 = start / scale, end / scale
        members = [v for v in lines if y0 < _cy(v) < y1]
        if any(prose(v["src"]) for v in members) or sum(y0 < (r[1] + r[3]) / 2 < y1 for r, _ in cells) >= 3:
            continue
        x = np.flatnonzero(ink[start:end].sum(axis=0) > 2)
        if not len(x) or x[-1] - x[0] < 45 * scale:
            continue
        # Include axes and short nearby labels, stopping at the first caption.
        box = fitz.Rect(x[0] / scale - 3, y0 - 4, x[-1] / scale + 3, y1 + 1)
        for row in sorted(lines, key=_cy):
            if _cy(row) < y1:
                continue
            if row["rect"][1] > box.y1 + 16 or CAPTION.match(row["src"]) or prose(row["src"]):
                break
            box.include_rect(row["rect"])
        regions.append(boxlist(box))
    return regions


def _refine(lines, ink, scale):
    """Find gutters in the pixels. OCR font boxes routinely overlap adjacent rows."""
    import numpy as np

    height, width = ink.shape
    rects = [fitz.Rect(row["rect"]) for row in lines]
    centers = [_cy(row) for row in lines]
    for i, (row, r, cy) in enumerate(zip(lines, rects, centers)):
        if row.get("rot") or r.height > 35 or r.is_empty:
            continue
        top, bottom = max(0, r.y0 - 0.6), min(height / scale, r.y1 + 0.6)
        x0, x1 = max(0, r.x0 - 1.0), min(width / scale, r.x1 + 1.0)
        for j, (other, oy) in enumerate(zip(rects, centers)):
            if i == j or other.y1 < top - 3 or other.y0 > bottom + 3:
                continue
            if abs(oy - cy) < 0.43 * min(other.height, r.height):
                if other.x1 <= r.x0:
                    x0 = max(x0, (r.x0 + other.x1) / 2)
                elif other.x0 >= r.x1:
                    x1 = min(x1, (r.x1 + other.x0) / 2)
                continue
            if other.x1 <= r.x0 or other.x0 >= r.x1:
                continue
            if oy < cy:
                top = max(top, (cy + oy) / 2)
            else:
                bottom = min(bottom, (cy + oy) / 2)
        left, right = max(0, round(x0 * scale)), min(width, round(x1 * scale))
        if right <= left or bottom - top < 2:
            continue
        center = (top + bottom) / 2

        # Use a tight band around the geometric seam to avoid shaving
        # ascenders and descenders when adjacent paragraphs have different sizes.
        def seam(y, direction, left=left, right=right, center=center):
            idx = round(y * scale)
            span = max(1, round(min(1.6, abs(center - y) * 0.3) * scale))
            lo, hi = max(0, idx - span), min(height, idx + span + 1)
            if hi <= lo:
                return y
            counts = ink[lo:hi, left:right].sum(axis=1)
            dist = np.abs(np.arange(lo, hi) - idx)
            best = int(np.argmin(counts + dist * 0.45))
            return (lo + best + direction * 0.5) / scale

        top, bottom = seam(top, -1), seam(bottom, 1)
        if bottom - top <= 2:
            continue
        row["rect"] = boxlist((x0, top, x1, bottom))
        row["size"] = round(max(5, min(row["size"], (bottom - top) * 0.85)), 2)


def prepare(page, lines, cells):
    """Return reading order and artwork masks for pages with an OCR backdrop."""
    lines = sorted(lines, key=lambda v: (_cy(v), v["rect"][0]))
    for line in lines:
        text = re.sub(r"^F[1l]G\.?\s*(?=\d)", "Fig. ", line["src"], flags=re.I)
        text = re.sub(r"^(Table|Figure)(?=\d)", r"\1 ", text, flags=re.I)
        line["src"] = re.sub(r"^(Table \d+)(?=Continued)", r"\1 — ", text, flags=re.I)
    ink, scale = _ink(page)
    for line in lines:
        if not line.get("hidden"):
            continue
        x, y, u, v = (max(0, round(i * scale)) for i in line["rect"])
        region = ink[y:v, x:u]
        if not region.size or region.sum() < max(4, 0.003 * region.size):
            line.update(unsafe=True, risk="隐藏文字位置没有相应墨迹，已保留")
        else:
            line["risk"] = line.get("risk") or "核对原有隐藏文字与印刷行"
    graphics = _graphics(ink, scale, lines, cells)
    _refine(lines, ink, scale)
    # Cluster one printed row before ordering its fragments left to right.
    rows = []
    for line in lines:
        if not rows or abs(_cy(line) - _cy(rows[-1][0])) > 2.8:
            rows.append([])
        rows[-1].append(line)
    ordered = []
    for row in rows:
        for part in sorted(row, key=lambda v: v["rect"][0]):
            part["ocr"] = True
            part["color"] = 0
            part["rich"] = False
            part["backdrop"] = True
            part["src"] = re.sub(r"(?<=[a-z])([,;])(?=[A-Za-z])", r"\1 ", part["src"])
            part["src"] = re.sub(r"(?<=[a-z])\.(?=[A-Z])", ". ", part["src"])
            ordered.append(part)
    return ordered, graphics


def continues(prev, line):
    """Preserve single-column paragraph flow across unrelated hidden PDF groups."""
    a, b = fitz.Rect(prev["rect"]), fitz.Rect(line["rect"])
    step = _cy(line) - _cy(prev)
    pitch = max(a.height, b.height)
    if not 0.52 * pitch < step < max(8, 1.4 * pitch) or step > min(a.height, b.height) * 1.85:
        return False
    if prev.get("rot") or line.get("rot") or prev.get("art") or line.get("art"):
        return False
    first, second = prev["src"], line["src"]
    marker = r"^(?:\([\da-zA-Z]+\)|\d{1,3}[.)])\s*(?=[A-ZÀ-ɏ])"
    if CAPTION.match(second) or re.match(marker, second):
        return False
    if first.isupper() != second.isupper() and (first.isupper() or len(second) > 5):
        return False
    if any(re.search(r"(?:\.\s*){3,}", s) for s in (first, second)):
        return False
    hanging = bool(re.match(marker, first))
    body = prose(first) and (abs(b.x0 - a.x0) < 6 or hanging or first.endswith("-"))
    if abs(prev["size"] - line["size"]) > max(
        2.5, max(prev["size"], line["size"]) * (0.44 if body else 0.30)
    ):
        return False
    centered = abs(a.x0 + a.x1 - b.x0 - b.x1) < 9
    if centered and (CAPTION.match(prev["src"]) or prev["src"].isupper() and line["src"].isupper()):
        return True
    if not (prose(prev["src"]) or prose(line["src"])):
        return False
    if not -max(18, pitch * 1.6) <= b.x0 - a.x0 < (23 if hanging else max(5, pitch * 0.48)):
        return False
    if a.x1 < b.x1 - max(20, 0.21 * b.width) and not prev["src"].endswith("-"):
        return False
    return bool(min(a.x1, b.x1) - max(a.x0, b.x0) > 0.35 * min(a.width, b.width))
