"""Protect graphic objects independently from translating their text labels."""

from __future__ import annotations

import re

import pymupdf as fitz


def protected(block):
    return bool(block.get("cell") or block.get("kind") in ("figure", "cell") or block.get("inside_art"))


def locked(block):
    """Text eligibility is separate from geometric protection of the underlying drawing."""
    return protected(block) and not block.get("art_label")


def read_only(block):
    return bool(block.get("joined_to") or locked(block))


def label_text(block):
    from .quality import keep
    from .science import SAMPLE_ID

    text = block["src"].strip()
    if (block.get("source_unverified") and not block.get("unverified_original")) or keep(text) or not text:
        return False
    if SAMPLE_ID.fullmatch(text) or re.fullmatch(
        r"[A-Z]{1,8}[-–]?\d+[-–]?[A-Z0-9]*[abcᵃᵇᶜ]?|[A-Z][a-z]{1,3}-\d{1,4}[a-z]|E[lI1]{1,3}c", text
    ):
        return False
    if re.fullmatch(
        r"(?:[^\w]|[\d₀-₉⁰¹²³⁴⁵⁶⁷⁸⁹]|[a-zA-Z](?![a-zA-Z])|ppm|ppb|cm|mm|nm|wt|mol|Hz|kPa|MPa|min|deg|meV|[μµ]m|eV)+",
        text,
    ):
        return False
    # Axis ticks, orientation markers and ions stay in the protected layer.
    return bool(re.search(r"[^\W\d_]{2,}|[\u3400-\u9fff]", text))


def allow_label(block):
    if block.get("preserve") and block.get("text") == block["src"]:
        block["text"] = ""
    if block.get("risk") == "旋转或竖排文字保留原样":
        block["risk"] = ""
    block.update(art_label=True, preserve=False)


def safe_label(block, meta, footprints, vector_ink):
    """Only native horizontal text without bitmap or vector intersections may move."""
    if (
        not block.get("art_label")
        or block.get("legend_only")
        or block.get("rotated")
        or block.get("ocr")
        or meta.get("scan")
        or block.get("source_unverified")
    ):
        return False
    limit = fitz.Rect(block.get("bound", block["rect"])) + (-0.2, -0.2, 0.2, 0.2)
    obstacles = [
        fitz.Rect(r)
        for r in (
            *meta.get("bitmaps", meta.get("images", [])),
            *meta.get("protected_insets", []),
            *meta.get("strokes", []),
        )
    ]
    for r in footprints:
        if not limit.contains(r) or any(r.intersects(other) for other in obstacles):
            return False
        if any(r.intersects(p) for p in vector_ink):
            return False
    return True


def regions(meta, blocks):
    """Union each table, including merged and empty cells and space between rows."""
    tables = {}
    for block in blocks:
        if block.get("cell") and block.get("bound"):
            tables.setdefault(block["cell"][0], fitz.Rect()).include_rect(block["bound"])
    boxes = [*meta.get("images", ()), *meta.get("table_regions", ()), *meta.get("protected_insets", ())]
    boxes += [list(box) for box in tables.values()]
    return [fitz.Rect(r) for r in dict.fromkeys(map(tuple, boxes)) if not fitz.Rect(r).is_empty]


def tag(blocks, meta):
    """Also cover old jobs with text labels classified as body on top of artwork."""
    boxes = regions(meta, blocks)
    for block in blocks:
        if protected(block) or block.get("inset"):
            continue
        rect = fitz.Rect(block["rect"])
        if any((rect & zone).get_area() > 0.58 * rect.get_area() for zone in boxes):
            block["inside_art"] = True


def mark(record):
    groups = {}
    for block in record["blocks"]:
        groups.setdefault(block["page"], []).append(block)
    for page, blocks in groups.items():
        tag(blocks, record["pages"][page])


def for_output(record):
    """A projection only. Never rewrite historical machine output or edit history."""
    rows = [dict(b) for b in record["blocks"]]
    view = dict(record, blocks=rows)
    mark(view)
    ids = {b["id"] for b in rows}
    for block in rows:
        block.pop("note_only", None)
        if block.get("joined_to") and block["joined_to"] not in ids:
            block.update(preserve=False, text="", issues=["合译来源缺失，请补译"])
            block.pop("skip", None)
            block.pop("joined_to")
        if not locked(block):
            if block.get("skip") or (
                block.get("preserve") and not (block.get("confirmed") or block.get("locked"))
            ):
                block.update(preserve=True, text=block["src"])
            continue
        if (
            (block.get("confirmed") or block.get("locked"))
            and block.get("text")
            and block["text"] != block["src"]
        ):
            block.update(art_label=True, legend_only=True, preserve=False)
            continue
        block.update(preserve=True, text=block["src"])
        for field in ("pending", "error", "reason"):
            block.pop(field, None)
        block["issues"] = [block["risk"]] if block.get("risk") else []
    return view
