"""Recover reviewed Type 1 glyphs only within the verified document.

An exact document, embedded CFF and Encoding, trace position and local script
geometry must agree. A different PDF remains untouched. Only private rawdicts
are modified, never the file.
"""

import re
from collections import Counter, defaultdict
from hashlib import sha256

DOC = "13b63d1699f72b6db7a432bd9547ed084f68727876e6ecdacc804161af6b8f57"
FONT = "792421658f1169cd31ff05d56185ffbe9828eacd0316cf90114c070b6a6b8d36"
NAME = "AdvP49C2A1"
MAP = {1: (".0135", "⁺"), 3: (".0133", "("), 4: (".0134", ")")}


def valid_font(page):
    doc = page.parent
    matches = {(r[0], r[1], r[2]) for r in page.get_fonts() if r[3].split("+")[-1] == NAME}
    if len(matches) != 1:
        return False
    xref, ext, kind = matches.pop()
    if (kind, ext) != ("Type1", "cff") or not xref:
        return False
    if doc.xref_get_key(xref, "ToUnicode")[0] != "null":
        return False
    k, ref = doc.xref_get_key(xref, "Encoding")
    if k != "xref" or not re.fullmatch(r"\d+ 0 R", ref):
        return False
    tag, differences = doc.xref_get_key(int(ref.split()[0]), "Differences")
    if tag != "array" or not re.fullmatch(r"\[\s*1\s*/\.0135\s+3\s*/\.0133\s*/\.0134\s*\]", differences):
        return False
    return sha256(doc.extract_font(xref)[3]).hexdigest() == FONT


def positions(raw):
    for b in raw["blocks"]:
        for line in b.get("lines", []):
            row = [(s, c) for s in line["spans"] for c in s["chars"]]
            for j, (s, c) in enumerate(row):
                if s["font"] == NAME:
                    yield (tuple(c["origin"]), tuple(c["bbox"])), row, j, line["dir"]


def raised(row, j, direction):
    # Match printed ion charges, allowing the 90-degree rotated table.
    before = "".join(c["c"] for s, c in row[:j])
    if j < 1 or not re.search(r"(?:Fe[23]|Ti4|Na)$", before):
        return False
    dx, dy = direction
    offset = 2 if before[-1].isdigit() else 1
    if j < offset:
        return False
    source, letter = row[j - offset]
    size = source["size"]
    if size <= 0:
        return False
    s, c = row[j]
    a, b = c["origin"]
    x, y = letter["origin"]
    displacement = ((a - x) * dy - (b - y) * dx) / size
    return 0.70 <= s["size"] / size <= 0.80 and 0.35 <= displacement <= 0.48


def apply_review(page, raw, doc_hash, counts):
    if doc_hash != DOC:
        return 0
    import pymupdf as fitz

    from .analysis import FLAGS

    if not valid_font(page):
        return 0
    codes = page.get_text("rawdict", flags=FLAGS | fitz.TEXT_USE_CID_FOR_UNKNOWN_UNICODE)
    at = defaultdict(list)
    for pos, row, j, direction in positions(codes):
        c = row[j][1]["c"]
        if len(c) == 1:
            at[pos].append((ord(c), row, j, direction))
    found = list(positions(raw))
    unique = Counter(pos for pos, *_ in found)
    fixed = 0
    # Two RAWDICT views may differ in their synthetic spaces. Never copy a raw CID string.
    insert_after = {}
    for pos, row, j, direction in found:
        c = row[j][1]
        if c["c"] != "\ufffd" or unique[pos] != 1 or len(at[pos]) != 1:
            continue
        code, original, k, orient = at[pos][0]
        if code not in MAP or orient != direction:
            continue
        glyph, symbol = MAP[code]
        if code == 1:
            if j < 1 or not raised(original, k, orient):
                continue
            # Carry the charge digit with its sign. The legacy script pass skips rotated text.
            s0, prev = row[j - 1]
            if prev["c"] in ("2", "3", "4"):
                if s0["size"] != row[j][0]["size"] or tuple(prev["origin"]) != tuple(
                    original[k - 1][1]["origin"]
                ):
                    continue
                dx, dy = direction
                a, b = c["origin"]
                x, y = prev["origin"]
                if abs((a - x) * dy - (b - y) * dx) > 0.2:
                    continue
                old = prev["c"]
                prev["c"] = old.translate(str.maketrans("234", "²³⁴"))
                prev["script"] = dict(original=old, symbol=prev["c"], position="sup")
        c.update(
            c=symbol,
            font_evidence={
                "font": NAME,
                "code": code,
                "glyph": glyph,
                "symbol": symbol,
                "review": "document-specific-proof",
            },
        )
        if k + 2 < len(original) and j + 1 < len(row):
            possible = original[k + 1][1]
            next_plain, next_cid = row[j + 1][1], original[k + 2][1]
            if (
                possible["c"] == " "
                and possible.get("synthetic")
                and not next_plain["c"].isspace()
                and next_plain["c"] == next_cid["c"]
                and tuple(next_plain["origin"]) == tuple(next_cid["origin"])
                and tuple(next_plain["bbox"]) == tuple(next_cid["bbox"])
            ):
                insert_after[id(c)] = possible.copy()
        counts[str(code)] += 1
        fixed += 1
    if insert_after:
        for block in raw["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    expanded = []
                    for c in span["chars"]:
                        expanded.append(c)
                        if id(c) in insert_after:
                            expanded.append(insert_after[id(c)])
                    span["chars"] = expanded
    return fixed
