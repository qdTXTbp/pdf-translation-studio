"""Separate citation titles from the printed author and publication strings.

Leave the original entry, its links and punctuation in place. Only an extracted
title goes to the translator. If boundaries are uncertain, keep the full entry
available for review instead of discarding it.
"""

import re
from collections import defaultdict

from .documents import combine, joined
from .paths import fingerprint

START = re.compile(r"^(?:references(?: cited)?|bibliography|literature cited|参考文献)\s*:?\s*$", re.I)
END = re.compile(r"^(?:disclaimer|publisher.s note|manuscript received|endnotes|appendix|致谢)\b", re.I)
NUM = re.compile(r"^\s*(?:\[(\d{1,4})\]|(\d{1,4})\.)(?:\s+|$)")
YEAR = re.compile(r"\((?:18|19|20)\d\d[a-z]?\)\s*\.?\s+")
BYLINE = re.compile(r"(?<!\w)(?:[A-ZÀ-Ž]\.){1,5}(?:\s+\(Eds?\.\))?\s+(?!and\b|[;,])")


def printed_doi(suffix):
    """Recognise an explicit printed DOI at the end of a citation, even across lines."""
    match = re.search(
        r"(?<!\S)https://\s*doi\.\s*org/\s*(10\.\s*\d{4,9}/.+?)"
        r"(?:\s+\(in [A-Za-z -]+\))?[.,]?\s*$",
        suffix,
        re.I,
    )
    if not match:
        return ""
    # Only join whitespace following a common wrap separator. Never invent an
    # identifier or incorporate arbitrary following prose into a link.
    value = re.sub(r"(?<=[./-])\s+", "", match[1])
    if (
        not re.fullmatch(r"10\.\d{4,9}/[A-Za-z0-9:;()_./-]{1,180}", value)
        or value.count("(") != value.count(")")
        or "//" in value
        or value.endswith(("/", ".", "-"))
    ):
        return ""
    return "https://doi.org/" + value


_JOURNAL = re.compile(
    r"\s*[A-ZÀ-Ž][^;:?!\d]{1,72}?(?:\s+(?:18|19|20)\d{2}[a-z]?)?,\s*"
    r"\d{1,5}(?:\(\d+\))?,\s*\d{1,7}(?:[–-]\d{1,7})?"
)


def _journal_start(rest):
    match = _JOURNAL.match(rest)
    if not match:
        return False
    # Two complete sentences are not one long journal abbreviation.
    head, separator, _ = match[0].partition(". ")
    return not (separator and re.search(r"\b[a-zà-ž][a-zà-ž-]{4,}\b", head))


def _title_end(tail, pos):
    """Include a subtitle only when a separate journal/volume boundary is visible."""
    if tail[pos : pos + 1] != ".":
        return pos
    rest = tail[pos + 1 :]
    if _journal_start(rest) or re.match(r"\s*(?:In\b|https?://|Ph\.D\.|Vol\.|Ed[s.]|Proceedings\b)", rest):
        return pos
    for end in re.finditer(r"\.(?=\s+[A-ZÀ-Ž])", rest[:260]):
        if not _journal_start(rest[end.end() :]):
            continue
        clue = rest[: end.start()].strip()
        if not 10 <= len(clue) <= 240 or re.search(r"\b(?:18|19|20)\d{2}\b|https?://|[;:]", clue):
            return pos
        # Lowercase descriptive words distinguish prose from abbreviated journal strings.
        descriptive = re.findall(r"\b[a-zà-ž][a-zà-ž-]{2,}\b", clue)
        numbered = bool(re.match(r"^(?:part\s+)?(?:[IVX]+|\d+)\s*[-–—.]\s*\w{3,}", clue, re.I))
        if (
            numbered
            or len(descriptive) >= 2
            and (len(clue.split()) >= 4 or re.search(r":\s*\d+$", tail[:pos]))
        ):
            return pos + 1 + end.start()
    return pos


