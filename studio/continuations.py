"""Paginate only translated blocks that could not safely replace the original."""

import pymupdf as fitz

from . import scientific_fonts
from .annotations import transfer_toc
from .documents import boxlist
from .typesetting import draw, wrap


def _write(page, lines, x, y, size, step, color):
    writer = fitz.TextWriter(page.rect)
    draw(writer, lines, x, y, size, step)
    scientific_fonts.finish(writer, page, color=color)


def paginate(src, fixed, mapping, groups, pages, stop, emit):
    """Insert after each original. Never redact or shrink the source to make room."""
    origins, locations = [], {}
    ink = (0.16, 0.13, 0.11)
    accent = (0.51, 0.21, 0.13)
    for i, meta in enumerate(pages):
        if stop():
            raise InterruptedError()
        base = len(origins)
        origins.append(i)
        rect = src[i].rect
        width = min(900, max(360, rect.width))
        height = min(1300, max(480, rect.height))
        x = min(65, width * 0.085)
        available = width - 2 * x
        bottom = height - 43
        page = None
        y = bottom
        for ordinal, block in enumerate(groups[i], 1):
            key = block["id"]
            spans = [dict(row, page=base) for row in mapping[key]]
            locations[key] = spans
            if (
                len(spans) != 1
                or spans[0]["method"] != "overflow"
                or not block.get("text")
                or block["text"] == block["src"]
                or meta.get("skip")
                or meta.get("original_only")
                or meta.get("policy") == "strict"
            ):
                continue
            if stop():
                raise InterruptedError()
            anchor = spans.pop()
            anchor.update(method="anchor", ordinal=ordinal)
            target = fitz.Point(*block["rect"][:2]) * src[i].rotation_matrix
            size = 11.5
            step = 18.5
            lines = wrap(block["text"], available, size)
            if not lines:
                raise ValueError("译文无法分行，请检查段落内容。")
            start = 0
            while start < len(lines):
                if stop():
                    raise InterruptedError()
                minimum = min(2, len(lines) - start)
                if page is None or y + 22 + step * minimum > bottom:
                    pos = len(origins)
                    emit(i, len(pages), "排入完整译文 · 原第 %d 页" % (i + 1))
                    page = fixed.new_page(pno=pos if pos < len(fixed) else -1, width=width, height=height)
                    origins.append(i)
                    title = f"原第 {i + 1} 页    /    译文续页 {pos - base}"
                    _write(page, [title], x, 23, 10, 14, accent)
                    page.draw_line((x, 43), (width - x, 43), color=(0.76, 0.70, 0.61), width=0.6)
                    _write(page, [str(pos + 1)], x, height - 30, 9, 12, ink)
                    y = 60
                role = "图内标签" if block.get("art_label") else "表格" if block.get("cell") else "段落"
                label = f"{role} {ordinal}" + ("（续）" if start else "") + "    ·    返回原段"
                _write(page, [label], x, y, 9, 13, accent)
                page.insert_link(
                    {
                        "kind": fitz.LINK_GOTO,
                        "from": fitz.Rect(x, y - 2, x + 151, y + 13),
                        "page": base,
                        "to": target,
                    }
                )
                y += 21
                count = min(int((bottom - y) / step), len(lines) - start)
                if len(lines) - start - count == 1 and count > 2:
                    count -= 1
                _write(page, lines[start : start + count], x, y, size, step, ink)
                end = y + count * step
                spans.append(
                    dict(
                        method="continuation",
                        page=page.number,
                        rect=boxlist(fitz.Rect(x, y - 1, width - x, end - 2)),
                        size=size,
                        ordinal=ordinal,
                        origin_rect=block["rect"],
                        continued=True,
                    )
                )
                start += count
                y = end + 15
            spans.append(anchor)
    transfer_toc(src, fixed, origins)
    return origins, locations
