"""Bounded second look at small repeated labels. The bitmap remains untouched."""

import re
from collections import Counter
from math import ceil

import pymupdf as fitz

from .documents import boxlist, combine, coverage

WORD = re.compile(r"[A-Za-z][a-z]{4,}")


def _tiles(region, words):
    # Only visit occupied strips. A little overlap keeps the last line of a label intact.
    nx, ny = ceil(region.width / 260), ceil(region.height / 170)
    dx, dy = region.width / nx, region.height / ny
    cells = set()
    for row in words:
        x, y = row["rect"][:2]
        cells.add((max(0, int((x - region.x0) / dx)), max(0, int((y - region.y0) / dy))))
    for i, j in sorted(cells):
        x, y = region.x0 + i * dx, region.y0 + j * dy
        yield boxlist(region & fitz.Rect(x - 12, y - 12, x + dx + 12, y + dy + 12))


def refine(region, hits, read, stop):
    """Require a fresh matching location and an independent spelling on this chart."""
    tiny = [r for r in hits if WORD.fullmatch(r["src"]) and 2 < fitz.Rect(r["rect"]).height < 10]
    vocabulary = Counter(r["src"] for r in tiny if r.get("confidence", 0) >= 0.94)
    if len(tiny) < 4 or max(vocabulary.values(), default=0) < 2:
        return hits
    if len(tiny) < 8 and all(r.get("confidence", 0) >= 0.82 for r in tiny):
        return hits
    rows = list(hits)
    for clip in _tiles(region, tiny):
        if stop():
            raise InterruptedError()
        try:
            extra = read(clip)
        except InterruptedError:
            raise
        except (RuntimeError, ValueError, OSError, ImportError, MemoryError):
            break
        if extra is None:
            break
        for r in extra:
            if r["src"] not in vocabulary or r.get("confidence", 0) < 0.94:
                continue
            box = r["rect"]
            matches = [
                i
                for i, row in enumerate(rows)
                if max(coverage(box, row["rect"]), coverage(row["rect"], box)) > 0.46
            ]
            if not matches:
                rows.append(dict(r, detail="补检"))
            elif len(matches) == 1:
                old = rows[matches[0]]
                if (
                    old.get("confidence", 0) < 0.82
                    and WORD.fullmatch(old["src"])
                    and min(coverage(box, old["rect"]), coverage(old["rect"], box)) > 0.60
                ):
                    rows[matches[0]] = dict(
                        r, detail="复识", first=old["src"], first_confidence=old.get("confidence", 0)
                    )
    return rows


def _combine(head, tail, text):
    head["source_rows"].extend(tail["source_rows"])
    head["lines"].extend(tail["lines"])
    head.update(src=text, text=text, rect=combine(head["lines"]))


