"""Read table axes in their local coordinates. Never synthesize a value or an empty cell."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import defaultdict

import pymupdf as fitz

from .documents import combine, joined
from .science import SAMPLE_ID

CAPTION = re.compile(r"^\s*(Fig(?:ure)?\.?|Table|图|表)\s*(\d+)\b(?![,，])", re.I)
SAMPLE = re.compile(r"[A-Z]{2,9}[-‐]?\d{2,8}(?:[-‐][A-Z])?[abcᵃᵇᶜ]?")
PEAK = re.compile(r"(?<![\w,.])(\d{1,3})\s*[—–]\s*([^;]{1,90}?)\s*\(([A-Z][A-Za-z0-9₀-₉⁺⁻]+)\)")


def image_labels(page, blocks, images, sampled, policy, cache, refresh, stop):
    """OCR of figures creates legend entries, never editable pixels on the image."""
    from . import artwork, figure_ocr
    from .analysis import recognize, undecoded
    from .documents import _ocr, boxlist, coverage

    gaps = []
    remaining_tiles = 4

    def detail(p, clip):
        return _ocr(p, clip, detail=True)

    def read_tile(clip):
        nonlocal remaining_tiles
        if remaining_tiles <= 0:
            return None
        remaining_tiles -= 1
        return recognize(page, detail, policy + "-small-4.2-v1", cache, clip, refresh)

    def sideways(p, clip):
        return _ocr(p, clip, sideways=True)

    for img in dict.fromkeys(tuple(boxlist(r)) for r in images):
        region = fitz.Rect(img) & (page.rect * page.derotation_matrix)
        if region.width < 54 or region.height < 36 or region.get_area() < page.rect.get_area() * 0.014:
            continue
        if any(b.get("inset") and coverage(b["inset"], region) > 0.85 for b in blocks):
            continue
        if stop():
            raise InterruptedError()
        clip = boxlist(region)
        try:
            hits = sampled.get(img)
            if hits is None:
                hits = recognize(page, _ocr, policy, cache, clip, refresh)
            if remaining_tiles:
                hits = figure_ocr.refine(region, hits, read_tile, stop)
            found = [(r, False) for r in hits]
            if region.width > 125 and region.height > 88 and any(re.search(r"\d", r["src"]) for r in hits):
                # Vertical y-axis text is often dropped in the horizontal pass.
                if stop():
                    raise InterruptedError()
                axes = [region.x0]
                # Use tall detected fragments to find additional panels, even if
                # the embedded image contains two or three plots in one bitmap.
                for row in hits:
                    r = fitz.Rect(row["rect"])
                    if (
                        r.height > 1.6 * r.width
                        and re.search(r"[a-zA-Z]{2,}", row["src"])
                        and all(abs(r.x0 - x) > 65 for x in axes)
                    ):
                        axes.append(max(region.x0, r.x0 - 4))
                for x in axes:
                    if stop():
                        raise InterruptedError()
                    edge = boxlist(
                        fitz.Rect(x, region.y0, min(x + min(52, region.width * 0.20), region.x1), region.y1)
                    )
                    for r in recognize(page, sideways, policy + "-axis", cache, edge, refresh):
                        rect = fitz.Rect(r["rect"])
                        if (
                            r.get("confidence", 0) > 0.82
                            and rect.height > 1.7 * rect.width
                            and len(r["src"]) >= 3
                        ):
                            found.append((r, True))
                # A complete vertical pass takes precedence over its two fragments.
                found.sort(key=lambda item: (item[1], len(item[0]["src"])), reverse=True)
        except InterruptedError:
            raise
        except (RuntimeError, ValueError, OSError, ImportError, MemoryError):
            gaps.append(dict(rect=clip, reason="图表局部识别未完成"))
            continue
        start = len(blocks)
        for row, axis in found:
            text = row["src"].strip()
            box = row["rect"]
            conf = row.get("confidence", 0)
            if not text or coverage(box, clip) < 0.80 or axis and not artwork.label_text(row):
                continue
            if any(
                coverage(box, other["rect"]) > 0.30 or coverage(other["rect"], box) > 0.58 for other in blocks
            ):
                continue
            if conf < 0.5 or undecoded(text):
                gaps.append(dict(rect=box, reason="图内文字识别不清"))
                continue
            risk = "图内文字经 OCR 识别，请对照原图"
            source = dict(text=text, rect=box, origin="ocr", confidence=conf)
            if row.get("detail"):
                source["detail"] = row["detail"]
                if row.get("first"):
                    source.update(first=row["first"], first_confidence=row["first_confidence"])
            blocks.append(
                dict(
                    src=text,
                    text=text,
                    preserve=True,
                    inside_art=True,
                    legend_only=True,
                    rect=box,
                    lines=[box],
                    size=row["size"],
                    kind="figure",
                    ocr=True,
                    source_rows=[source],
                    page=page.number,
                    rotated=axis,
                    rich=False,
                    backdrop=False,
                    color=0,
                    risk=risk,
                    issues=[risk],
                    label_uncertain=conf < 0.82 or bool(re.fullmatch(r"E[lI1]{1,3}c", text)),
                )
            )
        if len(blocks) > start:
            blocks[start:] = figure_ocr.group(blocks[start:], page)
        elif not any(coverage(b["rect"], clip) > 0.8 for b in blocks):
            gaps.append(dict(rect=clip, reason="图像内文字尚未判定"))
    return gaps


def _position(b):
    x, y, u, v = b["rect"]
    dx, dy = b.get("direction", (0, -1))
    return ((x + u) * dx + (y + v) * dy) / 2, ((y + v) * dx - (x + u) * dy) / 2


def _label(text):
    return (
        text.translate(str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉"))
        if re.fullmatch(r"(?:[A-Z][a-z]?\d*){2,}", text)
        else text
    )


def _closest(offset, anchors, limit):
    ranks = sorted((abs(x - offset), i) for i, x in enumerate(anchors))
    if not ranks or ranks[0][0] > limit or len(ranks) > 1 and ranks[1][0] - ranks[0][0] < 0.5:
        return None
    return ranks[0][1]


def _grid(rows):
    """Infer a rotated grid only when both header and row keys have printed evidence."""
    header = next((b for b in rows if b["src"].casefold() in ("sample", "specimen", "样品", "样本")), None)
    if not header:
        return
    x, y = _position(header)
    columns = sorted((b for b in rows if abs(_position(b)[1] - y) < 1.6), key=lambda b: _position(b)[0])
    samples = sorted(
        (
            b
            for b in rows
            if abs(_position(b)[0] - x) < 17 and SAMPLE.fullmatch(b["src"]) and _position(b)[1] > y + 2
        ),
        key=lambda b: _position(b)[1],
    )
    if len(columns) < 3 or len(samples) < 2:
        return
    titles = [_label(b["src"]) for b in columns]
    keys = [b["src"].translate(str.maketrans("abc", "ᵃᵇᶜ")) for b in samples]
    if len(set(keys)) != len(keys) or len(set(titles)) != len(titles):
        return
    cx = [_position(b)[0] for b in columns]
    cy = [_position(b)[1] for b in samples]
    cells = [[[] for _ in titles] for _ in keys]
    caption = next((b["src"] for b in rows if CAPTION.match(b["src"])), "")
    for i, b in enumerate(columns):
        b["art_index"] = dict(column=titles[i], header=True)
    ambiguous = []
    for b in sorted(rows, key=lambda b: _position(b)[1]):
        b["caption"] = caption if caption != b["src"] else ""
        u, v = _position(b)
        if v <= y + 1.6 or v > cy[-1] + max(5, b["size"]):
            continue
        col = _closest(u, cx, max(10, (b["rect"][3] - b["rect"][1]) * 0.45))
        # Wrapped labels can occupy several baselines under one sample key.
        # Offset by less than half a row pitch to allow for raised glyphs.
        row = bisect_right(cy, v + min(4.4, 0.48 * min(y1 - y0 for y0, y1 in zip(cy, cy[1:])))) - 1
        if col is None or row < 0:
            ambiguous.append(b["id"])
            continue
        b["art_index"] = dict(row=keys[row], column=titles[col])
        cells[row][col].append(dict(block=b["id"], value=b["src"]))
    return dict(
        caption=caption,
        columns=titles,
        rows=keys,
        cells=cells,
        ambiguous=ambiguous,
        rect=combine(b["rect"] for b in rows),
        direction=header.get("direction", [0, -1]),
    )


def _spectrum_panels(rows, region):
    """Use a repeated horizontal axis to separate side-by-side spectra."""

    def cx(b):
        return (b["rect"][0] + b["rect"][2]) / 2

    axes = sorted(
        (
            b
            for b in rows
            if re.fullmatch(r"wavelength\s*[,(/]?\s*nm\)?", b["src"], re.I)
            and b["rect"][1] > region.y0 + 0.58 * region.height
        ),
        key=cx,
    )
    if not axes or any(cx(b) - cx(a) < 0.45 * region.width / len(axes) for a, b in zip(axes, axes[1:])):
        return []
    # Do not split an unrelated diagram or infer an unprinted label.
    if not any(b["src"].casefold() == "absorbance" for b in rows):
        return []
    cuts = [(cx(a) + cx(b)) / 2 for a, b in zip(axes, axes[1:])]

    def panel(b):
        # A vertical y label sits on the left edge of its own plot, sometimes
        # a few pixels before the midpoint of adjacent x-axis titles.
        if b.get("rotated") and b["src"].casefold() == "absorbance":
            return next((i for i, a in enumerate(axes) if cx(a) > cx(b)), len(axes) - 1)
        return bisect_right(cuts, cx(b))

    panels = []
    for i, axis in enumerate(axes):
        members = [b for b in rows if panel(b) == i]
        labels = {b["src"].casefold() for b in members}
        paired = {"start", "end"}.issubset(labels)
        name = "" if len(axes) == 1 else ("左图", "右图")[i] if len(axes) == 2 else f"从左第 {i + 1} 图"
        for b in members:
            b["panel"] = name
            value = b["src"].casefold()
            if b is axis:
                b["axis_term"] = "波长 / nm"
            elif value == "absorbance":
                b["axis_term"] = "吸光度"
            elif paired and value in ("start", "end"):
                b["axis_term"] = {"start": "初始", "end": "终态"}[value]
        panels.append(
            dict(
                ordinal=i + 1,
                name=name,
                axis=axis["id"],
                labels=[b["id"] for b in members if b.get("axis_term")],
            )
        )
    return panels


def _fluid_term(block):
    """Only this paper groups hydrogen sulfide under the author's 'sulfonated' heading."""
    for term, zh in (("sulfonated compounds", "含硫化合物"), ("nitrogenated compounds", "含氮化合物")):
        match = re.search(r"(?<![\w-])" + term + r"\b", block["src"], re.I)
        if not match:
            continue
        explicit = next(
            (t for s, t in block.get("terms", []) if s.casefold() == term),
            None,
        )
        if not explicit:
            block.setdefault("terms", []).insert(0, [match[0], zh])
            if term == "sulfonated compounds":
                block["document_term"] = dict(
                    original=match[0], translation=zh, basis="本文表内分类包含 H₂S，仅在本文中使用"
                )
        # Preserve the exact printed formula. Phrases embedded in prose stay in the model input.
        suffix = block["src"][match.end() :]
        if (
            match.start()
            or not block.get("art_label")
            or (suffix and not (block.get("cell") and re.fullmatch(r" \(H₂S-C[₀-₉]+H[₀-₉]+S\)", suffix)))
        ):
            continue
        note = "（原文 sulfonated compounds）" if block.get("document_term") and suffix else ""
        return (explicit or zh) + note + suffix
    return ""


