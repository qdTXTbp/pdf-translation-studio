"""Reconstruct justified PDF lines without crossing columns, cells or art."""

import re

import pymupdf as fitz


def _plain(row):
    return "group" in row and not any(
        row.get(field) for field in ("cell", "hidden", "mixed_hidden", "ocr", "unsafe", "inset", "rot", "art")
    )


def _adjacent(a, b, reference):
    if a.get("group") != b.get("group") or not _plain(b):
        return False
    x, y, u, v = a["rect"]
    x2, y2, u2, v2 = b["rect"]
    size = max(a["size"], b["size"])
    if (
        size <= 0
        or not -0.15 * size <= x2 - u <= (min(18, 2.0 * size) if reference else min(12, 1.18 * size))
        or u2 <= u
    ):
        return False
    delta = abs((y + v) - (y2 + v2)) / 2
    # Glyph runs can change size within a word, e.g. H₂O or Fe³⁺.
    if min(a["size"], b["size"]) < size * 0.83:
        return delta < 0.56 * size and x2 - u < 0.32 * size and min(len(a["src"]), len(b["src"])) <= 4
    return delta < 0.23 * size


def _assemble(rows):
    first = rows[0]
    main = max(rows, key=lambda r: (r["size"], len(r["src"])))
    size = main["size"]
    box = fitz.Rect(first["rect"])
    text = ""
    evidence = []
    scripts = []
    pieces = []
    for row in rows:
        old_end = box.x1
        box.include_rect(row["rect"])
        gap = row["rect"][0] - old_end
        if text and gap > size * 0.14:
            text += " "
        for glyph in row.get("scripts", []):
            scripts.append(dict(glyph, offset=glyph["offset"] + len(text)))
        for glyph in row.get("font_evidence", []):
            evidence.append(dict(glyph, offset=glyph["offset"] + len(text)))
        pieces.append(dict(offset=len(text), text=row["src"], rect=row["rect"]))
        text += row["src"]
    return dict(
        main,
        src=text,
        rect=[round(float(x), 3) for x in box],
        font_evidence=evidence,
        scripts=scripts,
        fragments=pieces,
        risk=next((r["risk"] for r in rows if r.get("risk")), ""),
        rich=any(r.get("rich") or r["size"] < size * 0.83 for r in rows),
    )


def stitch(lines, artwork):
    """Keep the original word rectangles. Only join within an existing text object."""
    zones = [fitz.Rect(r) for r in artwork]
    result = []
    i = 0
    in_refs = sum(bool(_AUTHOR.match(r["src"])) for r in lines) >= 4 and not any(
        _REFERENCE.fullmatch(r["src"]) for r in lines
    )
    while i < len(lines):
        first = lines[i]
        i += 1
        if _REFERENCE.fullmatch(first["src"]):
            in_refs = True
        if not _plain(first):
            result.append(first)
            continue
        j = i
        while j < len(lines) and _adjacent(lines[j - 1], lines[j], in_refs):
            if abs(lines[j]["rect"][1] - first["rect"][1]) > max(first["size"], lines[j]["size"]) * 0.84:
                break
            j += 1
        if j > i:
            batch = lines[i - 1 : j]
            merged = _assemble(batch)
            box = fitz.Rect(merged["rect"])
            size = merged["size"]
            # Select justified phrases, or a closely attached raised/lowered fragment.
            words = re.findall(r"[^\W\d_]{3,}", merged["src"])
            tight = all(b["rect"][0] - a["rect"][2] <= size * 0.32 for a, b in zip(batch, batch[1:]))
            justified = (
                len(batch) >= 3
                and (len(words) >= 2 or in_refs and len(words) >= 1 and len(batch) >= 4)
                and box.width >= 8 * size
            )
            if (justified or tight and (merged["rich"] or len(words) >= 2)) and not any(
                box.intersects(z) for z in zones
            ):
                result.append(merged)
                i = j
                continue
        result.append(first)
    return result


_AUTHOR = re.compile(r"^(?:\[\d+\]\s*)?(?:(?:de|van|von|da) )?[A-ZÀ-Þ][^\d,:;]{1,28},\s+[A-ZÀ-Þ]\.")
_REFERENCE = re.compile(r"^(?:References|Literature cited|Bibliography|参考文献)\s*[:：]?$", re.I)


def bibliography(lines):
    """Identify hanging bibliographic entries and prevent adjoining citations from fusing."""
    heading = next((i for i, line in enumerate(lines) if _REFERENCE.fullmatch(line["src"])), None)
    if heading is None and sum(bool(_AUTHOR.match(line["src"])) for line in lines) < 3:
        return
    active = None
    for i, line in enumerate(lines):
        if heading is not None and i <= heading:
            continue
        if not _plain(line):
            active = None
            continue
        r = fitz.Rect(line["rect"])
        if (
            _AUTHOR.match(line["src"])
            and r.width > 9 * line["size"]
            and (
                not active
                or r.x0 < active[1].x0 + 0.5 * line["size"]
                or abs(r.y0 - lines[i - 1]["rect"][1]) > line["size"] * 2
            )
        ):
            active = (i, r, line["size"])
            line["reference"] = i + 1
        elif active:
            ix, origin, size = active
            prev = fitz.Rect(lines[i - 1]["rect"])
            if (
                abs(size - line["size"]) <= 1.3
                and 0.45 * size <= r.y0 - prev.y0 <= 1.85 * size
                and -0.2 * size <= r.x0 - origin.x0 <= 2.4 * size
                and r.x1 <= origin.x1 + size * 2
                and not re.search(r"\b(?:19|20)\d\d[a-z]?\.\s*$", lines[i - 1]["src"])
            ):
                line["reference"] = ix + 1
            else:
                active = None
