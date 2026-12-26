"""Rebuild PDF navigation after page composition, including links to continuation pages.

MuPDF exposes link coordinates in display space and annotation geometry in
unrotated page space. Our locations and text blocks use the latter convention.
"""

from __future__ import annotations

from collections import defaultdict
from urllib.parse import urlsplit

import pymupdf as fitz

MARKS = {
    fitz.PDF_ANNOT_HIGHLIGHT: "add_highlight_annot",
    fitz.PDF_ANNOT_UNDERLINE: "add_underline_annot",
    fitz.PDF_ANNOT_SQUIGGLY: "add_squiggly_annot",
    fitz.PDF_ANNOT_STRIKE_OUT: "add_strikeout_annot",
}


def _copy_link(page, link, rect, target):
    if rect.is_empty or rect.is_infinite:
        return
    data = {"kind": link["kind"], "from": rect}
    if link["kind"] == fitz.LINK_GOTO:
        ix = link.get("page", -1)
        point = link.get("to")
        if ix < 0 or not isinstance(point, fitz.Point):
            return
        dest = target(ix, point)
        if dest is None:
            return
        data.update(page=dest[0], to=dest[1], zoom=0.0)
    elif link["kind"] == fitz.LINK_URI:
        uri = link.get("uri", "")
        if urlsplit(uri).scheme.lower() not in {"http", "https", "mailto"}:
            return
        data["uri"] = uri
    else:
        # Do not generate launch actions, filesystem links or executable annotations.
        return
    page.insert_link(data)


def _copy_annotation(page, annot, rect, matrix=None):
    info = annot.info
    kind = annot.type[0]
    if rect.is_empty:
        return
    if kind in MARKS:
        geometry = rect
        if matrix is not None and annot.vertices:
            points = [fitz.Point(p) * matrix for p in annot.vertices]
            geometry = [fitz.Quad(points[i : i + 4]) for i in range(0, len(points), 4)]
        a = getattr(page, MARKS[kind])(geometry)
        if annot.colors.get("stroke"):
            a.set_colors(stroke=annot.colors["stroke"])
        if annot.opacity >= 0:
            a.set_opacity(annot.opacity)
    elif kind == fitz.PDF_ANNOT_TEXT or kind == fitz.PDF_ANNOT_FREE_TEXT and info.get("content"):
        a = page.add_text_annot(rect.tl, info.get("content", ""), icon="Comment")
        if annot.opacity >= 0:
            a.set_opacity(annot.opacity)
        if annot.flags & fitz.PDF_ANNOT_IS_NO_VIEW:
            a.set_flags((a.flags | fitz.PDF_ANNOT_IS_NO_VIEW) & ~fitz.PDF_ANNOT_IS_PRINT)
    else:
        return
    a.set_info(title=info.get("title", ""), subject=info.get("subject", ""), content=info.get("content", ""))
    a.update()


def spread_navigation(source, dest, origins, translations, stop):
    """Place links on both sides. Repeated original pages link to the first occurrence."""
    first = {}
    for i, p in enumerate(origins):
        first.setdefault(p, i)

    def destination(p, point):
        if p in first:
            index = first[p]
            return index, point * translations[index]

    for i, p in enumerate(origins):
        if stop():
            raise InterruptedError()
        src = source[p]
        dst = dest[i]
        matrix = translations[i]
        for link in src.get_links():
            try:
                _copy_link(dst, link, link["from"] * matrix, destination)
            except (ValueError, RuntimeError, KeyError):
                continue
        for a in src.annots():
            try:
                transform = src.rotation_matrix * matrix
                _copy_annotation(dst, a, a.rect * transform, transform)
            except (ValueError, RuntimeError):
                continue


def reading_navigation(source, dest, origins, groups, locations, column_width, stop, intact=None):
    """Attach references to corresponding blocks and resolve destinations after pagination."""
    first = {}
    for i, p in enumerate(origins):
        first.setdefault(p, i)
    intact = intact or {}
    regions = defaultdict(list)
    for p, blocks in groups.items():
        for b in blocks:
            for span in locations.get(b["id"], [])[:1]:
                regions[p].append((fitz.Rect(b["rect"]), span["page"], fitz.Rect(span["rect"])))

    def locate(p, box):
        # Link rectangles can extend into the margins or across more than one line.
        best, match = 0, None
        for source_box, n, area in regions.get(p, ()):
            overlap = (source_box & box).get_area()
            if overlap > best:
                best, match = overlap, (n, area)
        if match:
            return match
        if not regions.get(p):
            return None
        point = box.tl
        _, n, area = min(regions[p], key=lambda v: point.distance_to(v[0]))
        return n, area

    def destination(p, point):
        if p not in first:
            return None
        if p in intact:
            return first[p], point + fitz.Point(0 if offset else intact[p], 0)
        point = point * source[p].derotation_matrix
        if point.y > 20:
            match = locate(p, fitz.Rect(point, point + fitz.Point(2, 2)))
            if match:
                return match[0], match[1].tl - fitz.Point(column_width if offset else 0, 0)
        return first[p], fitz.Point(0 if offset else column_width, 0)

    for p, src in enumerate(source):
        if stop():
            raise InterruptedError()
        if p in intact:
            page = dest[first[p]]
            for offset in [0, intact[p]] if intact[p] else [0]:
                move = fitz.Matrix(1, 0, 0, 1, intact[p] - offset, 0)
                for link in src.get_links():
                    try:
                        _copy_link(page, link, link["from"] * move, destination)
                    except (ValueError, RuntimeError, KeyError):
                        continue
                for a in src.annots():
                    try:
                        mat = src.rotation_matrix * move
                        _copy_annotation(page, a, a.rect * mat, mat)
                    except (ValueError, RuntimeError):
                        continue
            continue
        for offset in [0, column_width] if column_width else [0]:
            shift = (-offset, 0, -offset, 0)
            for link in src.get_links():
                try:
                    match = locate(p, link["from"] * src.derotation_matrix)
                    if match:
                        _copy_link(dest[match[0]], link, match[1] + shift, destination)
                except (ValueError, RuntimeError, KeyError):
                    continue
            for a in src.annots():
                try:
                    match = locate(p, a.rect)
                    if match:
                        area = match[1] + shift
                        if a.type[0] in (fitz.PDF_ANNOT_TEXT, fitz.PDF_ANNOT_FREE_TEXT):
                            area += (-22, 0, -22, 0)
                        _copy_annotation(dest[match[0]], a, area)
                except (ValueError, RuntimeError):
                    continue