def caption_terms(blocks, settings, *, doi=None):
    """A plot-specific label is not a global dictionary substitution."""
    from .quality import changes, diagnose

    if (
        settings["target"] != "zh"
        or settings.get("vocabulary") == "manual"
        or not settings.get("auto_fix", True)
    ):
        return
    excluded = settings.get("excluded", ())
    fluid = (
        doi == "10.3390/min15090890"
        and not {"chemistry", "chemistry-plus"}.intersection(excluded)
        and any(
            row.get("cell") and re.fullmatch(r"Sulfonated compounds \(H₂S-C[₀-₉]+H[₀-₉]+S\)", row["src"])
            for row in blocks
        )
    )
    for b in blocks:
        if b.get("preserve") or any(
            b.get(k) for k in ("skip", "confirmed", "locked", "conflicts", "pending", "text")
        ):
            continue
        local = _fluid_term(b) if fluid and b["kind"] != "references" and not b.get("exact_term") else ""
        if not b.get("art_label"):
            continue
        if "optics" not in excluded:
            local = local or b.get("axis_term")
        if not local and not (
            fluid and b["src"].casefold() in ("nitrogenated compounds", "sulfonated compounds")
        ):
            continue
        target = b.get("exact_term") or local
        if not target:
            continue
        if changes(b["src"], target):
            continue
        b.update(text=target, initial=target, local_caption=True)
        b["issues"] = diagnose(b, settings["target"])


