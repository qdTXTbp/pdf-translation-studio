"""Bounded, post-save visual checks of the actual exported sheets."""

from collections import defaultdict

import numpy as np
import pymupdf as fitz

from .performance import trim_pdf


def pixels(page, scale):
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY, annots=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)


def crop(image, box, scale):
    x, y, u, v = (max(0, round(z * scale)) for z in box)
    return image[y:v, x:u]


def inspect(path, original, metadata, blocks, origins, mapping, paired, stop):
    locations = defaultdict(list)
    for key, spans in mapping.items():
        for span in spans:
            locations[span["page"]].append((key, span))
    audit = []
    with fitz.open(path) as doc:
        for i, page in enumerate(doc):
            trim_pdf(fitz, i)
            if stop():
                raise InterruptedError()
            p = origins[i]
            meta = metadata[p]
            issues = []
            sizes = []
            checked = 0
            row = dict(page=p, output_page=i + 1, issues=issues)
            audit.append(row)
            if meta.get("skip"):
                row["skipped"] = True
                continue
            source = original[p]
            scale = min(2, 3000 / max(page.rect.width, page.rect.height))
            if paired and source.rect.width * scale > 1:
                scale = int(source.rect.width * scale) / source.rect.width
            image = pixels(page, scale)
            offset = source.rect.width if paired else 0
            aligned = (
                abs(page.rect.width - source.rect.width - offset) < 0.02
                and abs(page.rect.height - source.rect.height) < 0.02
                and all(
                    span["method"] in ("source", "replace", "anchor")
                    or span.get("journal_role") == "upright_table"
                    for _, span in locations[i]
                )
            )
            row["aligned"] = aligned
            protected = [
                (None, r)
                for r in meta.get("images", []) + meta.get("table_regions", []) + meta.get("strokes", [])
            ]
            authorized = []
            for key, span in locations[i]:
                block = blocks[key]
                box = fitz.Rect(span["rect"]) * page.rotation_matrix
                method = span["method"]
                if method in ("source", "anchor"):
                    if block.get("preserve") or method == "anchor":
                        protected.append((key, block["rect"]))
                    continue
                if method not in ("paragraph", "replace", "table", "continuation", "legend"):
                    continue

                def flag(reason, k=key, target=issues):
                    target.append(dict(block=k, reason=reason))

                if not (page.rect + (-1, -1, 1, 1)).contains(box):
                    flag("译文边缘超出页面")
                if span.get("size"):
                    sizes.append(span["size"])
                    if span["size"] < 6:
                        flag("可读字号不足 6 pt")
                piece = crop(image, box, scale)
                if not piece.size or int(piece.max()) - int(piece.min()) < 24:
                    flag("译区无明显墨迹或对比度不足")
                if aligned and method == "replace":
                    inner = fitz.Rect(span["rect"])
                    if paired:
                        inner = (inner - (offset, 0, offset, 0)) * source.derotation_matrix
                    if block.get("art_label"):
                        # Patch bounds and retained indices are in original page coordinates.
                        authorized.extend([*span.get("cover_rects", block["lines"]), list(inner)])
                        if span.get("retained_index"):
                            protected.append((key, span["retained_index"]))
                    if block.get("inset"):
                        if not (fitz.Rect(block["inset"]) + (-1, -1, 1, 1)).contains(inner):
                            flag("译文超出扫描片段边界")
                        authorized.extend([*block["lines"], list(inner)])
                    if block.get("bound") and not (fitz.Rect(block["bound"]) + (-1, -1, 1, 1)).contains(
                        inner
                    ):
                        flag("可能跨越单元格边界")
                    if block.get("column_bounds"):
                        left, right = block["column_bounds"]
                        if (
                            inner.x0 < min(left, block["rect"][0]) - 1
                            or inner.x1 > max(right, block["rect"][2]) + 1
                        ):
                            flag("可能跨栏")
                    elif (
                        block.get("column") == 1
                        and block["rect"][2] <= meta["w"] / 2
                        and inner.x1 > meta["w"] / 2 + 2
                    ):
                        flag("可能跨栏")
            if aligned and protected:
                ref = pixels(source, scale)
                for key, r in protected:
                    box = fitz.Rect(r) * source.rotation_matrix
                    box = box + (1, 1, -1, -1)
                    if box.is_empty:
                        continue
                    before = crop(ref, box, scale)
                    after = crop(image, box + (offset, 0, offset, 0), scale)
                    if key is None and authorized:
                        # Compare every pixel outside the specific OCR lines and
                        # their approved replacement. Keep neighbouring labels guarded.
                        before, after = before.copy(), after.copy()
                        for rect in authorized:
                            clip = (fitz.Rect(rect) * source.rotation_matrix) & box
                            if clip.is_empty:
                                continue
                            x, y, u, v = (round(z * scale) for z in clip)
                            x0, y0 = max(0, round(box.x0 * scale)), max(0, round(box.y0 * scale))
                            for part in (before, after):
                                part[max(0, y - y0 - 1) : v - y0 + 1, max(0, x - x0 - 1) : u - x0 + 1] = 255
                    if before.size < 12 or after.size < 12:
                        continue
                    checked += 1
                    # Rounding of fractional PDF page widths shifts antialiased edges.
                    # Compare aligned pixel interiors allowing one pixel of phase shift.
                    if min(*before.shape, *after.shape) < 4:
                        continue
                    h, w = min(before.shape[0], after.shape[0]), min(before.shape[1], after.shape[1])
                    a = before[1 : h - 1, 1 : w - 1].astype(np.int16)
                    diffs = min(
                        np.count_nonzero(np.abs(a - after[1 : h - 1, dx : dx + w - 2]) > 60)
                        for dx in ([1, 0, 2] if paired else [1])
                    )
                    if paired and diffs > max(5, 0.007 * a.size):
                        # Raster image resampling at a fractional Form XObject offset can
                        # soften edges. Require unsupported ink or lost ink in both directions.
                        def unmatched(x, y, h=h, w=w):
                            from numpy.lib.stride_tricks import sliding_window_view

                            neighbourhood = sliding_window_view(y[:h, :w], (3, 3))
                            return np.count_nonzero(
                                (x[1 : h - 1, 1 : w - 1] < 110) & (neighbourhood.min(axis=(-1, -2)) > 175)
                            )

                        diffs = unmatched(before, after) + unmatched(after, before)
                    if diffs > max(5, 0.007 * a.size):
                        issues.append(
                            dict(block=key, reason="保护区渲染变化，请对照原图", rect=r, changed=int(diffs))
                        )
            row.update(min_size=min(sizes, default=None), protected_checked=checked)
    return audit
