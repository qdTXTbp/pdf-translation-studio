"""Place Chinese labels on their printed sites, keeping plots and measured values intact."""

from __future__ import annotations

import re

import numpy as np
import pymupdf as fitz

from . import journal_type as jt
from .documents import boxlist

_SCALE = 5


def _pixels(page, rect):
    # Isolate a small neighbourhood. No full-page raster is used for writing.
    pad = min(6.0, max(3.8, min(rect.width, rect.height) * 0.42))
    pix = page.get_pixmap(
        clip=rect + (-pad, -pad, pad, pad),
        matrix=fitz.Matrix(_SCALE, _SCALE),
        alpha=False,
        annots=False,
        colorspace=fitz.csRGB,
    )
    if pix.width < 8 or pix.height < 8:
        return None, None
    pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    return pixels, fitz.Matrix(_SCALE, 0, 0, _SCALE, -pix.x, -pix.y)


def _slice(rect, img):
    r = rect.irect & fitz.IRect(0, 0, img.shape[1], img.shape[0])
    return np.s_[0:0, 0:0] if r.is_empty else np.s_[r.y0 : r.y1, r.x0 : r.x1]


def _background(pixels):
    # Most common colour bin, with the median of the actual samples in it.
    index = (
        (pixels[:, :, 0].astype(np.int32) // 16) * 256
        + (pixels[:, :, 1].astype(np.int32) // 16) * 16
        + pixels[:, :, 2] // 16
    )
    if not index.size:
        return
    mode = np.bincount(index.ravel()).argmax()
    return np.median(pixels[index == mode], axis=0).astype(np.uint8)


def _glyphs(ink, r, height):
    import cv2

    _, components, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    owned = np.zeros(len(stats), np.uint8)
    found = []
    for i, (x, y, w, h, area) in enumerate(stats[1:].tolist(), 1):
        if area < 3 or x <= 0 or y <= 0 or x + w >= ink.shape[1] or y + h >= ink.shape[0]:
            continue
        if not (r.x0 - 1 <= x + w / 2 <= r.x1 + 1 and r.y0 - 1 <= y + h / 2 <= r.y1 + 1):
            continue
        if (
            x < r.x0 - 0.36 * height
            or x + w > r.x1 + 0.22 * height
            or y < r.y0 - 0.17 * height
            or y + h > r.y1 + 0.17 * height
        ):
            continue
        if h > 1.20 * height or w > 2.4 * height or (w > 0.82 * height and h < 0.18 * height):
            continue
        owned[i] = 1
        found.append((x, y, w, h))
    return owned[components], found


def _markers(ink, r, height):
    """Retain isolated dots and round station symbols, including dots touching a word."""
    import cv2

    guard = np.zeros_like(ink)
    # Disks around a map name may be joined to its last letter by JPEG blur.
    distance = cv2.distanceTransform(ink, cv2.DIST_L2, 5)
    peaks = (distance == cv2.dilate(distance, np.ones((9, 9), np.uint8))) & (
        distance > max(2.8, height * 0.09)
    )
    for y, x in np.argwhere(peaks)[:128]:
        if r.y0 + height * 0.15 <= y < r.y1 - height * 0.16:
            continue
        radius = float(distance[y, x])
        if radius > height * 0.28:
            continue
        cv2.circle(guard, (int(x), int(y)), round(radius + 0.75), 1, -1)
    return guard


def _crossing(ink, r, height):
    """Isolate a long oblique boundary only with evidence on both sides of a label."""
    import cv2

    h, w = ink.shape
    if r.height < 1.4 * height or w < h:
        return None
    lines = cv2.HoughLinesP(ink, 1, np.pi / 180, max(12, int(h * 0.45)), minLineLength=h * 0.78, maxLineGap=1)
    for x, y, u, v in () if lines is None else lines.reshape(-1, 4).tolist():
        if abs(v - y) < 0.76 * h or abs(u - x) < 0.20 * h:
            continue
        slope = (u - x) / (v - y)
        a = np.arange(h, dtype=np.float32)[:, None] * slope + (x - y * slope)
        dx = np.arange(w) - a
        match = ink.astype(bool) & (np.abs(dx) < 5)
        top = np.flatnonzero((np.arange(h) < r.y0 - 1) & match.any(axis=1))
        base = np.flatnonzero((np.arange(h) > r.y1 + 1) & match.any(axis=1))
        if len(top) < 6 or len(base) < 6:
            continue
        outside = np.concatenate((top, base))
        offset = np.median(dx[outside][match[outside]])
        delta = dx - offset
        if (ink.astype(bool) & (abs(delta) < 1.7)).any(axis=1).sum() < 0.94 * np.count_nonzero(
            (a >= 0) & (a < w)
        ):
            continue
        width = max(0.95, np.median(match[outside].sum(axis=1)) * 0.49)
        # Both sides of the segment keep their own flat colour.
        return delta, width


def _terminal(ink, pixels, glyph, found, r, source):
    """Split an attached terminal lower-case letter at a neighbouring symbol's edge."""
    if not re.fullmatch(r"[A-Z][a-z]{4,}", source) or len(found) != len(source) - 1:
        return
    sizes = [(x, y, w, h) for x, y, w, h in found if h > 0.26 * r.height]
    if len(sizes) != len(found):
        return
    low = np.median([y + h for x, y, w, h in sizes])
    high = np.percentile([y for x, y, w, h in sizes], 75)
    if source[-1] in "bdfhklt":
        high = min(y for x, y, w, h in sizes)
    last = max(x + w for x, y, w, h in sizes)
    step = (last - min(x for x, y, w, h in sizes)) / len(found)
    if not (0.80 * step < r.x1 - last < 1.55 * step and low - high > 0.3 * r.height):
        return
    y, x = np.indices(ink.shape)
    band = (y >= round(high)) & (y < round(low)) & (x >= last + 1) & (x < last + step + 1)
    # Exclude coloured waterways beside ordinary black lettering.
    letter = band & (pixels.max(axis=2) < 138) & ink.astype(bool)
    if not letter.any():
        return
    # A dark stroke entering from above the end of the word stays protected.
    a, b = round(high) - 15, round(high) - 3
    rows = []
    for v in range(max(0, a), b):
        pts = np.where(ink[v, last : last + round(step * 1.6)])[0]
        if len(pts) and pts[0] > 0:
            rows.append((v, pts[0] + last))
    if len(rows) >= 9:
        slope, offset = np.polyfit(*zip(*rows), 1)
        if abs(slope) < 1.1:
            letter &= x < np.floor(offset + y * slope)
    if 0.13 * band.sum() < letter.sum() < 0.65 * band.sum():
        glyph[letter] = 1


def _baseline(glyph, found, r):
    import cv2

    points = [
        (x + w / 2, y + h / 2)
        for x, y, w, h in found
        if 0.075 * r.width < w < 0.3 * r.width and h > 0.09 * r.width
    ]
    if len(points) < 4:
        return 0.0
    ux, uy, x, y = map(float, cv2.fitLine(np.array(points, np.float32), cv2.DIST_L1, 0, 0.01, 0.01).flatten())
    angle = float(np.degrees(np.arctan2(uy, ux)))
    if not 12 < abs(angle) < 69:
        return 0.0
    v, u = np.indices(glyph.shape)
    distance = (v - y) * ux - (u - x) * uy
    if max(abs((cy - y) * ux - (cx - x) * uy) for cx, cy in points) > 0.09 * r.width:
        return 0.0
    # A map can contain distant stippling and borders inside a diagonal name's bbox.
    glyph[np.abs(distance) > r.width * 0.17] = 0
    return angle


def _sloping(glyph, protected, angle, span):
    import cv2

    c, s = np.cos(np.radians(angle)), np.sin(np.radians(angle))
    tang = np.array([c, s])
    perp = np.array([-s, c])
    points = np.argwhere(glyph)[:, ::-1]
    a, b = points @ tang, points @ perp
    cx, cy = (a.max() + a.min()) / 2, (b.max() + b.min()) / 2
    width, height = np.ptp(a), np.ptp(b)
    size = min(10.8, max(6.0, height / _SCALE * 1.22), width / (_SCALE * span))
    while size > 4.58:
        w, h = span * size * _SCALE, size * _SCALE
        for shift in (0, 1, -1, 2, -2, 3, -3, 4, -4):
            center = cx * tang + (cy + shift) * perp
            polygon = np.array(
                [
                    center + dx * w * tang / 2 + dy * h * perp / 2
                    for dx, dy in [(1, 1), (1, -1), (-1, -1), (-1, 1)]
                ]
            )
            mask = np.zeros(glyph.shape, np.uint8)
            cv2.fillConvexPoly(mask, polygon.round().astype(np.int32), 1)
            if not protected[mask != 0].any():
                x, y = center
                return (
                    fitz.Rect(x - w / 2, y - h / 2, x + w / 2, y + h / 2),
                    fitz.Rect(*polygon.min(axis=0), *polygon.max(axis=0)),
                    size,
                )
        size -= 0.2
    return None, None, 0


def _patch(ink, text):
    """Only replace the support of the printed glyphs, including thin antialiasing."""
    import cv2

    shape = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    mask = cv2.dilate(text, shape).astype(bool)
    protect = (ink & (1 - text)).astype(bool)
    mask &= ~protect
    return mask, protect


def _colour_fringe(pixels, painted, mask, line_h):
    """Recognise paired subpixel fringes on black raster text, not plot strokes."""
    import cv2

    # A line, dot, grid or river touching just one glyph must remain protected.
    n = int(painted.sum())
    if n < 12 or (painted & ~mask).any():
        return False
    chroma = pixels[painted].astype(np.int16)
    edges = chroma[:, 0] - chroma[:, 2]
    if (np.ptp(chroma, axis=1) > 144).any():
        return False
    if min((edges > 45).sum(), (edges < -45).sum()) < n * 0.24:
        return False
    _, _, stats, _ = cv2.connectedComponentsWithStats(painted.astype(np.uint8), connectivity=8)
    return all(
        area <= line_h and min(w, h) <= 0.22 * line_h and max(w, h) < line_h
        for _, _, w, h, area in stats[1:].tolist()
    )


def _choice(b, pixels, t, reserved, occupied):
    import cv2

    r = fitz.Rect(b["rect"]) * t
    lines = [fitz.Rect(q) * t for q in b["lines"]]
    line_h = min(r.height, max((q.height for q in lines), default=r.height))
    bg = _background(pixels[_slice(r, pixels)])
    if bg is None or min(bg) < 53 or np.mean(bg) < 135:
        return None, "底色不清"
    # A photographic field has no reliable solid fill for the letter contours.
    away = np.max(np.abs(pixels.astype(np.int16) - bg), axis=2)
    if (away <= 25).mean() < 0.56:
        return None, "底图纹理复杂"
    gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    brightness = float(bg @ np.array([0.299, 0.587, 0.114]))
    ink = (gray < min(128, brightness * 0.70)).astype(np.uint8)
    guard = _markers(ink, r, line_h) if len(lines) == 1 and not b.get("axis_term") else np.zeros_like(ink)
    cut = _crossing(ink, r, line_h)
    if cut is not None:
        delta, thickness = cut
        guard[abs(delta) < thickness + 0.35] = 1
    components = ink & (1 - guard)
    glyph, found = _glyphs(components, r, line_h)
    _terminal(components, pixels, glyph, found, r, b["src"])
    glyph[guard.astype(bool)] = 0
    if not found:
        return None, "缺少可独立擦除的文字"
    angle = 0.0
    if r.height > r.width * 0.49 and len(lines) == 1 and len(b["src"]) > 3 and b["src"].isalpha():
        angle = _baseline(glyph, found, r)
    if not glyph.any():
        return None, "图例方向不明确"
    coords = np.nonzero(glyph)
    left, top, right, bottom = (coords[1].min(), coords[0].min(), coords[1].max() + 1, coords[0].max() + 1)
    letters = re.sub(r"[\s,，.]", "", b["src"])
    if (
        len(found) < max(2, 0.50 * len(letters))
        or len(found) > 2.3 * len(letters) + 2
        or right - left < 0.63 * r.width
        or bottom - top < 0.32 * r.height
    ):
        return None, "字形被图线连接"
    if any(np.any(glyph[_slice((q * t) + (1, 3, -1, -3), glyph)]) for q in reserved):
        return None, "字形与实测标记相交"
    dark = pixels[glyph.astype(bool)]
    color = np.percentile(dark, 10, axis=0)
    rgb = (
        tuple(float(c) / 255 for c in np.round(color / 16) * 16)
        if max(color) - min(color) > (22 if angle else 55)
        else jt.INK
    )
    mask, protected = _patch(ink, glyph)
    protected |= guard.astype(bool)
    if cut is None and min(bg) >= 245:
        # A low-saturation series can be lighter than the ink threshold.
        # A connected colour crossing the entire crop is not a glyph fringe.
        tint = (np.ptp(pixels, axis=2) > 10) & (gray > 128)
        if tint.any():
            _, ids, stats, _ = cv2.connectedComponentsWithStats(tint.astype(np.uint8), connectivity=8)
            across = (stats[:, 2] == tint.shape[1]) | (stats[:, 3] == tint.shape[0])
            across[0] = False
            if across.any():
                line = cv2.dilate(across[ids].astype(np.uint8), np.ones((3, 3), np.uint8))
                protected |= line.astype(bool)
    if min(bg) > 228 and max(color) - min(color) < 32:
        # Blue waterways and saturated plot series can touch a black word.
        painted = (np.ptp(pixels, axis=2) > 52) & (pixels.max(axis=2) > 140)
        if not _colour_fringe(pixels, painted, mask, line_h):
            protected |= painted
    mask &= ~protected
    # Match the original lettering, without occupying a nearby tick, leader or data symbol.
    for q in reserved:
        reg = _slice((q * t) + (0, 3, 0, -3), mask)
        mask[reg] = 0
        protected[reg] = True
    for rect in occupied:
        protected[_slice((fitz.Rect(rect) * t) + (-1, -1, 1, 1), mask)] = True
    if cut is None and min(bg) >= 245:
        # PDF viewers downsample the underlying bitmap before painting the
        # vector cover. A tight outline then leaks a pale copy of the word.
        # Extend only into verified white space, leaving a guard around even
        # faint lines, neighbouring symbols and reserved measurement labels.
        blocked = protected | (~mask & (away > 8))
        guard = cv2.dilate(blocked.astype(np.uint8), np.ones((5, 5), np.uint8))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
        halo = cv2.dilate(mask.astype(np.uint8), kernel)
        mask |= (halo != 0) & (guard == 0)
    fills = [(mask, bg)]
    if cut is not None:
        delta, _ = cut
        fills = []
        for portion in (delta < 0, delta >= 0):
            sample = pixels[portion & ~ink.astype(bool)]
            fill = _background(sample.reshape(-1, 1, 3))
            if fill is None or np.mean(fill) < 130:
                return None, "图形边界底色不清"
            fills.append((mask & portion, fill))
    height = line_h / _SCALE
    text = b["text"].strip()
    bold = True
    span = max(0.01, jt.length(text, bold))
    size = min(12.0, max(6.0, height * 0.88), (r.width / _SCALE + 4.80) / span, r.height / _SCALE + 0.5)
    center_x, center_y = (left + right) / 2, (top + bottom) / 2
    best = None
    frame = None
    if angle:
        frame, best, size = _sloping(glyph, protected, angle, span)
    while not angle and size >= 4.38:
        w, h = span * size * _SCALE, size * _SCALE
        for dy in (0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6, 7, -7, 8, -8, 9, -9, 10, -10):
            for dx in (0, -2, 2, -4, 4, -6, 6, -8, 8):
                x = center_x + dx
                y = center_y + dy
                box = fitz.Rect(x - w / 2, y - h / 2, x + w / 2, y + h / 2)
                if not (r + (-13, -7, 13, 5)).contains(box):
                    continue
                if protected[_slice(box + (-1, -1, 1, 1), protected)].any():
                    continue
                best = box
                break
            if best:
                break
        if best:
            break
        size -= 0.15
    if not best:
        return None, "标签位置邻近曲线或刻度"
    y, x = np.nonzero(mask)
    if not len(x):
        return None, "遮罩为空"
    cover = fitz.Rect(int(x.min()), int(y.min()), int(x.max() + 1), int(y.max() + 1))
    return dict(
        fills=fills, box=best, frame=frame or best, angle=angle, cover=cover, bold=bold, size=size, color=rgb
    ), ""


def raster(page, b, blocks, occupied=()):
    """Return an overlay plan or a review reason. Never clear pixels provisionally."""
    from .figure_ocr import separate_index

    if b.get("label_uncertain") or b.get("source_unverified"):
        return None, "图中文字识别待核"
    separate_index(b, page)
    if re.search(r"[(（][IlVⅠ-Ⅳ]{1,6}[)）]\s*$", b["src"]):
        return None, "图例分组编号未能安全分离"
    if re.search(r"[0-9%]", b["src"]) and not b.get("axis_term"):
        return None, "与测量数值相连"
    r = fitz.Rect(b["rect"])
    if r.is_empty or max(r.width, r.height) > 310 or min(r.width, r.height) > 42 or r.get_area() > 6200:
        return None, "图内文字范围不明确"
    pixels, t = _pixels(page, r)
    if pixels is None:
        return None, "标签超出图版"
    upward = bool(b.get("rotated"))
    turn = fitz.Matrix(0, 1, -1, 0, page.rect.height, 0) if upward else fitz.Identity
    if upward:
        t = t * fitz.Matrix(0, 1, -1, 0, pixels.shape[0], 0)
        pixels = np.ascontiguousarray(np.rot90(pixels, -1))
    reserved = []
    for other in blocks:
        if other is b or other.get("id") == b["id"]:
            continue
        box = fitz.Rect(other["rect"])
        if not (r + (-3, -3, 3, 3)).intersects(box):
            continue
        # OCR bounds include white margins. Keep the inner ink of the neighbour.
        dx, dy = min(0.8, 0.12 * box.width), min(0.8, 0.12 * box.height)
        reserved.append(box + (dx, dy, -dx, -dy))
    if b.get("retained_index"):
        reserved.append(fitz.Rect(b["retained_index"]))
    choice, reason = _choice(b, pixels, t, reserved, occupied)
    if not choice:
        return None, reason
    rect = choice["box"] * ~t
    cover = choice["cover"] * ~t
    spec = jt.plan(
        [b["text"].strip()],
        choice["frame"] * ~t * turn,
        choice["size"],
        choice["size"],
        bold=choice["bold"],
        align="center",
        color=choice["color"],
    )
    shapes = [
        (_contours(band, ~t), tuple(float(c) / 255 for c in bg)) for band, bg in choice["fills"] if band.any()
    ]
    return dict(
        item=spec,
        angle=choice["angle"],
        upward=upward,
        rect=boxlist(rect),
        cover=boxlist(cover),
        shapes=shapes,
    ), ""


def _contours(mask, inverse):
    import cv2

    # Outline the support of the text. Vector fills avoid black fringe pixels
    # caused by interpolating RGB and a separate alpha plane in PDF viewers.
    paths = []
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        if len(contour) < 3:
            continue
        poly = cv2.approxPolyDP(contour, 0.45, True).reshape(-1, 2)
        paths.append([fitz.Point(float(x) + 0.5, float(y) + 0.5) * inverse for x, y in poly])
    return paths


def native(page, b, blocks):
    """Replace a native caption crossing a clipped image bbox. No image redaction."""
    r = fitz.Rect(b["rect"])
    if (
        len(b["lines"]) != 1
        or b.get("rotated")
        or not re.fullmatch(r"(?:Fig(?:ure)?\.?|Table)\s*\d+[.:](?:\s*Cont\.?)?", b["src"], re.I)
    ):
        return
    if page.get_textbox(r + (-0.5, -1, 0.5, 1)).strip() != b["src"]:
        return
    if any(r.intersects(fitz.Rect(other["rect"])) for other in blocks if other is not b):
        return
    return jt.fit(b["text"], r, min(9.4, b["size"]), 6, center=True)


def paint(page, plans):
    for data in plans.values():
        for paths, fill in data["shapes"]:
            shape = page.new_shape()
            for path in paths:
                shape.draw_polyline([*path, path[0]])
            shape.finish(color=None, fill=fill, even_odd=True)
            shape.commit()
    for data in plans.values():
        if data["angle"]:
            jt.draw(page, [data["item"]], angle=data["angle"])
    for direction in (False, True):
        group = [d["item"] for d in plans.values() if d["upward"] == direction and not d["angle"]]
        if group:
            jt.draw(page, group, upward=direction)


def _cut(rect):
    margin = min(0.38, rect.width * 0.18)
    return rect + (margin, rect.height * 0.32, -margin, -rect.height * 0.32)


def _redact(page, plans):
    links = page.get_links()
    for _, cuts in plans.values():
        for cut in cuts:
            page.add_redact_annot(cut, fill=False, cross_out=False)
    page.apply_redactions(images=0, graphics=0, text=0)
    remaining = page.get_links()
    for link in links:
        if not any(x["from"] == link["from"] for x in remaining):
            page.insert_link(link)


def _native_plans(page, blocks, candidates, occupied):
    """Prove a flat background below native text on a disposable copy of the page.

    A path's bounding box often encloses an entire plot. Inspecting the picture
    without its own lettering allows safe replacements between actual strokes.
    """
    import unicodedata

    from .layout import _normal

    def key(s):
        return _normal(unicodedata.normalize("NFKC", s))

    possible = {}
    tp = page.get_textpage()
    for b in candidates:
        if b.get("rotated") or not b["lines"]:
            continue
        r = fitz.Rect(b["rect"])
        cuts = [_cut(fitz.Rect(q)) for q in b["lines"]]
        if any(q.is_empty for q in cuts):
            continue
        if key(tp.extractTextbox(r + (-0.4, -0.5, 0.4, 0.5))) != key(b["src"]):
            continue
        bounds = r
        if b.get("bound"):
            bounds = fitz.Rect(b["bound"]) + (1.2, 1.2, -1.2, -1.2)
            if not r.intersects(bounds):
                continue
        spec = jt.fit(b["text"], bounds, min(b["size"], 15), 6, align="center", center=True)
        if not spec:
            continue
        dest = fitz.Rect(spec["rect"])
        window = dest + (-0.22, -0.22, 0.22, 0.22)
        if not page.rect.contains(window) or any(window.intersects(q) for q in occupied):
            continue
        if any(
            window.intersects(fitz.Rect(other["rect"]))
            or any(cut.intersects(fitz.Rect(line)) for cut in cuts for line in other["lines"])
            for other in blocks
            if other is not b
        ):
            continue
        possible[b["id"]] = spec, cuts
        occupied.append(dest)
    if not possible:
        return {}
    allowed = {}
    with fitz.open() as scratch:
        scratch.insert_pdf(page.parent, from_page=page.number, to_page=page.number, links=False, annots=False)
        proof = scratch[0]
        _redact(proof, possible)
        for code, (spec, cuts) in possible.items():
            rect = fitz.Rect(spec["rect"]) + (-0.3, -0.25, 0.3, 0.25)
            if rect.get_area() > 16000:
                continue
            pix = proof.get_pixmap(matrix=fitz.Matrix(4, 4), clip=rect, colorspace=fitz.csRGB, annots=False)
            pixels = np.frombuffer(pix.samples_mv, np.uint8).reshape(-1, 3)
            if not len(pixels) or np.ptp(pixels, axis=0).max() > 18:
                continue
            if pixels.mean(axis=0) @ np.array([0.299, 0.587, 0.114]) < 120:
                spec["color"] = (1.0, 1.0, 1.0)
            allowed[code] = (spec, cuts)
    return allowed


def placement(page, b, data):
    return dict(
        page=page.number,
        rect=data["rect"],
        method="replace",
        source_rect=b["rect"],
        size=data["item"]["size"],
        cover_rects=[data["cover"]],
        journal_role="chart_label",
        retained_index=b.get("retained_index"),
        upward=data["upward"],
        angle=round(data["angle"], 2),
    )


def fit_remaining(page, blocks, results):
    """Old tasks and strict layout also use in-place labels. No loose keys or extra pages."""
    candidates = [
        b
        for b in blocks
        if b.get("art_label")
        and results[b["id"]][0]["method"] == "overflow"
        and not any(
            b.get(k) for k in ("source_unverified", "force_flow", "unrenderable", "skip", "unresolved_word")
        )
    ]
    if not candidates or page.rotation or any(page.annots(types=[fitz.PDF_ANNOT_REDACT])):
        return
    occupied = [fitz.Rect(s["rect"]) for spans in results.values() for s in spans if s["method"] == "replace"]
    drawings = {}
    for b in candidates:
        if not b.get("ocr") or not b.get("legend_only"):
            continue
        data, reason = raster(page, b, blocks, occupied)
        if data:
            drawings[b["id"]] = data
            occupied.append(fitz.Rect(data["rect"]))
            results[b["id"]] = [placement(page, b, data)]
        else:
            results[b["id"]][0]["reason"] = reason + "，原图保留"
    plans = _native_plans(page, blocks, [b for b in candidates if not b.get("ocr")], occupied)
    if plans:
        _redact(page, plans)
        jt.draw(page, [spec for spec, cuts in plans.values()])
        for code, (spec, cuts) in plans.items():
            slot = results[code][0]
            slot.pop("reason", None)
            slot.update(
                method="replace",
                journal_role="native_label",
                size=spec["size"],
                source_rect=slot["rect"],
                rect=spec["rect"],
            )
    paint(page, drawings)
