"""Give a scanned PDF a text layer so the engine can translate it.

A scanned PDF holds one bitmap per page and no text at all. Measured on a
13-page ScanSnap scan: `text_layer_chars = 0`, one full-page image per page, no
vector content. The whole translation chain starts by extracting the text layer,
so there is nothing for it to work with -- not an extraction failure, simply
nothing there.

The fix is to build that layer ourselves:

    scanned page (bitmap only)
      -> OCR: text plus a quad for each line
      -> write the text back with render mode 3 (invisible)
      -> page now has a full-page backdrop AND an invisible text layer

That output shape is exactly what `server.scan_text_layer` already recognises
(`needs_normalize`), so the existing chain takes over from there: the backdrop
mode keeps the scan intact and the translation is laid over it.

**Coordinate mapping.** OCR runs on a rendered pixmap at RENDER_ZOOM, so its
pixels divide straight back into PDF points. Rendering at a fixed zoom rather
than reading the embedded image keeps the arithmetic trivial and independent of
whatever resolution the scanner used.

**Invisible, not absent.** Render mode 3 draws nothing yet keeps the glyphs
extractable, so `get_text()` and the engine can read the page while the scan
stays visually untouched.
"""

from __future__ import annotations

import os
from typing import Any, Protocol

import pymupdf

# OCR runs on the page rendered at this scale; divide its pixels by it to get
# PDF points back.
RENDER_ZOOM = 2.0
# Lines shorter than this are noise from the scan.
MIN_LINE_CHARS = 2
# Recognitions below this confidence are dropped rather than written into the
# text layer, where they would later be translated as if they were real.
MIN_CONF = 0.50
# A PDF averaging fewer extractable characters than this per page is a scan.
SCANNED_CHARS_PER_PAGE = 20
# PDF text render mode 3 = neither fill nor stroke.
INVISIBLE = 3

LATIN_FONT = "helv"
CJK_FONT = "china-s"


def _has_cjk(text: str) -> bool:
    return any("\u3400" <= c <= "\u9fff" or "\u3040" <= c <= "\u30ff" for c in text)


# Characters a reader could actually read. Publisher PDFs sometimes ship a font
# without a ToUnicode map: get_text() then returns control codes (\x01\x02 ...)
# instead of letters. The string is long, so a plain length test says "there is a
# text layer" -- but not one character of it can be translated. That is how a
# spectroscopy paper ended up stripped of its text layer and rasterised end to end.
_PRINTABLE = set(" .,;:()[]{}+-/%&<>=?!'\"*#_@$~|^")


def usable_chars(text: str) -> int:
    return sum(1 for c in text if c.isalnum() or c in _PRINTABLE)


def text_chars(path: str, limit: int = 4000) -> int:
    """Readable characters in the first few pages, for the scanned test."""
    doc = pymupdf.open(path)
    total = 0
    for pno, page in enumerate(doc):
        if pno >= 3:
            break
        total += usable_chars(page.get_text().strip())
        if total > limit:
            break
    doc.close()
    return total


def text_layer_state(path: str) -> str:
    """'ok', 'missing' (a scan) or 'unreadable' (a layer we cannot decode).

    The distinction decides the fix. A scan has nothing to remove, so adding an
    invisible text layer is enough. A PDF whose font has no ToUnicode map already
    carries text -- it is merely undecodable -- and the engine refuses the whole
    document with "The document contains too many CID chars". Those pages have to
    be rasterised, so the undecodable text stops existing.
    """
    try:
        doc = pymupdf.open(path)
    except Exception:  # noqa: BLE001
        return "ok"
    pages = len(doc)
    if not pages:
        doc.close()
        return "ok"
    probe = min(3, pages)
    readable = total = 0
    for i in range(probe):
        text = doc[i].get_text()
        total += len(text)
        readable += usable_chars(text)
    doc.close()
    if total == 0 or readable < SCANNED_CHARS_PER_PAGE * probe:
        return "missing"
    if readable / total < USABLE_MIN_RATIO:
        return "unreadable"
    return "ok"


def needs_text_layer(path: str) -> bool:
    """True when a PDF needs an OCR pass (a scan, or an undecodable layer)."""
    return text_layer_state(path) != "ok"


class Backend(Protocol):
    """An OCR engine. Implementations return (quad, text, confidence)."""

    name: str

    def recognize(self, pix: pymupdf.Pixmap) -> list[tuple[list[list[float]], str, float]]:
        ...


