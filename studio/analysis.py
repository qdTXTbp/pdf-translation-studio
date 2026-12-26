"""Unrotated page evidence, independent of the paragraph builder and the translator."""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pymupdf as fitz

from .paths import digest, fingerprint, read, save

FLAGS = fitz.TEXTFLAGS_RAWDICT & ~(fitz.TEXT_PRESERVE_IMAGES | fitz.TEXT_USE_CID_FOR_UNKNOWN_UNICODE)
OCR_VERSION = "rapid-210.1"


@dataclass
class PageAnalysis:
    labels: list
    route: str
    confidence: str
    chars: int
    unknown: int
    suspect: int
    hidden: bool
    rotation: int
    regions: list
    witnesses: list
    fonts_without_map: list
    font_recovered: int = 0

    def public(self):
        return {k: v for k, v in vars(self).items() if k != "witnesses"}


def undecoded(text):
    return "\ufffd" in text or any(
        unicodedata.category(c) in ("Co", "Cc", "Cs") and c not in "\r\n\t" for c in text
    )


def math_font(name):
    return bool(
        re.search(r"mathematicalpi|math|symbol|dingbat|cmsy|cmex|stix|msam|msbm|mtmi|mtex", name, re.I)
    )


def analyze(page):
    from .scans import invisible_text

    native = page.get_text("dict", flags=FLAGS)
    lines = [line for group in native["blocks"] for line in group.get("lines", [])]
    text = "".join(s["text"] for line in lines for s in line["spans"])
    unknown = text.count("\ufffd")
    suspect = sum(unicodedata.category(c) in ("Co", "Cc", "Cs") and c not in "\r\n\t" for c in text)
    images = [fitz.Rect(i["bbox"]) for i in page.get_image_info() if i.get("bbox")]
    total = max(1, page.cropbox.get_area())
    invisible = any(s.get("alpha", 255) == 0 for row in lines for s in row["spans"])
    hidden = bool(lines and (images or invisible) and invisible_text(page))
    witnesses = [
        list(line["bbox"]) for line in lines if sum(len(s["text"].strip()) for s in line["spans"]) >= 4
    ]
    regions = [
        list(r)
        for r in images
        if r.get_area() > 0.15 * total and sum(r.contains(fitz.Rect(w).tl) for w in witnesses) < 3
    ]
    missing = []
    for xref, _, kind, name, *_ in page.get_fonts():
        if xref and kind == "Type0" and page.parent.xref_get_key(xref, "ToUnicode")[0] == "null":
            missing.append(name)
    labels = []
    if unknown or suspect:
        labels.append("异常编码")
    ambiguous = [s for row in lines for s in row["spans"] if undecoded(s["text"])]
    restored = 0
    if unknown and any(math_font(s["font"]) for s in ambiguous):
        from .font_evidence import resolve

        restored = resolve(page, page.get_text("rawdict", flags=FLAGS)) or 0
        if restored:
            labels.append("内嵌字形已还原")
    symbols = bool(ambiguous) and all(math_font(s["font"]) for s in ambiguous)
    local = bool(ambiguous) and (
        symbols or (len(ambiguous) <= 12 and (unknown + suspect) * 5 < len(text.strip()))
    )
    if symbols:
        labels.append("数学字体待核对")
    if hidden:
        labels.append("隐藏 OCR" if images else "无图隐藏文字")
    elif invisible:
        labels.append("局部隐藏文字")
    if text.strip():
        if not hidden and not unknown and not suspect:
            labels.append("原生文字")
        if regions and not hidden:
            labels.append("图文混合")
    elif images:
        labels.append("扫描或纯图")
    elif page.get_drawings():
        labels.append("矢量图或轮廓字")
    else:
        labels.append("空白")
    if page.rotation:
        labels.append("旋转")
    if any(line.get("wmode") or abs(line["dir"][1]) > 0.1 or line["dir"][0] < 0 for line in lines):
        labels.append("竖排或旋转文字")
    route = "native"
    if (
        (unknown or suspect)
        and not local
        or hidden
        or (not text.strip() and "空白" not in labels)
        or (len(text.strip()) < 25 and any(r.get_area() > 0.64 * total for r in images))
    ):
        route = "page"
    elif regions or local:
        route = "region"
    return PageAnalysis(
        labels,
        route,
        "需复核" if route != "native" or invisible or any("竖排" in t for t in labels) else "原生证据",
        len(text.strip()),
        unknown,
        suspect,
        hidden,
        page.rotation,
        regions,
        [list(w[:4]) for w in page.get_text("words", flags=FLAGS) if len(w[4]) >= 3],
        missing,
        restored,
    )


def uncovered(witnesses, blocks):
    # Index into horizontal bands so dense tables need not scan every line per word.
    # Keep pathological oversized boxes in a separate bucket.
    bands = {}
    large = []
    rects = [r for b in blocks for r in b["lines"]]
    for r in rects:
        first, last = int(r[1] // 32), int(r[3] // 32)
        if last - first > 64:
            large.append(r)
            continue
        for i in range(first, last + 1):
            bands.setdefault(i, []).append(r)
    missing = []
    for w in witnesses:
        x, y, u, v = w
        if x >= u or y >= v:
            continue
        first, last = int(y // 32), int(v // 32)
        required = 0.45 * (u - x) * (v - y)

        def covers(r, x=x, y=y, u=u, v=v, required=required):
            return (max(0, min(r[2], u) - max(r[0], x)) * max(0, min(r[3], v) - max(r[1], y))) >= required

        if last - first > 64:
            matched = any(map(covers, rects))
        else:
            matched = any(map(covers, large)) or any(
                any(map(covers, bands.get(i, ()))) for i in range(first, last + 1)
            )
        if not matched:
            missing.append(w)
    return missing


@lru_cache(maxsize=2)
def model_id():
    from importlib.metadata import version
    from importlib.util import find_spec

    package = find_spec("rapidocr_onnxruntime")
    if not package:
        return "unavailable"
    files = sorted(Path(package.origin).parent.rglob("*.onnx"))
    return fingerprint([version("rapidocr-onnxruntime"), [(p.name, digest(p)) for p in files]])


def recognize(page, run, policy, cache, clip=None, refresh=False):
    if not cache:
        return run(page) if clip is None else run(page, clip)
    base, sha = cache
    key = fingerprint(
        [
            sha,
            page.number,
            hashlib.sha256(page.read_contents()).hexdigest(),
            list(page.cropbox),
            page.rotation,
            policy,
            clip,
            2.6,
            2500,
            OCR_VERSION,
            fitz.VersionBind,
            model_id(),
        ]
    )
    path = base / (key + ".json")
    if not refresh:
        try:
            hit = read(path)
            if hit and hit["key"] == key and hit["hash"] == fingerprint(hit["rows"]):
                return hit["rows"]
        except (ValueError, KeyError, TypeError, OSError):
            pass
    rows = run(page) if clip is None else run(page, clip)
    if rows:
        try:
            save(path, dict(key=key, hash=fingerprint(rows), rows=rows))
        except OSError:
            pass
    return rows
