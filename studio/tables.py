"""Conservative grid detection for scans and whitespace-delimited numeric tables."""

from __future__ import annotations

import re
from collections import defaultdict

import pymupdf as fitz


def _clusters(values, tol=3.0):
    out = []
    for n in sorted(values):
        if not out or n - out[-1] > tol:
            out.append(n)
        else:
            out[-1] = (out[-1] + n) / 2
    return out


def _nearest(seq, x):
    return min(range(len(seq)), key=lambda n: abs(seq[n] - x))


def scanned(page, lines):
    """Match rectangular holes between strokes to OCR lines. Reject graphs and empty grids."""
    import cv2 as cv
    import numpy as np

    scale = min(2.5, 2600 / max(page.rect.width, page.rect.height))
    px = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY, alpha=False, annots=False)
    img = np.frombuffer(px.samples, dtype=np.uint8).reshape(px.height, px.width)
    binary = cv.adaptiveThreshold(img, 255, cv.ADAPTIVE_THRESH_MEAN_C, cv.THRESH_BINARY_INV, 21, 8)
    hor = cv.morphologyEx(binary, cv.MORPH_OPEN, np.ones((1, max(18, int(scale * 18))), np.uint8))
    ver = cv.morphologyEx(binary, cv.MORPH_OPEN, np.ones((max(15, int(scale * 11)), 1), np.uint8))
    mask = cv.dilate(cv.bitwise_or(hor, ver), np.ones((3, 3), np.uint8))
    contours, tree = cv.findContours(mask, cv.RETR_TREE, cv.CHAIN_APPROX_SIMPLE)
    if tree is None:
        return [], []
    regions = defaultdict(list)
    outer = {}
    for i, (c, link) in enumerate(zip(contours, tree[0])):
        parent = int(link[3])
        x, y, w, h = cv.boundingRect(c)
        box = fitz.Rect(x / scale, y / scale, (x + w) / scale, (y + h) / scale) * page.derotation_matrix
        if parent < 0:
            if box.width >= 60 and box.height >= 40:
                outer[i] = box
        elif w > scale * 13 and h > scale * 6 and cv.contourArea(c) > 0.79 * w * h:
            regions[parent].append(box)
    cells = []
    figures = []
    tid = 0
    points = [(fitz.Point(v["rect"][:2]) + fitz.Point(v["rect"][2:])) * 0.5 for v in lines]
    for candidate, border in sorted(outer.items(), key=lambda pair: pair[1].y0):
        rects = regions[candidate]
        if len(rects) < 3 or len(rects) > 8000:
            continue
        xs = _clusters(r.x0 for r in rects)
        ys = _clusters(r.y0 for r in rects)
        occupied = sum(any(p in rect for p in points) for rect in rects)
        if (
            len(xs) < 2
            or len(ys) < 2
            or occupied < max(3, 0.18 * len(rects))
            or sum(r.get_area() for r in rects) < border.get_area() * 0.52
        ):
            if len(rects) >= 4 and occupied < 2 and border.get_area() < page.rect.get_area() * 0.5:
                figures.append(list(border + (-7, -11, 7, 18)))
            continue
        tid += 1
        for rect in rects:
            cells.append((list(rect), [tid, 1 + _nearest(ys, rect.y0), 1 + _nearest(xs, rect.x0)]))
    return cells, figures


def unruled(page, lines, existing):
    """Require three aligned columns and at least three rows with numeric evidence."""
    if len(lines) < 9:
        return []
    entries = []
    for line in lines:
        r = fitz.Rect(line["rect"])
        pt = fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
        if any(pt in fitz.Rect(box) for box, c in existing):
            continue
        entries.append((pt.y, r, line["src"]))
    rows = []
    for v in sorted(entries, key=lambda e: (e[0], e[1].x0)):
        if not rows or abs(v[0] - rows[-1][0][0]) > 3:
            rows.append([])
        rows[-1].append(v)
    regions = []
    current = []
    for row in rows:
        row.sort(key=lambda e: e[1].x0)
        if not (3 <= len(row) <= 18) or any(len(t) > 70 for y, r, t in row):
            if current:
                regions.append(current)
                current = []
            continue
        if current and (
            len(row) != len(current[-1])
            or row[0][0] - current[-1][0][0] > 50
            or any(abs(a[1].x0 - b[1].x0) > 10 for a, b in zip(row, current[-1]))
        ):
            regions.append(current)
            current = []
        current.append(row)
    if current:
        regions.append(current)
    tid = max([c[0] for _, c in existing], default=0)
    cells = []
    for group in regions:
        if len(group) < 3:
            continue
        # Keep aligned prose (e.g. numbered sections in a three-column paper)
        # independent. A data column needs at least two quantitative entries.
        if not any(
            sum(bool(re.match(r"^\s*[\[(<>≤≥±+−~-]*\s*(?:\d|\.\d)", t)) for _, _, t in column) >= 2
            for column in zip(*group)
        ):
            continue
        left = [min(v[1].x0 for v in col) for col in zip(*group)]
        right = [max(v[1].x1 for v in col) for col in zip(*group)]
        if any(a + 5 > b for a, b in zip(right[:-1], left[1:])):
            continue
        tid += 1
        for i, row in enumerate(group):
            for j, (_, r, text) in enumerate(row):
                stop = left[j + 1] - 3 if j + 1 < len(left) else min(right[j] + 6, page.cropbox.width)
                bounds = fitz.Rect(max(0, left[j] - 3), r.y0 - 1, stop, r.y1 + 1)
                cells.append((list(bounds), [tid, i + 1, j + 1]))
    return cells