class RapidOcrBackend:
    """rapidocr-onnxruntime: ~20 MB, reuses the onnxruntime the engine ships."""

    name = "rapidocr"

    def __init__(self) -> None:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
        self._engine = RapidOCR()

    def recognize(self, pix: pymupdf.Pixmap):
        import numpy as np  # type: ignore
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
            pix.height, pix.width, pix.n)
        if pix.n == 1:
            img = np.repeat(img, 3, axis=2)
        elif pix.n == 4:
            img = img[:, :, :3]
        result, _ = self._engine(img)
        out = []
        for item in result or []:
            try:
                quad, text, score = item[0], item[1], item[2]
            except (IndexError, TypeError):
                continue
            out.append((quad, str(text), float(score)))
        return out


class PaddleVlBackend:
    """PaddleOCR-VL (0.9B VLM): best accuracy, needs a GPU and a model download.

    Kept behind the same interface so upgrading is a one-line change; the
    import is deferred because the package is large and optional.
    """

    name = "paddleocr-vl"

    def __init__(self) -> None:
        try:
            from paddleocr import PaddleOCRVL  # type: ignore
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "PaddleOCR-VL 未安装。安装：runtime\\python\\python.exe -m pip "
                "install paddleocr paddlepaddle-gpu"
            ) from exc
        self._engine = PaddleOCRVL()

    def recognize(self, pix: pymupdf.Pixmap):
        import numpy as np  # type: ignore
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
            pix.height, pix.width, pix.n)
        if pix.n == 1:
            img = np.repeat(img, 3, axis=2)
        elif pix.n == 4:
            img = img[:, :, :3]
        out = []
        try:
            result = self._engine.predict(img)
        except Exception:  # noqa: BLE001
            return out
        for res in result or []:
            boxes = getattr(res, "boxes", None) or (res.get("boxes") if isinstance(res, dict) else None)
            texts = getattr(res, "rec_texts", None) or (res.get("rec_texts") if isinstance(res, dict) else None)
            scores = getattr(res, "rec_scores", None) or (res.get("rec_scores") if isinstance(res, dict) else None)
            if not boxes or not texts:
                continue
            for i, txt in enumerate(texts):
                if i >= len(boxes):
                    break
                box = boxes[i]
                score = float(scores[i]) if scores and i < len(scores) else 0.9
                out.append((box, str(txt), score))
        return out


def _backend(name: str | None = None) -> Backend | None:
    """Pick a backend: the requested one, else PaddleOCR-VL, else rapidocr."""
    order = [name] if name else []
    order += ["paddleocr-vl", "rapidocr"]
    for candidate in order:
        if not candidate:
            continue
        cls = {"paddleocr-vl": PaddleVlBackend, "rapidocr": RapidOcrBackend}.get(candidate)
        if cls is None:
            continue
        try:
            return cls()
        except Exception:  # noqa: BLE001
            continue
    return None


def _quad_rect(quad: list[list[float]]) -> tuple[float, float, float, float]:
    xs = [float(p[0]) for p in quad]
    ys = [float(p[1]) for p in quad]
    return min(xs), min(ys), max(xs), max(ys)