def _parts(text):
    number = NUM.match(text)
    year = YEAR.search(text)
    author = BYLINE.search(text)
    collective = re.search(r";\s+et al\.\s+|\bAcademy of Sciences\.\s+", text)
    if year and not number:
        start = year.end()
    elif collective and (not author or collective.start() < author.start()):
        start = collective.end()
    elif author:
        start = author.end()
        extra = re.match(r"et al\.\s+", text[start:], re.I)
        if extra:
            start += extra.end()
    elif number:
        start = number.end()
    else:
        return
    tail = text[start:]
    for stop in re.finditer(r"(?:[.;!?](?=\s+[A-ZÀ-Žˇ(\[]|$)|\s+(?=https?://))", tail):
        lead = tail[: stop.start()]
        if len(lead) < 7 or re.search(r"(?:e\.g|vs|Fig|No|vol)$", lead):
            continue
        if re.search(r"\b[A-Z]$", lead) and not (
            re.search(r"\d\s*(?:K|T|A|V|W|J|F|C|G)$", lead) and _JOURNAL.match(tail[stop.end() :])
        ):
            continue
        end = _title_end(tail, stop.start())
        title = tail[:end].strip()
        if len(title.split()) >= 2 or len(title) > 10:
            return text[:start], title, tail[end:]


def _separate(b):
    rows = b.get("source_rows") or []
    starts = [
        i
        for i, row in enumerate(rows)
        if i
        and (
            re.match(r"^[—–-]{2,}\s*\(\d{4}", row["text"])
            or NUM.match(row["text"])
            and NUM.match(rows[0]["text"])
        )
    ]
    if not starts:
        yield b
        return
    for i, j in zip([0, *starts], [*starts, len(rows)]):
        part = rows[i:j]
        lines = [r["rect"] for r in part]
        yield dict(
            b,
            src=joined(r["text"] for r in part),
            rect=combine(lines),
            lines=lines,
            source_rows=part,
            id=b["id"] + f"-ref{i}",
        )


def _entry(group, ordinal):
    full = joined(b["src"] for b in group)
    pieces = _parts(full)
    if not pieces or any(b.get("source_unverified") for b in group):
        for b in group:
            b["reference_uncertain"] = True
        return group
    prefix, title, suffix = pieces
    rows = [r for b in group for r in b.get("source_rows", [])]
    lines = [r for b in group for r in b["lines"]]
    number = NUM.match(full)
    if number:
        ordinal = int(number[1] or number[2])
    key = group[0]["id"] if len(group) == 1 else group[0]["id"] + "-ref" + fingerprint(lines)[:8]
    item = dict(
        group[0],
        id=key,
        src=title,
        text="",
        preserve=False,
        kind="references",
        rect=combine(lines),
        source_rows=rows,
        lines=lines,
        force_flow=True,
        reference=dict(original=full, prefix=prefix, suffix=suffix, number=ordinal, doi=printed_doi(suffix)),
    )
    return [item]


def prepare(record, selected):
    groups = defaultdict(list)
    for b in record["blocks"]:
        groups[b["page"]].append(b)
    active = numbered = False
    ordinal = 0
    result = []
    for p, blocks in groups.items():
        if p not in selected:
            result.extend(blocks)
            active = numbered = False
            continue
        seq = []
        for b in blocks:
            if b["kind"] == "references" or active and NUM.match(b["src"]):
                seq.extend(_separate(b))
            else:
                seq.append(b)
        # A separate ordinal may follow the wider author line in extraction
        # order. Use baseline and left-of-text evidence before moving it.
        for j in range(1, len(seq)):
            b, prev = seq[j], seq[j - 1]
            if (
                NUM.fullmatch(b["src"])
                and (
                    prev["kind"] == "references"
                    or active
                    and prev["kind"] == "text"
                    and not NUM.match(prev["src"])
                    and BYLINE.search(prev["src"])
                )
                and abs(b["rect"][1] - prev["rect"][1]) < max(4, b["size"] * 0.5)
                and b["rect"][2] <= prev["rect"][0] + 1
            ):
                seq[j - 1], seq[j] = b, prev
        i = 0
        while i < len(seq):
            b = seq[i]
            i += 1
            if START.fullmatch(b["src"]):
                active = True
                numbered = False
                result.append(b)
                continue
            if END.match(b["src"]):
                active = numbered = False
            number = NUM.match(b["src"]) if active else None
            if not number and b["kind"] != "references":
                result.append(b)
                continue
            group = [b]
            if number:
                numbered = True
                while i < len(seq):
                    nxt = seq[i]
                    if (
                        NUM.match(nxt["src"])
                        or END.match(nxt["src"])
                        or nxt["kind"] not in ("references", "text")
                        or nxt.get("cell")
                        or nxt.get("column")
                        and b.get("column")
                        and nxt["column"] != b["column"]
                    ):
                        break
                    group.append(nxt)
                    i += 1
            elif numbered and len(b["src"]) < 8:
                result.append(b)
                continue
            ordinal += 1
            result.extend(_entry(group, ordinal))
    record["blocks"] = result
