"""Resolve a small, auditable subset of missing Type 1 math glyphs.

Use an embedded font's explicit byte -> glyph-name declaration and the CID
at the exact glyph position. Never infer a symbol from sentence context,
execute font code or generalize a raw character code to other fonts.
"""

import re
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf as fitz

from . import reviewed_glyphs
from .analysis import FLAGS
from .paths import digest

_NAMES = {
    "MTMI": {"Delta1": "Δ", "Delta": "Δ", "Sigma1": "Σ", "Sigma": "Σ"},
    "MTMIB": {"Delta1": "Δ", "Delta": "Δ", "Sigma1": "Σ", "Sigma": "Σ"},
    # Only declared MathematicalPi glyph names cross-checked against printed
    # specimens. The same character codes in ordinary fonts mean other things.
    "MathematicalPi-One": {
        "H11349": "≤",
        "H11003": "×",
        "H11006": "±",
        "H11034": "°",
        "H11080": "·",
        "H9004": "Δ",
        "H9008": "Θ",
        "H9251": "α",
        "H9254": "δ",
        "H9278": "ϕ",
        "H9262": "μ",
        "H9267": "ρ",
        "H9273": "χ",
    },
    "MathematicalPi-Three": {"H20881": "√", "H20857": "√"},
    "MTEX": {"summationtext": "∑", "summationdisplay": "∑", "summation": "∑"},
}
_ASSIGN = re.compile(rb"dup\s+([0-9]{1,3})\s+/([A-Za-z0-9._-]{1,64})\s+put\b")


def _declared(name, program):
    if name not in _NAMES:
        return {}
    header = program[:65536].split(b"eexec", 1)[0]
    header = re.sub(rb"%[^\r\n]*", b"", header)
    if header.count(b"/Encoding") != 1:
        return {}
    result = re.search(rb"/Encoding\s+256\s+array\b(.*?)\breadonly\s+def\b", header, re.S)
    if not result:
        return {}
    values = defaultdict(list)
    for code, glyph in _ASSIGN.findall(result[1]):
        values[int(code)].append(glyph.decode("ascii"))
    return {
        k: (names[0], _NAMES[name][names[0]])
        for k, names in values.items()
        if k < 256 and len(names) == 1 and names[0] in _NAMES[name]
    }


def _tables(page, wanted):
    fonts = defaultdict(set)
    for xref, ext, kind, name, *_ in page.get_fonts():
        name = name.rsplit("+", 1)[-1]
        if name in wanted:
            fonts[name].add((xref, kind, ext))
    tables = {}
    for name, refs in fonts.items():
        if len(refs) != 1:
            continue
        xref, kind, ext = next(iter(refs))
        if not xref or kind != "Type1" or ext not in ("pfa", "pfb"):
            continue
        # An explicit encoding can override the embedded font's defaults.
        if any(page.parent.xref_get_key(xref, key)[0] != "null" for key in ("Encoding", "ToUnicode")):
            continue
        table = _declared(name, page.parent.extract_font(xref)[3])
        if table:
            tables[name] = table
    return tables


def _spans(raw):
    return (span for block in raw["blocks"] for line in block.get("lines", []) for span in line["spans"])


def resolve(page, raw):
    """Return evidence on a private rawdict only, leaving the PDF untouched."""
    restored = _declared_resolution(page, raw) or 0
    if not any(
        s["font"] == reviewed_glyphs.NAME and any(c["c"] == "\ufffd" for c in s["chars"]) for s in _spans(raw)
    ):
        return restored
    try:
        doc = page.parent
        if doc.is_dirty or not doc.name or not Path(doc.name).is_file():
            return restored
        # Cache only on the open document, never on a reusable filename or a font name.
        if not hasattr(doc, "_pts_review_sha"):
            doc._pts_review_sha = digest(doc.name)
        restored += reviewed_glyphs.apply_review(page, raw, doc._pts_review_sha, Counter())
    except (AttributeError, ValueError, RuntimeError, TypeError, KeyError, IndexError, OSError):
        pass
    return restored


def _declared_resolution(page, raw):
    suspect = [
        (span["font"], c)
        for span in _spans(raw)
        if span["font"] in _NAMES
        for c in span["chars"]
        if c["c"] == "\ufffd"
    ]
    if not suspect:
        return
    try:
        tables = _tables(page, {font for font, _ in suspect})
        if not tables:
            return
        codes = page.get_text("rawdict", flags=FLAGS | fitz.TEXT_USE_CID_FOR_UNKNOWN_UNICODE)
    except (ValueError, RuntimeError, TypeError, IndexError, OSError):
        return
    at = defaultdict(list)
    for span in _spans(codes):
        name = span["font"]
        if name in tables:
            for c in span["chars"]:
                if len(c["c"]) == 1:
                    at[(name, tuple(c["origin"]), tuple(c["bbox"]))].append(ord(c["c"]))
    restored = 0
    for name, c in suspect:
        codes = at[(name, tuple(c["origin"]), tuple(c["bbox"]))]
        if len(codes) == 1 and codes[0] in tables.get(name, {}):
            glyph, char = tables[name][codes[0]]
            restored += 1
            c.update(c=char, font_evidence=dict(font=name, code=codes[0], glyph=glyph, symbol=char))
    return restored


_SUBSCRIPT = str.maketrans("0123456789+-−=()", "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎")
_SUPERSCRIPT = str.maketrans("0123456789+-−=()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾")


def scripts(line):
    """Restore explicit vertical positioning of small numeric spans.

    A font-size change without a local baseline shift, a gap between cells,
    or an unsupported expression must not invent a new exponent.
    """
    if line.get("wmode") or line.get("dir", (1, 0))[0] < 0.999:
        return
    spans = line["spans"]
    if len(spans) < 2:
        return
    for i, span in enumerate(spans):
        chars = span["chars"]
        text = "".join(c["c"] for c in chars).strip()
        if not text or len(text) > 12 or not re.fullmatch(r"[0-9+\-−=()]+", text):
            continue
        # Only use a real neighbour, never the largest text elsewhere on the line.
        nearby = []
        for step in (-1, 1):
            ix = i + step
            if 0 <= ix < len(spans) and not any(c["c"].strip() for c in spans[ix]["chars"]):
                ix += step
            if not 0 <= ix < len(spans):
                continue
            ref = spans[ix]
            size = ref["size"]
            if not 0.44 * size <= span["size"] <= 0.88 * size or size <= 0:
                continue
            dist = max(span["bbox"][0] - ref["bbox"][2], ref["bbox"][0] - span["bbox"][2])
            if dist > size * 0.32 or dist < -size * 0.35:
                continue
            dy = (span["origin"][1] - ref["origin"][1]) / size
            if -0.67 <= dy <= -0.15 or 0.11 <= dy <= 0.46:
                nearby.append(dy < 0)
        if not nearby or len(set(nearby)) > 1:
            continue
        above = nearby[0]
        for c in chars:
            original = c["c"]
            converted = original.translate(_SUPERSCRIPT if above else _SUBSCRIPT)
            if original != converted:
                c["script"] = dict(original=original, symbol=converted, position="sup" if above else "sub")
                c["c"] = converted