def _captions(rows, meta):
    figures = []
    for b in rows:
        m = CAPTION.match(b["src"])
        if not m or b["kind"] != "caption" or m[1].lower().startswith(("t", "表")):
            continue
        figures.append(dict(number=int(m[2]), block=b["id"], rect=b["rect"]))
    used = set()
    for item in sorted(figures, key=lambda v: (v["rect"][1], v["rect"][0])):
        caption = fitz.Rect(item["rect"])
        eligible = []
        for box in meta.get("images", []):
            region = fitz.Rect(box)
            width = min(region.x1, caption.x1) - max(region.x0, caption.x0)
            if tuple(box) in used or width < min(region.width, caption.width) * 0.5:
                continue
            dy = caption.y0 - region.y1
            if -3 <= dy <= max(66, meta["h"] * 0.095):
                eligible.append((abs(dy), -region.get_area(), box))
        if eligible:
            box = min(eligible)[2]
            used.add(tuple(box))
            item["image"] = box
            cap = next(b for b in rows if b["id"] == item["block"])
            members = []
            for b in rows:
                if b is cap:
                    continue
                r = fitz.Rect(b["rect"])
                if (r & fitz.Rect(box)).get_area() > r.get_area() * 0.75:
                    b.update(figure=item["number"], caption=cap["src"])
                    members.append(b)
            item["panels"] = _spectrum_panels(members, fitz.Rect(box))
    return figures