def _exponent(page, rect):
    """Require the printed c, m and a raised dash and narrow 1. No inference from units alone."""
    if page is None or page.rotation or not (20 < rect.width < 180 and 4 < rect.height < 26):
        return
    import cv2
    import numpy as np

    h = rect.height
    clip = fitz.Rect(rect.x0 + rect.width * 0.52, rect.y0 - 0.55 * h, rect.x1 + 1.5 * h, rect.y1 + 0.12 * h)
    pix = page.get_pixmap(
        matrix=fitz.Matrix(6, 6), clip=clip, colorspace=fitz.csGRAY, alpha=False, annots=False
    )
    if not pix.width or not pix.height:
        return
    pixels = np.frombuffer(pix.samples_mv, dtype=np.uint8).reshape(pix.height, pix.width)
    _, _, stats, _ = cv2.connectedComponentsWithStats((pixels < 160).astype(np.uint8), connectivity=8)
    shapes = sorted(tuple(map(int, s)) for s in stats[1:] if s[4] > 5)
    for i in range(len(shapes) - 3):
        (cx, cy, cw, ch, _), (x, y, w, height, _), (dx, dy, dw, dh, ink), (u, v, a, b, _) = shapes[i : i + 4]
        if not (
            0.60 < cw / height < 1.1
            and 1.02 < w / height < 1.6
            and max(abs(cy - y), abs(ch - height)) < height * 0.17
            and 0 <= x - cx - cw < 0.35 * height
            and 0 < dx - x - w < 0.35 * height
            and 0.28 < dw / height < 0.59
            and dw >= 2.65 * dh
            and ink > 0.52 * dw * dh
            and 0.06 < (u - dx - dw) / height < 0.31
            and 0.44 < b / height < 0.78
            and 0.26 < a / b < 0.54
            and 0.27 < (dy - v) / b < 0.66
            and y - height < v < y - height * 0.30
            and v + b < y + height * 0.28
            and abs(pix.x + x + w - rect.x1 * 6) < 1.5 * height
        ):
            continue
        # Reject broad superscripts such as a 2 and isolated chart strokes.
        one = pixels[v : v + b, u : u + a] < 160
        if np.max(one.sum(axis=0)) >= b * 0.78 and one[: b // 2, : a // 3].any():
            return boxlist(fitz.Rect(pix.x + dx, pix.y + v, pix.x + u + a, pix.y + v + b) / 6)


def _axis(head, rows, removed, page):
    raw = head["src"]
    if re.fullmatch(r"Raman\s*intensity", raw, re.I):
        head.update(src="Raman intensity", text="Raman intensity", axis_term="拉曼强度")
        return
    m = re.fullmatch(r"(Raman\s*shift|Wavenumber),\s*(cm(?:-1?)?)?", raw, re.I)
    if not m or head.get("rotated"):
        return
    unit = m[2]
    if not unit:
        r = fitz.Rect(head["rect"])
        for tail in rows:
            t = fitz.Rect(tail["rect"])
            suffix = re.fullmatch(r"(?:t,)?(cm(?:-1?)?)", tail["src"])
            if (
                suffix
                and id(tail) not in removed
                and r.x1 - 0.3 * r.width < t.x0 < r.x1 + r.height * 0.4
                and t.x1 > r.x1
                and abs(r.y1 - t.y1) < r.height * 0.25
            ):
                unit = suffix[1]
                _combine(head, tail, raw + " " + unit)
                removed.add(id(tail))
                break
    if not unit:
        head["label_uncertain"] = True
        return
    try:
        evidence = _exponent(page, fitz.Rect(head["rect"]))
    except (ImportError, RuntimeError, ValueError, MemoryError):
        evidence = None
    eng, zh = ("Wavenumber", "波数") if m[1].lower() == "wavenumber" else ("Raman shift", "拉曼位移")
    if evidence:
        head["source_rows"][-1]["exponent_rect"] = evidence
        head["rect"] = combine([head["rect"], evidence])
        unit = "cm⁻¹"
    if unit in ("cm", "cm-"):
        head.update(axis_term=f"{zh}（识别为 {unit}，指数待核）", label_uncertain=True)
    else:
        head["axis_term"] = f"{zh}，{unit}"
    value = f"{eng}, {unit}"
    head.update(src=value, text=value)


def leading_stem(b, page):
    """Distinguish a printed capital T from OCR l or I by its wide top bar."""
    if (
        page is None
        or page.rotation
        or b.get("rotated")
        or b.get("locked")
        or b.get("confirmed")
        or not re.fullmatch(r"[lI][a-z]{3,18}", b["src"])
    ):
        return
    import cv2
    import numpy as np

    r = fitz.Rect(b["rect"])
    if not (4 < r.height < 17 and 2 * r.height < r.width < 210):
        return
    clip = fitz.Rect(
        r.x0 - r.height * 0.55, r.y0 - r.height * 0.45, r.x0 + 1.3 * r.height, r.y1 + r.height * 0.3
    )
    pix = page.get_pixmap(matrix=fitz.Matrix(5, 5), clip=clip, colorspace=fitz.csGRAY, annots=False)
    if not pix.width or not pix.height:
        return
    im = np.frombuffer(pix.samples_mv, np.uint8).reshape(pix.height, pix.width)
    ink = (im < 124).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    for j, (x, y, w, h, _) in enumerate(stats[1:].tolist(), 1):
        if not (
            0.48 * r.height * 5 < h < 1.12 * r.height * 5
            and 0.47 * h < w < 0.94 * h
            and abs((pix.x + x + 0.5 * w) / 5 - r.x0) < 0.25 * r.height
            and x > 0
            and y > 0
        ):
            continue
        region = labels[y : y + h, x : x + w] == j
        if (
            region[: max(1, round(h * 0.08))].mean() > 0.91
            and region[h // 4 :, : w // 4].mean() < 0.04
            and region[h // 4 :, 3 * w // 4 :].mean() < 0.04
            and region[:, w // 3 : 2 * w // 3].sum(axis=0).max() >= h * 0.92
        ):
            return "T" + b["src"][1:]


_INDEX = re.compile(r"\s*[(（][IlVⅢⅡⅠⅣ]{1,5}[）)]\s*$")


def separate_index(b, page):
    """Leave the original index and legend marker as printed, even if OCR misread I as l."""
    if page is None or page.rotation or b.get("rotated") or len(b.get("lines", [])) != 1:
        return
    m = _INDEX.search(b["src"])
    if not m or m.start() < 10 or b.get("locked") or b.get("confirmed"):
        return
    old = b.get("text", "")
    match = _INDEX.search(old)
    if old and not match:
        return
    import cv2
    import numpy as np

    r = fitz.Rect(b["rect"])
    if not (4 < r.height < 22 and 26 < r.width < 300):
        return
    pix = page.get_pixmap(
        matrix=fitz.Matrix(5, 5), clip=r + (-6, -2, 4, 2), colorspace=fitz.csGRAY, annots=False
    )
    if not pix.width or not pix.height:
        return
    gray = np.frombuffer(pix.samples_mv, dtype=np.uint8).reshape(pix.height, pix.width)
    components = cv2.connectedComponentsWithStats((gray < 154).astype(np.uint8), connectivity=8)[2]
    glyphs = sorted(
        (x + pix.x, y + pix.y, w, h)
        for x, y, w, h, ink in components[1:].tolist()
        if ink > 7 and r.y0 * 5 < pix.y + y + h / 2 < r.y1 * 5
    )
    if len(glyphs) < 10:
        return
    end, top, width, height = glyphs[-1]
    if not (0.14 * height < width < 0.44 * height and abs((end + width) / 5 - r.x1) < 0.45 * r.height):
        return
    # Look for two taller parentheses bracketing one or more shorter stems.
    for j in range(3, 8):
        x, y, w, h = glyphs[-j]
        if not (
            abs(h - height) < 0.13 * height
            and abs(y - top) < 0.12 * height
            and abs(w - width) < 0.12 * height
        ):
            continue
        if any(
            not (0.6 * h < ch < 0.92 * h and 0.06 * h < cw < 0.90 * h and abs(v - y) < 0.20 * h)
            for u, v, cw, ch in glyphs[1 - j : -1]
        ):
            continue
        last = glyphs[-j - 1]
        if x - last[0] - last[2] < 0.16 * h or x / 5 < r.x0 + 0.62 * r.width:
            return
        region = fitz.Rect(x, min(y, top), end + width, max(y + h, top + height)) / 5
        letters = [g for g in glyphs[:-j] if g[3] > height * 0.41 and g[0] / 5 > r.x0 - r.height * 0.10]
        if not letters:
            return
        area = fitz.Rect(min(g[0] for g in letters) / 5 - 0.5, r.y0, (last[0] + last[2]) / 5 + 0.45, r.y1)
        source = b["src"][: m.start()].lstrip("-– ")
        b.update(
            src=source,
            text=old[: match.start()].lstrip("-– ") if match else "",
            rect=boxlist(area),
            lines=[boxlist(area)],
            retained_index=boxlist(region),
            index_ocr=m.group().strip(),
        )
        return


def group(rows, page=None):
    """Keep two printed anchors when a chart wraps a single legend over two lines."""
    removed = set()
    compounds = [b for b in rows if b["src"].casefold() == "compounds" and not b["label_uncertain"]]
    for head in rows:
        if head["label_uncertain"]:
            continue
        text = head["src"]
        r = fitz.Rect(head["rect"])
        if re.fullmatch(r"[A-Za-z]+(?:ated|ic|ous|ing)", text) and compounds:
            targets = []
            for tail in compounds:
                t = fitz.Rect(tail["rect"])
                if (
                    id(tail) not in removed
                    and abs(r.x0 + r.x1 - t.x0 - t.x1) < 0.35 * min(t.width, r.width)
                    and 0.5 * r.height < t.y0 - r.y0 < 1.4 * r.height
                    and 0.55 < t.height / r.height < 1.7
                ):
                    targets.append(tail)
            if len(targets) == 1:
                _combine(head, targets[0], text + " " + targets[0]["src"])
                removed.add(id(targets[0]))
        if corrected := leading_stem(head, page):
            head.update(src=corrected, text=corrected)
            head["source_rows"][0]["detail"] = "首字母字形核实"
        _axis(head, rows, removed, page)
        separate_index(head, page)
    return [r for r in rows if id(r) not in removed]
