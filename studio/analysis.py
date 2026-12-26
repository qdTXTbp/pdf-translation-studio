"""Unrotated page evidence, independent of the paragraph builder and the translator."""

import hashlib
import unicodedata
from dataclasses import asdict, dataclass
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

    def public(self):
        row = asdict(self)
        row.pop("witnesses")
        return row


def analyze(page):
    from .scans import invisible_text

    native = page.get_text("dict", flags=FLAGS)
    lines = [line for group in native["blocks"] for line in group.get("lines", [])]
    text = "".join(s["text"] for line in lines for s in line["spans"])
    unknown = text.count("\ufffd")
    suspect = sum(unicodedata.category(c) in ("Co", "Cc", "Cs") and c not in "\r\n\t" for c in text)
    images = [fitz.Rect(i["bbox"]) for i in page.get_image_info() if i.get("bbox")]
    total = max(1, page.cropbox.get_area())
    hidden = bool(images and lines and invisible_text(page))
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
    if hidden:
        labels.append("隐藏 OCR")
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
        unknown
        or suspect
        or hidden
        or (not text.strip() and "空白" not in labels)
        or (len(text.strip()) < 25 and any(r.get_area() > 0.64 * total for r in images))
    ):
        route = "page"
    elif regions:
        route = "region"
    return PageAnalysis(
        labels,
        route,
        "需复核" if route != "native" or any("竖排" in t for t in labels) else "原生证据",
        len(text.strip()),
        unknown,
        suspect,
        hidden,
        page.rotation,
        regions,
        [list(w[:4]) for w in page.get_text("words", flags=FLAGS) if len(w[4]) >= 3],
        missing,
    )


def uncovered(witnesses, blocks):
    rects = [fitz.Rect(r) for b in blocks for r in b["lines"]]
    missing = []
    for w in witnesses:
        box = fitz.Rect(w)
        if box.is_empty:
            continue
        if sum((r & box).get_area() for r in rects) < 0.45 * box.get_area():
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
