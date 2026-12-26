"""Keep art and data tables out of translation, including resumed pre-2.1 jobs."""

from __future__ import annotations

import pymupdf as fitz


def protected(block):
    return bool(block.get("cell") or block.get("kind") in ("figure", "cell") or block.get("inside_art"))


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
    for block in rows:
        if not protected(block):
            if block.get("skip") or (block.get("preserve") and not block.get("confirmed")):
                block.update(preserve=True, text=block["src"])
            continue
        if block.get("confirmed") and block.get("text") and block["text"] != block["src"]:
            block["note_only"] = True
            continue
        block.update(preserve=True, text=block["src"])
        for field in ("pending", "error", "reason"):
            block.pop(field, None)
        block["issues"] = [block["risk"]] if block.get("risk") else []
    return view