def _merge_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join consecutive lines of one column into paragraph-sized blocks.

    This is the difference between a usable and a useless text layer. Writing
    each OCR line as its own text object makes the engine translate line by
    line, and a sentence cut into pieces translates into pieces -- measured on a
    1969 scan: "factorily explained; the recent reviews on the subject, by Boyd
    (1967)," came back as "人满意地得到解释；Boyd（" plus a separate "1967),".
    Merging restores the sentence before the engine ever sees it.

    Lines join when they share a column (left edges within half a character),
    are close vertically (under 1.8 line pitches), and are set at a similar size.
    """
    if not rows:
        return []
    ordered = sorted(rows, key=lambda r: (r["rect"][1], r["rect"][0]))
    out: list[dict[str, Any]] = [dict(ordered[0], parts=[ordered[0]["text"]])]
    for r in ordered[1:]:
        prev = out[-1]
        _, px0, _, py1 = prev["rect"]
        x0, y0, _, _ = r["rect"]
        gap = y0 - py1
        pitch = max(prev["height"], r["height"])
        same_col = abs(x0 - prev["rect"][0]) <= max(2.0, prev["height"] * 0.6)
        close = -pitch * 0.6 <= gap <= pitch * 1.8
        same_size = abs(r["size"] - prev["size"]) <= max(1.0, prev["size"] * 0.35)
        if same_col and close and same_size:
            prev["parts"].append(r["text"])
            prev["rect"] = (min(prev["rect"][0], x0), min(prev["rect"][1], y0),
                            max(prev["rect"][2], r["rect"][2]),
                            max(prev["rect"][3], r["rect"][3]))
            prev["height"] = max(prev["height"], r["height"])
            prev["size"] = max(prev["size"], r["size"])
        else:
            out.append(dict(r, parts=[r["text"]]))
    for blk in out:
        blk["text"] = " ".join(blk["parts"])
    return out


def _rows_to_blocks(rows: Any, zoom: float) -> list[dict[str, Any]]:
    """OCR rows (pixel quads) -> paragraph-sized blocks in PDF points."""
    raw: list[dict[str, Any]] = []
    for quad, text, score in rows:
        text = text.strip()
        if len(text) < MIN_LINE_CHARS or score < MIN_CONF:
            continue
        x0, y0, x1, y1 = _quad_rect(quad)
        px0, px1 = x0 / zoom, x1 / zoom
        py0, py1 = y0 / zoom, y1 / zoom
        h = max(1.0, py1 - py0)
        raw.append({"text": text, "rect": (px0, py0, px1, py1),
                    "height": h, "size": h * 0.82})
    return _merge_rows(raw)


# A block that is mostly digits or symbols is table data, an axis label or a
# numeric column -- not prose. Sending it to the model both produces worse text
# and costs a paragraph; leaving it out of the text layer keeps the printed
# original in place, which is what "don't translate the figures and tables"
# means in practice. A real sentence is over half letters by a wide margin.
NON_PROSE_LETTER_RATIO = 0.5


def _prose_like(text: str) -> bool:
    t = text.strip()
    if len(t) < 3:
        return False
    letters = sum(1 for c in t if c.isalpha())
    return letters / len(t) >= NON_PROSE_LETTER_RATIO


def _place_blocks(page: Any, blocks: list[dict[str, Any]]) -> int:
    """Write merged blocks back as invisible text. Returns how many landed."""
    blocks = [b for b in blocks if _prose_like(b.get("text", ""))]
    wrote = 0
    for blk in blocks:
        x0, y0, x1, y1 = blk["rect"]
        size = blk["size"]
        text = blk["text"]
        font = CJK_FONT if _has_cjk(text) else LATIN_FONT
        # PyMuPDF works in top-left origin coordinates, the same as the pixmap
        # OCR ran on -- so the box goes straight across, only padded a little:
        # OCR routinely reports a tight box, and a text box that does not fit
        # its content silently writes nothing (measured: 410 blocks, 0 written).
        #
        # Do NOT flip through "page_h - y": PyMuPDF already converts on write,
        # so flipping here mirrors the whole layer vertically. That is exactly
        # what happened before: every line landed at its mirror position, text
        # from the foot of the page was drawn at the top over the figures, and
        # the engine laid its translation out along those mirrored boxes.
        box = pymupdf.Rect(x0 - 1.0, y0 - 1.0,
                           x1 + 3.0, y1 + max(size, 4.0) * 0.6)
        if box.width < 2 or box.height < 2:
            continue
        # The layer is invisible, so shrinking the type costs nothing and
        # guarantees the text lands. Step down until it fits.
        placed = False
        for scale in (1.0, 0.85, 0.7, 0.55, 0.4, 0.28):
            candidate_fonts = (font, CJK_FONT) if font != CJK_FONT else (font,)
            for fname in candidate_fonts:
                try:
                    rc = page.insert_textbox(
                        box, text, fontsize=max(2.0, size * scale),
                        fontname=fname, render_mode=INVISIBLE, align=0)
                except Exception:  # noqa: BLE001
                    continue
                if rc is not None and rc >= 0:
                    placed = True
                    break
            if placed:
                break
        if placed:
            wrote += 1
    return wrote


def build_text_layer(src: str, dst: str, backend_name: str | None = None,
                     on_page: Any = None) -> dict[str, Any]:
    """OCR `src` and write `dst` with an invisible text layer over the scans.

    Returns a report; `ok` is False when no backend is installed, in which case
    the caller should keep its existing "no text layer" message.

    `on_page(done, total)` is called after each page. OCR takes seconds per page
    on CPU, so a caller that shows progress needs to hear about it while the
    work is happening -- not once at the end.
    """
    report: dict[str, Any] = {
        "ok": False, "backend": None, "pages": 0, "lines": 0,
        "skipped": [], "out": dst,
    }
    engine = _backend(backend_name)
    if engine is None:
        report["reason"] = "没有可用的 OCR 后端"
        return report

    report["backend"] = engine.name
    doc = pymupdf.open(src)
    total_pages = len(doc)
    for pno, page in enumerate(doc):
        try:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(RENDER_ZOOM, RENDER_ZOOM),
                                  alpha=False)
        except Exception:  # noqa: BLE001
            report["skipped"].append(pno + 1)
            continue
        try:
            rows = engine.recognize(pix)
        except Exception:  # noqa: BLE001
            report["skipped"].append(pno + 1)
            continue
        wrote = _place_blocks(page, _rows_to_blocks(rows, RENDER_ZOOM))
        report["lines"] += wrote
        if wrote:
            report["pages"] += 1
        if on_page is not None:
            try:
                on_page(pno + 1, total_pages)
            except Exception:  # noqa: BLE001
                pass
    try:
        doc.save(dst, garbage=3, deflate=True)
        report["ok"] = report["lines"] > 0
    except Exception as exc:  # noqa: BLE001
        report["reason"] = f"保存失败: {exc}"
    doc.close()
    return report


# --------------------------------------------------------------------------
# pages whose text layer is not in reading order
# --------------------------------------------------------------------------
# Some publisher PDFs store the text of a page split into many short runs whose
# order in the content stream is not the reading order. The engine groups
# adjacent runs into "paragraphs", so it glues the tail of one line to the head
# of another and sends nonsense to the model; the translation comes back
# scrambled and is then drawn on top of the leftover English.
#
# The signature is geometric, not lexical: in reading order the next line
# starts at or below the previous one, so a normal page only reverses where a
# new column begins (measured 0-3 per page). A layer written out of order
# reverses on almost every line (measured 8-9 per page).
#
# An earlier version of this test used mean word length and the share of 1-2
# character words. That fires on every chemistry paper -- they are dense with
# numbers, units and formulas, so their "words" are short by nature -- and it
# rebuilt a 16-page spectroscopy paper end to end for no reason.
SCRAMBLED_MIN_REVERSALS = 8
SCRAMBLED_MIN_LINES = 150
# Below this share of readable characters the text layer is useless (a font with
# no ToUnicode map yields \x01\x02 ... instead of letters). That is an OCR job,
# not a reordering job, and needs_text_layer() owns it.
USABLE_MIN_RATIO = 0.7
# One image this much larger than the page makes it a scan, not a text page.
BACKDROP_COVER = 0.6


def printable_ratio(text: str) -> float:
    """Share of characters a reader could actually read."""
    if not text:
        return 0.0
    return usable_chars(text) / len(text)


def line_reversals(page: Any) -> tuple[int, int]:
    """(times the next line starts above the previous one, line count)."""
    ys: list[float] = []
    try:
        d = page.get_text("dict")
    except Exception:  # noqa: BLE001
        return 0, 0
    for blk in d.get("blocks", []):
        for line in blk.get("lines", []):
            text = "".join(s.get("text", "") for s in line.get("spans", []))
            if text.strip():
                ys.append(line["bbox"][1])
    if len(ys) < 2:
        return 0, len(ys)
    rev = sum(1 for a, b in zip(ys, ys[1:]) if b < a - 3.0)
    return rev, len(ys)


def _has_backdrop(page: Any) -> bool:
    """True when one image covers most of the page: a scan, not a text page."""
    area = abs(page.rect.width * page.rect.height) or 1.0
    for img in page.get_images(full=True):
        try:
            rects = page.get_image_rects(img[0])
        except Exception:  # noqa: BLE001
            rects = []
        for rect in rects:
            if abs(rect.width * rect.height) / area > BACKDROP_COVER:
                return True
    return False


def scrambled_pages(path: str) -> list[int]:
    """1-based numbers of text pages whose text layer is out of reading order.

    Scans are left alone (the OCR path owns those, and re-rasterising them would
    only lose resolution), and so are pages whose text layer is unreadable --
    needs_text_layer() sends those through OCR instead.
    """
    out: list[int] = []
    try:
        doc = pymupdf.open(path)
    except Exception:  # noqa: BLE001
        return out
    try:
        for pno, page in enumerate(doc):
            if _has_backdrop(page):
                continue
            if printable_ratio(page.get_text()) < USABLE_MIN_RATIO:
                continue
            rev, lines = line_reversals(page)
            if lines >= SCRAMBLED_MIN_LINES and rev >= SCRAMBLED_MIN_REVERSALS:
                out.append(pno + 1)
    except Exception:  # noqa: BLE001
        return out
    finally:
        doc.close()
    return out


def rebuild_pages(src: str, dst: str, pages: list[int] | None,
                  backend_name: str | None = None, on_page: Any = None,
                  dpi: int = 200, whiten: bool = True) -> dict[str, Any]:
    """Give the listed pages a correct text layer, leaving the rest untouched.

    Each affected page is rendered to a bitmap which becomes the page content,
    so the broken layer cannot reach the engine at all. The original glyphs are
    then painted over in white: the page is a bitmap now, so covering them is the
    only way to keep them from showing through the translation. The OCR text goes
    back invisibly -- the same shape the rest of the pipeline already handles.

    dpi is the render scale. 200 keeps ordinary body text crisp when zoomed and
    costs one page-sized image per rebuilt page.
    """
    report: dict[str, Any] = {
        "ok": False, "backend": None, "pages": 0, "lines": 0,
        "skipped": [], "out": dst,
    }
    engine = _backend(backend_name)
    if engine is None:
        report["reason"] = "没有可用的 OCR 后端"
        return report
    report["backend"] = engine.name

    wanted = set(pages) if pages else None
    zoom = dpi / 72.0
    src_doc = pymupdf.open(src)
    out_doc = pymupdf.open()
    try:
        done = 0
        for pno, page in enumerate(src_doc):
            if wanted is not None and (pno + 1) not in wanted:
                out_doc.insert_pdf(src_doc, from_page=pno, to_page=pno)
                continue
            try:
                pix = page.get_pixmap(dpi=dpi, alpha=False)
            except Exception:  # noqa: BLE001
                out_doc.insert_pdf(src_doc, from_page=pno, to_page=pno)
                report["skipped"].append(pno + 1)
                continue
            new_page = out_doc.new_page(width=page.rect.width,
                                        height=page.rect.height)
            new_page.insert_image(new_page.rect, pixmap=pix)
            try:
                rows = engine.recognize(pix)
            except Exception:  # noqa: BLE001
                rows = []
            blocks = _rows_to_blocks(rows, zoom)
            # Paint out only the blocks OCR is about to redraw. Anything OCR
            # missed keeps its original glyphs: no translation will be laid over
            # it, so erasing it would just punch a hole in the page.
            # whiten=False keeps the page picture intact: used when the text layer
            # is unreadable (no ToUnicode) rather than out of order -- the glyphs
            # still look right to a reader, so erasing them would gut the page.
            boxes = []
            if whiten:
                try:
                    boxes = [pymupdf.Rect(b[0], b[1], b[2], b[3])
                             for b in page.get_text("blocks") if b[6] == 0]
                except Exception:  # noqa: BLE001
                    boxes = []
            covered: set[int] = set()
            for blk in blocks:
                br = pymupdf.Rect(blk["rect"])
                for i, rect in enumerate(boxes):
                    if i in covered:
                        continue
                    hit = rect & br
                    if not (hit.is_valid and hit.get_area() > 0):
                        continue
                    covered.add(i)
                    try:
                        new_page.draw_rect(
                            pymupdf.Rect(rect.x0 - 0.5, rect.y0 - 0.5,
                                         rect.x1 + 0.5, rect.y1 + 0.5),
                            color=None, fill=(1, 1, 1))
                    except Exception:  # noqa: BLE001
                        pass
            wrote = _place_blocks(new_page, blocks)
            report["lines"] += wrote
            if wrote:
                report["pages"] += 1
            done += 1
            if on_page is not None:
                try:
                    on_page(done, max(1, len(wanted) if wanted is not None else len(src_doc)))
                except Exception:  # noqa: BLE001
                    pass
        out_doc.save(dst, garbage=3, deflate=True)
        report["ok"] = report["lines"] > 0
    except Exception as exc:  # noqa: BLE001
        report["reason"] = f"保存失败: {exc}"
    finally:
        out_doc.close()
        src_doc.close()
    return report


def rebuild_report(rep: dict[str, Any]) -> str:
    if not rep.get("ok"):
        return rep.get("reason") or "OCR 重建未产生文字层"
    return (f"OCR 重建（{rep['backend']}）："
            f"{rep['pages']} 页、{rep['lines']} 段文字层已重写"
            + (f"，跳过 {len(rep['skipped'])} 页" if rep.get("skipped") else ""))


def summary(rep: dict[str, Any]) -> str:
    if not rep.get("ok"):
        return rep.get("reason") or "OCR 未产生文字层"
    return (f"OCR（{rep['backend']}）：{rep['pages']} 页、{rep['lines']} 行文字层已写入"
            + (f"，跳过 {len(rep['skipped'])} 页" if rep.get("skipped") else ""))


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) < 3:
        sys.exit("usage: ocr_layer.py <scanned.pdf> <out.pdf> [backend]")
    s, d = sys.argv[1], sys.argv[2]
    b = sys.argv[3] if len(sys.argv) > 3 else None
    print("需要 OCR:", needs_text_layer(s))
    rep = build_text_layer(s, d, b)
    print(summary(rep))
    if rep.get("ok"):
        print("新文件可提取字符:", text_chars(d))
