"""Keep links and bookmarks on the same logical page after composition.

MuPDF exposes link coordinates in display space and annotation geometry in
unrotated page space. Our locations and text blocks use the latter convention.
"""

from __future__ import annotations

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


def add_destinations(out, mapping, blocks):
    """Link preserved source locations to translated overflow without covering URI links."""
    occupied = {}
    for key, spans in mapping.items():
        owner = blocks[key].get("joined_to")
        anchors = spans if owner else [s for s in spans if s["method"] == "anchor"]
        if not anchors:
            continue
        target = next(
            (
                s
                for s in mapping.get(owner or key, ())
                if s["method"] not in ("anchor", "source", "source_continuation", "graphic")
            ),
            None,
        )
        if not target:
            continue
        destination = fitz.Point(*target["rect"][:2]) * out[target["page"]].rotation_matrix
        for span in anchors:
            i = span["page"]
            page = out[i]
            if i not in occupied:
                occupied[i] = [fitz.Rect(link["from"]) for link in page.get_links()]
            rect = fitz.Rect(span["rect"]) * page.rotation_matrix
            if rect.is_empty or any(rect.intersects(r) for r in occupied[i]):
                continue
            page.insert_link(
                {"kind": fitz.LINK_GOTO, "from": rect, "page": target["page"], "to": destination}
            )
            occupied[i].append(rect)


def link_printed_dois(doc, locations, blocks):
    """Add only explicitly printed DOI destinations to the translated citation."""
    from .references import printed_doi

    expected = set()
    occupied = {}
    for key, b in blocks.items():
        ref = b.get("reference")
        if not ref or b.get("skip"):
            continue
        url = printed_doi(ref["suffix"])
        if not url:
            continue
        expected.add(url)
        for span in locations.get(key, ()):
            if span["method"] in ("anchor", "source_continuation", "graphic"):
                continue
            page = doc[span["page"]]
            if page.number not in occupied:
                occupied[page.number] = [link["from"] for link in page.get_links()]
            rect = fitz.Rect(span["rect"]) * page.rotation_matrix
            if rect.is_empty or any(rect.intersects(r) for r in occupied[page.number]):
                continue
            page.insert_link({"kind": fitz.LINK_URI, "uri": url, "from": rect})
            occupied[page.number].append(rect)
            break
    return expected


def verify_navigation(source, output, stop, printed=()):
    """Compare URI destinations, never open them. A repeated spread may duplicate a link."""
    from collections import Counter

    def scan(pdf):
        links = Counter()
        broken = []
        for i, page in enumerate(pdf):
            if stop():
                raise InterruptedError()
            for item in page.get_links():
                if item["kind"] == fitz.LINK_URI:
                    url = item.get("uri", "")
                    if url.lower().startswith(("http://", "https://", "mailto:")):
                        links[url] += 1
                elif item["kind"] == fitz.LINK_GOTO and not 0 <= item.get("page", -1) < len(pdf):
                    broken.append(i + 1)
        return links, sorted(set(broken))

    urls, _ = scan(source)
    expected = source.get_toc()
    with fitz.open(output) as pdf:
        actual, broken = scan(pdf)
        toc = pdf.get_toc()
        valid = all(0 < p <= len(pdf) for _, _, p in toc)
        titles = [r[1] for r in expected if r[2] > 0]
    printed_only = set(printed) - set(urls)
    urls.update(printed_only)
    return dict(
        expected=sum(urls.values()),
        matched=sum((urls & actual).values()),
        printed_dois=len(printed_only),
        missing_uris=list((urls - actual).elements()),
        unexpected_uris=sorted(set(actual) - set(urls)),
        broken_destinations=broken,
        bookmarks=len(toc),
        toc_ok=valid and [r[1] for r in toc if r[2] > 0] == titles,
    )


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