def classify(record, selected):
    groups = defaultdict(list)
    for b in record["blocks"]:
        if b["page"] in selected:
            groups[b["page"]].append(b)
    last_figure = None
    for p, rows in groups.items():
        meta = record["pages"][p]
        rotated = defaultdict(list)
        for b in rows:
            if b.get("rotated"):
                rotated[tuple(b.get("direction", [0, -1]))].append(b)
        meta["rotated_tables"] = [grid for seq in rotated.values() if (grid := _grid(seq))]
        meta["figures"] = _captions(rows, meta)
        peaks = []
        for i, b in enumerate(rows):
            m = CAPTION.match(b["src"])
            if m and b["kind"] == "caption" and m[1].lower().startswith(("f", "图")):
                last_figure = (p, int(m[2]))
            if not last_figure or p - last_figure[0] > 1 or not re.search(r"\d[—–]", b["src"]):
                continue
            text = b["src"]
            if i + 1 < len(rows) and re.fullmatch(r"\([A-Z][A-Za-z0-9₀-₉⁺⁻]+\)\.?", rows[i + 1]["src"]):
                text = joined([text, rows[i + 1]["src"]])
            markers = list(PEAK.finditer(text))
            if not any(m[1] == "1" for m in markers) or not any(m[1] == "2" for m in markers):
                continue
            for marker in markers:
                if int(marker[1]) > len(markers) and ")" in marker[2]:
                    continue
                peaks.append(
                    dict(
                        figure=last_figure[1],
                        number=int(marker[1]),
                        name=marker[2],
                        formula=marker[3],
                        block=b["id"],
                    )
                )
        meta["peaks"] = peaks


def evidence(pages, blocks):
    samples = defaultdict(list)
    figures = []
    peaks = []
    grids = []
    for b in blocks.values():
        if b.get("skip") or b.get("reference"):
            continue
        for match in SAMPLE_ID.finditer(b["src"]):
            samples[match[0]].append(dict(page=b["page"] + 1, block=b["id"]))
    for p, meta in enumerate(pages, 1):
        if meta.get("skip"):
            continue
        figures.extend(dict(page=p, **row) for row in meta.get("figures", []))
        grids.extend(dict(page=p, **grid) for grid in meta.get("rotated_tables", []))
        for row in meta.get("peaks", []):
            txt = blocks.get(row["block"], {}).get("text", "")
            match = re.search(
                r"(?<!\d)"
                + str(row["number"])
                + r"\s*[—–:：\-、.]\s*([^;；]{1,90}?)\s*[（(]"
                + re.escape(row["formula"])
                + r"[）)]",
                txt,
            )
            peaks.append(dict(page=p, **row, translation=match[1] if match else ""))
    return dict(figures=figures, rotated_tables=grids, peaks=peaks, sample_positions=dict(samples))
