"""Measured, embedded type for Chinese papers. Coordinates are in PDF points."""

import re
from functools import lru_cache
from itertools import groupby

import pymupdf as fitz

from . import scientific_fonts as science
from .documents import boxlist
from .typesetting import _wrap

INK = (0.095, 0.092, 0.08)
SUB = (0.18, 0.215, 0.24)
LINK = (0.04, 0.29, 0.44)


@lru_cache(2)
def face(bold=False):
    return fitz.Font(
        fontbuffer=science.verified("StudioSerifSC-Bold.ttf" if bold else "StudioSerifSC-Book.ttf")
    )


@lru_cache(8192)
def _font(ch, bold):
    value = ord(ch)
    # Use STIX for the raised/lowered scientific run.
    if ch in "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻₀₁₂₃₄₅₆₇₈₉₊₋" or not face(bold).has_glyph(value):
        if science.font(0).has_glyph(value):
            return science.font(0)
        return science.font(science.pick(ch))
    return face(bold)


@lru_cache(24576)
def advance(ch, bold=False):
    return _font(ch, bold).glyph_advance(ord(ch))


@lru_cache(24576)
def length(text, bold=False):
    return sum(advance(c, bold) for c in text)


def wrapped(text, width, size, bold=False):
    lines = _wrap(text, max(width - 0.18, 1), size, measure=lambda s: length(s, bold))
    # Prefer a balanced last line for a short title or two-line caption.
    if 1 < len(lines) < 5 and "\n" not in text and length(lines[-1], bold) * size < width * 0.43:
        for ratio in (0.94, 0.89, 0.84, 0.78, 0.72):
            trial = _wrap(text, width * ratio, size, measure=lambda s: length(s, bold))
            if len(trial) > len(lines):
                break
            if length(trial[-1], bold) > length(lines[-1], bold):
                lines = trial
                if length(lines[-1], bold) >= length(lines[0], bold):
                    break
    if len(lines) == 2 and not justify_candidate(text):
        # A scientific label should break at a space before a whole phrase.
        candidates = [
            (text[: m.start()], text[m.end() :])
            for m in re.finditer(r" +", text)
            if m.start() and m.end() < len(text)
        ]
        options = [pair for pair in candidates if all(length(s, bold) * size <= width - 0.14 for s in pair)]
        if options:
            return list(min(options, key=lambda pair: abs(length(pair[0], bold) - length(pair[1], bold))))
    return lines


def justify_candidate(text):
    return len(text) > 45 or "\n" in text or not re.search(r"[一-龥]", text)


def fit(
    text,
    bounds,
    size,
    floor=6.4,
    *,
    bold=False,
    align="left",
    leading=1.28,
    center=False,
    justify=False,
    color=INK,
    exact=False,
):
    """Plan first, so a fallback never leaves a half-painted block."""
    r = fitz.Rect(bounds)
    if r.is_empty or not text.strip():
        return
    size = max(floor, min(size, r.height / 0.99))
    while True:
        lines = wrapped(text, r.width, size, bold)
        if lines and all(length(s, bold) * size <= r.width + 0.05 for s in lines):
            min_step = size * (1.14 if size < 8.4 else 1.17)
            step = min(size * leading, (r.height - size) / max(1, len(lines) - 1))
            if len(lines) == 1 or step >= min_step - 0.02:
                step = max(min_step, step)
                used = size + step * (len(lines) - 1)
                if used <= r.height + 0.08:
                    top = r.y0 + (r.height - used) / 2 if center else r.y0
                    return plan(
                        lines, fitz.Rect(r.x0, top, r.x1, top + used), size, step, bold, align, justify, color
                    )
        if size <= floor + 0.01 or exact:
            return
        size = max(floor, size - 0.22)


def plan(lines, rect, size, step, bold=False, align="left", justify=False, color=INK):
    x0, y0, x1, y1 = rect
    entries = []
    left = x1
    right = x0
    for n, line in enumerate(lines):
        width = length(line, bold) * size
        extra = max(0.0, x1 - x0 - width)
        center = align == "center"
        x = x0 + (extra / 2 if center else extra if align == "right" else 0.0)
        gaps = _gaps(line) if justify and n != len(lines) - 1 and extra < 0.16 * (x1 - x0) else ()
        gap = extra / len(gaps) if gaps and extra < 0.13 * size * len(gaps) else 0
        left = min(left, x)
        right = max(right, x + width + len(gaps) * gap)
        entries.append((x, y0 + size * 0.87 + n * step, line, gaps, gap))
    return dict(
        rect=boxlist([left, y0, right, y1]), size=round(size, 3), entries=entries, bold=bold, color=color
    )


def _gaps(text):
    return {m.end() for m in re.finditer(r"[\u3400-\u9fff，。；：](?=[\u3400-\u9fff（])", text)}


def draw(page, plans, *, upward=False, angle=0):
    writers = {}
    frame = fitz.Rect(0, 0, page.rect.height, page.rect.width) if upward else page.rect
    for spec in plans:
        bold = spec["bold"]
        color = spec["color"]
        if color not in writers:
            writers[color] = fitz.TextWriter(frame)
        w = writers[color]
        for x, y, line, gaps, gap in spec["entries"]:
            size = spec["size"]
            i = 0
            for f, chs in groupby(line, key=lambda c: _font(c, bold)):
                chunk = "".join(chs)
                begin = 0
                cuts = [j + 1 for j in range(len(chunk)) if gap and i + j + 1 in gaps]
                for end in [*cuts, len(chunk)]:
                    if begin < end:
                        part = chunk[begin:end]
                        w.append((x, y), part, font=f, fontsize=size)
                        x += length(part, bold) * size
                        if gap and i + end in gaps:
                            x += gap
                    begin = end
                i += len(chunk)
    cb = page.cropbox_position
    matrix = (
        fitz.Matrix(1, 0, 0, -1, 0, page.rect.height)
        * ~page.transformation_matrix
        * fitz.Matrix(1, 0, 0, 1, -cb.x, -cb.y - page.mediabox.y0)
    )
    if upward:
        # TextWriter emits PDF coordinates (bottom left). The virtual sheet
        # has swapped sides so the baseline runs from bottom to top.
        matrix = fitz.Matrix(0, 1, -1, 0, page.rect.width, 0) * matrix
    if angle:
        r = fitz.Rect(plans[0]["rect"])
        x, y = (r.x0 + r.x1) / 2, page.rect.height - (r.y0 + r.y1) / 2
        matrix = (
            fitz.Matrix(1, 0, 0, 1, -x, -y) * fitz.Matrix(-angle) * fitz.Matrix(1, 0, 0, 1, x, y) * matrix
        )
    for c, w in writers.items():
        science.finish(w, page, color=c, matrix=matrix)
