"""Keep verified nomenclature when running the compact English–Chinese decoder.

The decoder gets one bounded sentence at a time. A candidate that drops a
marker is never used to guess where the missing data would have belonged.
"""

from __future__ import annotations

import re

from .local_guard import TAG, mask, unmask
from .paper_text import chunks
from .quality import CJK, changes, norm
from .science import sentences

_MARKER = re.compile(r"(?<![A-Za-z])X\s*([1-9]\d{2})(?!\d)", re.I)
_BAD = re.compile(r"<unk>|□|�|(\S{3,25})\1{4,}")
_LABEL = re.compile(r"^(FIGURE|Fig\.|TABLE|Tab\.)\s+(\d+[a-zA-Z]?)\s*[.:]\s*", re.I)


# Put measured ranges and notation next to the item they qualify. This also
# protects glyphs missing from an OPUS SentencePiece vocabulary (e.g. ∥).
_UNITS = r"(?:rel\.\s*%|wt\.\s*%|vol\.\s*%|kV|eV|kHz|mA|nA|μA|s|min|nm|[μµ]m|mg|mL|cm(?:⁻¹|[-−]1)?|mm|km|microns?|m|GPa|MPa|kPa|kbar|[◦°]\s*[CF]|K|Å|%)"
_NUM = r"(?:[~∼≈<>±≤≥−\-]?\d+(?:\.\d+)?(?:\s*[-–−±]\s*\d+(?:\.\d+)?)?)"
_LOCK = re.compile(
    r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+[A-Z][₀-₉0-9]*[gu]?(?:\s*[→↔]\s*[⁰¹²³⁴⁵⁶⁷⁸⁹]*[A-Z][₀-₉0-9]*[gu]?)+"
    r"|\([A-Z][a-z]?(?:,[A-Z][a-z]?)+\)(?:[+→↔][A-Z][a-z]?[₀-₉0-9]*)+"
    r"|(?<![A-Za-z])[A-Z][a-zÀ-ž˘ˇ]*[À-ž˘ˇ][a-zÀ-ž˘ˇ]*(?![A-Za-z])"
    r"|(?<!\w)[A-Za-z]{1,4}\d{0,2}\s*=\s*[A-Za-z₀-₉⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹0-9()+/* ]{1,40}=\s*[0-9.]+[–-][0-9.]+"
    rf"|(?<![A-Za-z0-9]){_NUM}\s*{_UNITS}(?![A-Za-z])"
    r"|(?<![A-Za-z])(?:rel|wt|vol)\.\s*%"
    r"|(?<![A-Za-z0-9])(?:Fig(?:ure)?s?|Tables?|Tab)\.?\s+\d+[ab]?(?![A-Za-z0-9])"
    r"|(?<![A-Za-z0-9])(?:[A-Z]{1,5}\d{1,7}[ab]?|NIR|UV-Vis|GC-MS|IVCT)(?![A-Za-z0-9])"
    r"|\b[A-Za-z][⊥∥][a-zA-Zβαγ]\b"
    r"|(?<!\w)[A-Za-z]{1,3}[₀-₉]+(?!\w)"
    r"|(?<!\w)[∼~]?[α-ωΑ-Ωϵϕϑ][A-Za-z₀-₉0-9]{0,8}(?!\w)"
    r"|\[\d+(?:\s*[,–-]\s*\d+)*\]"
    r"|\((?:[A-Za-z0-9₀-₉⁰¹²³⁴⁵⁶⁷⁸⁹().,+*/= ±~∼°◦−–%-]){3,90}\)"
    r"|[∼⊥∥±×→↔∞₀-₉⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺◦°]+"
)
_PROSE = re.compile(r"[A-Za-z]{4,}|\b(?:and|or|of|in|at|for|the|on|was|to|no)\b", re.I)


# Entire observations win over nested ranges, algebra, and a unit on its own.
# Separate scans are necessary when a parenthesized prose span also contains data.
_MEASUREMENT = re.compile(
    rf"(?<![A-Za-z0-9])(?:[A-Za-z][A-Za-z₀-₉0-9]{{0,5}}\s*[=<>≤≥≈]\s*)?{_NUM}\s*{_UNITS}(?![A-Za-z])"
    rf"|(?<=[A-Za-z])—\s*{_NUM}\s*{_UNITS}(?![A-Za-z])"
    r"|(?<![A-Za-z])(?:rel|wt|vol|at)\.\s*%"
    r"|(?<![A-Za-z])(?:[A-Z][a-z]?[₀-₉0-9]*=?){1,12}[⁰¹²³⁴⁵⁶⁷⁸⁹]*[⁺⁻](?![A-Za-z])"
    r"|(?<![A-Za-z0-9])[IVXL]{1,7}[–—-][IVXL]{1,7}(?![A-Za-z0-9])"
    r"|(?<=, )[A-Z]{2}(?=, USA\b)"
    r"|(?<![A-Za-z0-9])\d{1,3}(?:,\s*\d{1,3})*—(?=[A-Z])"
    r"|(?<![A-Za-z0-9])C[nm]H[0-9₀-₉]*[nm](?:[-+−]\d+)?(?![A-Za-z0-9])"
    r"|(?<![A-Za-z])(?:[A-Z][A-Za-z₀-₉0-9]{0,8}\s*=\s*)?[A-Z][A-Za-z₀-₉0-9]{0,8}/\([A-Za-z₀-₉0-9+−\s]{3,48}\)"
    r"|(?<![A-Za-z])(?:[A-Za-z][⊥∥][a-zA-Zβαγ]|[A-Z][A-Za-z₀-₉0-9]{0,7}\s*[=≤≥]\s*\d+(?:\.\d+)?(?:[–-]\d+(?:\.\d+)?)?)(?![A-Za-z])"
    r"|(?<![A-Za-z0-9])[A-Z]{1,4}-\d+[_-]\d+(?:[_-]\d+)*(?![A-Za-z0-9])"
    r"|\[(?:\d+[,–\- ]*)+\]"
)
_ARCHIVE = re.compile(
    r"(?:互联网档案馆的存[档檔][,，]?\s*)?[(（]?\s*(?:原始内容存档于|存[档檔]日期[：:]?)\s*(?:19|20)\d\d[-/]\d{1,2}[-/]\d{1,2}\s*[）)]?[.。]?"
)


def _remove_fabricated_archive(src, text):
    if "存" not in text or re.search(r"archive|wayback|存档|存檔", src, re.I):
        return text

    def verified(match):
        year = re.search(r"(?:19|20)\d\d", match[0])[0]
        return match[0] if year in src else ""

    return _ARCHIVE.sub(verified, text).strip() or text


def _scientific(src, terms):
    # The word "micron" means a length, even next to acquisition times.
    # Keep em-dash separators with the value so they cannot become minus signs.
    extras = [
        (m.start(), m.end(), re.sub(r"(?<=\d)\s*microns?$", " μm", m[0])) for m in _MEASUREMENT.finditer(src)
    ]
    known = {s.casefold() for s, _ in terms}
    # A parenthesized phrase may consume the match in the general _LOCK scan.
    # Scientific initialisms are independent evidence even inside such prose.
    for m in re.finditer(r"\b(?:NIR|FTIR|IVCT|GC-MS|UV-Vis)\b", src):
        if m[0].casefold() not in known:
            extras.append((m.start(), m.end(), m[0]))
    for m in re.finditer(r"\b[A-Z]{2,7}s\b", src):
        if m[0].casefold() not in known:
            extras.append((m.start(), m.end(), m[0]))
    for m in re.finditer(r"\b([A-Z][0-9₀-₉]{1,2})(?: and ([A-Z][0-9₀-₉]{1,2}))? sites?\b", src):
        if m[0].casefold() not in known:
            both = m[2] and re.search(r"\bboth (?:the )?$", src[: m.start()])
            start = both.start() if both else m.start()
            sites = m[1] + ("和" + m[2] if m[2] else "") + "位点"
            extras.append((start, m.end(), sites))
    for m in _LOCK.finditer(src):
        token = m[0]
        if token.casefold() in known and token in {"NIR", "FTIR", "IVCT", "GC-MS", "UV-Vis"}:
            continue
        if token.count("=") > 1 and _PROSE.search(token):
            continue
        if (
            token.startswith("(")
            and "→" not in token
            and "↔" not in token
            and (_PROSE.search(token) or not re.search(r"[\d₀-₉=]", token))
        ):
            continue
        extras.append((m.start(), m.end(), token))
    raw, values = mask(src, terms, spans=extras)
    if not values:
        return raw, values
    # Compact adjacent technical symbols and noun phrases. Keeping '10–20 nm'
    # indivisible is much easier for a small decoder than tracking three IDs.
    groups = []

    def group(m):
        seq = m[0]
        combined = TAG.sub(lambda v: values[int(v[1]) - 1], seq)
        combined = re.sub(r"(?<=[一-龥])\s+(?=[一-龥])", "", combined)
        groups.append(combined)
        return f"[T{len(groups)}]"

    # Preserve comma-separated numbers literally, including the spaces that
    # distinguish a list of peaks from a thousands separator or decimal comma.
    def cluster(m):
        tags = [values[int(i) - 1] for i in TAG.findall(m[0])]
        if len(tags) > 1 and all(re.fullmatch(r"[∼−–~\-+±.,\d ]+", v) for v in tags):
            return group(m)
        return re.sub(r"\[T\d+\](?:[ \t/–−—+*=~-]*\[T\d+\])*", group, m[0])

    packed = re.sub(r"\[T\d+\](?:[ ,\t/–−—+*=~-]*\[T\d+\])*", cluster, raw)
    return packed, groups


def _clauses(source):
    """Choose one balanced clause boundary. Never cut a range, unit or citation."""
    level = 0
    options = []
    for i, c in enumerate(source[:-2]):
        if c in "([":
            level += 1
        elif c in ")]":
            level = max(0, level - 1)
        if level or i < 28 or i > len(source) - 28:
            continue
        if c in ",;:" and source[i + 1].isspace():
            options.append((i + 1, 0))
        elif c == " " and re.match(
            r"(?:which|whereas|although|while|but|and|using|because|compared)\s", source[i + 1 :], re.I
        ):
            options.append((i + 1, 0.16))
    if not options:
        return ()
    pos = min(options, key=lambda s: abs(s[0] / len(source) - 0.5) + s[1])[0]
    return source[:pos].rstrip(), source[pos:].lstrip()


def _nominal(raw, values):
    """Compose only fully matched short nominal phrases, never arbitrary prose."""
    if len(raw) > 190 or not values or not any(CJK.search(word) for word in values):
        return ""
    work = raw.strip().removesuffix(".")
    prefix = ""
    if tail := re.search(r" (?:at|under) \[T(\d+)\]$", work, re.I):
        target = values[int(tail[1]) - 1]
        if target.endswith(("温", "压力", "条件", "环境", "气氛")):
            prefix = tail[0].rsplit(" ", 1)[1] + "下"
            work = work[: tail.start()]
    if match := re.fullmatch(r"(\[T\d+\]) from (\[T\d+\])(?::\s*(\[T\d+\]))?", work, re.I):
        work = match[2] + "产" + match[1] + ("：" + match[3] if match[3] else "")
    if re.search(r"\b(?:of|in|with)\b", work, re.I):
        match = re.fullmatch(r"(.+?) (of|in|with) (?:the )?(.+)", work, re.I)
        if not match:
            return ""
        obj, rel, context = match.groups()
        if rel.lower() == "with":
            work = "含" + context + "的" + obj
        else:
            work = context + ("中的" if rel.lower() == "in" else "的") + obj
    work = re.sub(r"\s+and\s+", "与", work, flags=re.I)
    work = re.sub(r"\s+or\s+", "或", work, flags=re.I)
    if re.sub(r"\[T\d+\]|[与或中的产含：，, /()–-]", "", work):
        return ""
    work = re.sub(r",\s*", "、", work)
    out = unmask(prefix + work, values)
    return out if out and not _BAD.search(out) else ""


def _grouped_title(pair, text, terms):
    """Resolve modifier scope only for full sequences of known noun phrases."""
    if len(text) > 420 or not terms:
        return ""
    # A printed subheading may have its own independent syntactic role.
    first, sep, subtitle = text.rstrip(".").partition(": ")
    if sep and not re.match(r"(?:evidence|data|observations|results) from ", subtitle, re.I):
        return ""
    raw, values = _scientific(first, terms)
    if len(values) < 2 or not any(CJK.search(v) for v in values):
        return ""
    # Only a terminal geographic qualifier following a documented site may
    # be resolved separately. Do not translate unknown formula-like strings.
    location = ""
    place = re.search(r"(?<=\]), ([A-Z][a-z]{3,20}(?: [A-Z][a-z]{3,20})?)$", raw)
    if place and re.search(r"\bfrom\b", raw, re.I):
        location = place[1]
        raw = raw[: place.start()]
    if re.search(r"\b(?:in|from|of)\b", raw, re.I) is None:
        return ""

    def combine(s, depth=0):
        if depth > 4:
            return ""
        s = re.sub(r"^the\s+", "", s.strip(), flags=re.I)
        if relation := re.fullmatch(r"(\[T\d+\]) (in|from|of) (.+)", s, re.I):
            obj, rel, tail = relation.groups()
            where = combine(tail, depth + 1)
            if not where:
                return ""
            if rel.lower() == "from" and not depth:
                return "来自" + where + "的" + obj
            return where + {"of": "的", "from": "中的", "in": "中的"}[rel.lower()] + obj
        if re.fullmatch(r"\[T\d+\](?: (?:and|or) \[T\d+\])*", s, re.I):
            return re.sub(" or ", "或", re.sub(" and ", "与", s, flags=re.I), flags=re.I)
        return ""

    sequence = combine(raw)
    order = sequence.split("中的")
    if len(order) > 2:
        sequence = "中".join(order[:-1]) + "的" + order[-1]
    head = unmask(sequence, values)
    if not head or _BAD.search(head):
        return ""
    if location:
        loc = pair.run(location).strip(" .。")
        if not re.fullmatch("[一-龥]{2,12}", loc):
            return ""
        head = loc + head
    if sep:
        word, tail = re.split(" from ", subtitle, maxsplit=1, flags=re.I)
        suffix, info = _scientific(tail, terms)
        if not re.fullmatch(r"\[T\d+\](?:(?:,\s*|,?\s+and\s+)\[T\d+\])*", suffix, re.I):
            return ""
        names = unmask(re.sub(r",?\s+and\s+", "和", suffix, flags=re.I).replace(", ", "、"), info)
        if not names:
            return ""
        role = {"data": "数据", "evidence": "证据", "observations": "观测", "results": "结果"}[
            word.casefold()
        ]
        head += "：来自" + names + "的" + role
    return head if not changes(text, head) else ""


def _heading(pair, source, terms, title):
    if match := re.fullmatch(r"([A-Z][A-ZÀ-Ž' -]{1,55} AND [A-ZÀ-Ž' -]{2,55}): (.+)", source):
        raw, values = _scientific(match[2], terms)
        label = _nominal(raw, values)
        if label:
            return match[1].replace(" AND ", " 与 ") + "：" + label
    if source.startswith("Citation: "):
        from .references import _parts

        parts = _parts(source)
        if parts:
            prefix, subject, suffix = parts
            body = _grouped_title(pair, subject, terms)
            if body:
                return "引用格式：" + prefix[10:] + body + suffix
    return _grouped_title(pair, source, terms) if title else ""


def _unpack(candidate, values):
    if _BAD.search(candidate) or TAG.search(candidate):
        return ""
    tags = [int(n) - 127 for n in _MARKER.findall(candidate)]
    if sorted(tags) != list(range(1, len(values) + 1)):
        return ""
    wrapped = _MARKER.sub(lambda m: f"[T{int(m[1]) - 127}]", candidate)
    return unmask(wrapped, values)


def _qualified(candidate, values):
    """A figure locator may move with its noun, never swap peers or quantities."""
    if TAG.search(candidate) or _BAD.search(candidate):
        return ""
    ids = [int(n) - 128 for n in _MARKER.findall(candidate)]
    if sorted(ids) != list(range(len(values))):
        return ""
    # Keep independent classes of literals in source order. For example,
    # 'the 630 nm band in Fig. 4' naturally becomes '图 4 中的 630 nm 谱带'.
    sequence = {}
    for i in ids:
        value = values[i]
        groups = set()
        if re.search(r"\b(?:Fig(?:ure)?s?\.?|Tab(?:le)?s?\.?)\s*\d", value, re.I):
            groups.add("figure")
        if re.search(r"[⊥∥]", value):
            groups.add("polarisation")
        if re.fullmatch(r"[A-Z][0-9₀-₉]{1,2}(?:和[A-Z][0-9₀-₉]{1,2})?位点", value):
            groups.add("site")
        elif re.search(r"[⁺⁻₀-₉]", value):
            groups.add("chemical")
        if re.search(r"\d", value) and "figure" not in groups:
            groups.add("number")
        if not groups and not CJK.search(value):
            groups.add("other")
        for kind in groups:
            if sequence.get(kind, -1) >= i:
                return ""
            sequence[kind] = i
    return _MARKER.sub(lambda m: values[int(m[1]) - 128], candidate)


def _clean_markers(text):
    # Compact models often leave a boundary between an identifier and its suffix.
    return re.sub(r"\s+([,.;:%，。；）])", r"\1", text)


def _leading_terms(src, terms):
    """Resolve a parenthesized list only if each noun is explicitly translated."""
    lead = re.match(r"^\(([^()]{10,180})\) (?=[a-z])", src)
    if not lead or " of " not in lead[1]:
        return ""
    raw, values = _scientific(lead[1], terms)
    if not values or any(not re.fullmatch(r"[一-龥·–—\-]{2,40}", v) for v in values):
        return ""
    clauses = raw.split(" and ")
    if not all(re.fullmatch(r"\[T\d+\](?: of (?:the )?\[T\d+\]){1,3}", c) for c in clauses):
        return ""
    grouped = "与".join("的".join(re.split(r" of (?:the )?", c)[::-1]) for c in clauses)
    label = unmask(grouped, values)
    return "（" + label + "）" if label and not changes(lead[1], label) else ""


def _piece(pair, src, terms, title, depth=0):
    # Short geographic names in an ordered legend are proper nouns. Splitting
    # their Roman numeral labels from the prose prevents IX becoming I or Q.
    if not depth and "—" in src and "; " in src:
        heading, sep, legend = src.rstrip(".").partition(": ")
        labels = legend.split("; ")
        if sep and len(labels) >= 3 and all(re.fullmatch(r"[IVXL]{1,7}—[A-Z][a-z]{2,36}", x) for x in labels):
            lead = _piece(pair, heading, terms, title, depth + 1)
            if CJK.search(lead) and not changes(heading, lead):
                names = {k.casefold(): v for k, v in terms if CJK.search(v) and not changes(k, v)}
                items = [x.split("—") for x in labels]
                return (
                    lead.rstrip(".。:：")
                    + "："
                    + "；".join(code + "—" + names.get(name.casefold(), name) for code, name in items)
                )
    if not depth and terms and src.startswith("(") and (lead := _leading_terms(src, terms)):
        tail = src.split(") ", 1)[1]
        rest = _piece(pair, tail, terms, False, depth + 1)
        if CJK.search(rest) and not _BAD.search(rest) and not changes(tail, rest):
            return lead + rest
    masked, values = _scientific(src, terms)
    if not values or len(values) > 48 or _MARKER.search(src):
        plain = pair.run(src)
        if not _BAD.search(plain) or not hasattr(pair, "alternatives"):
            return plain
        return next(
            (
                x
                for x in pair.alternatives(src)
                if CJK.search(x) and not _BAD.search(x) and not changes(src, x)
            ),
            plain,
        )
    if title or re.fullmatch(r"\[T\d+\](?:\s+(?:and|or)\s+\[T\d+\])+\.?", masked, re.I):
        literal = _nominal(masked, values)
        if literal and not title:
            literal = re.sub(r"(?<=含[氮氧硫])的与含", "与含", literal) + ("。" if src.endswith(".") else "")
        if literal and not changes(src, literal):
            return literal
    if not TAG.sub("", masked).strip(" \t\n()[]{}.,:;-–/"):
        direct = unmask(masked, values)
        if direct and (CJK.search(direct) or re.search(r"[0-9₀-₉⁺⁻]", direct)):
            return direct
    # Letter + 3 digits survives SentencePiece normalisation. Exact matching
    # rejects duplicates, reordered measurements and out-of-range IDs.
    hinted = re.sub(r"\s+", " ", TAG.sub(lambda m: f" X{127 + int(m[1])} ", masked)).strip()
    best = ""
    risk = None
    decoded = pair.alternatives(hinted)
    for candidate in decoded:
        line = _unpack(candidate, values)
        if not line or not CJK.search(line) or norm(line) == norm(src):
            continue
        issues = changes(src, line)
        if not issues:
            return line
        if risk is None or len(issues) < risk:
            risk = len(issues)
            best = line
    if best:
        return best  # The normal review gate still marks every outstanding issue.
    # When a figure and a measurement change grammatical order, an intact
    # tagged sentence is safer than decoding unguarded mathematical glyphs.
    for candidate in decoded:
        line = _qualified(candidate, values)
        if line and CJK.search(line) and all(item.endswith("顺序") for item in changes(src, line)):
            return line
        # Chinese can put a crystal site before the corresponding ion. All
        # tags must still occur exactly once. Retain the normal review flag.
        if line and "位点" in line and set(changes(src, line)) == {"晶体符号、上下标或引文"}:
            from .science import anchors

            key = "晶体符号、上下标或引文"
            if sorted(anchors(src)[key]) == sorted(anchors(line)[key]):
                return line
    if depth < 2 and len(src) > 78 and (parts := _clauses(src)):
        pieces = [_piece(pair, part, terms, False, depth + 1).strip() for part in parts]
        if all(pieces) and not any(_BAD.search(p) for p in pieces):
            punct = {";": "；", ":": "："}.get(parts[0][-1], "，")
            return pieces[0].rstrip(".,，。;；:：") + punct + pieces[1]
    if len(values) < 23 and not TAG.search(src):
        for candidate in pair.alternatives(masked):
            if _BAD.search(candidate) or not CJK.search(candidate) or _MARKER.search(candidate):
                continue
            line = unmask(candidate, values)
            if line and not re.search(r"\[T\d|[\]］]{2}", line):
                return line
    return pair.run(src)


_SUPPLEMENT = re.compile(
    r"^(?P<label>(?:Supplementary\s+)?(?:Table|Fig(?:ure)?\.?))\s+(?P<id>S\d{1,3}[a-z]?)\s*[:.]\s+",
    re.I,
)


def _segments(source):
    """Keep each item and its identifier together in a printed table/figure index."""
    for sentence in sentences(source):
        yield from re.split(
            r"(?<=;)\s+(?=(?i:(?:Supplementary\s+)?(?:Table|Fig(?:ure)?\.?)\s+S\d{1,3}[a-z]?\s*[:.]))"
            r"|(?<=;)\s+(?=\d{1,3}(?:,\s*\d{1,3})*—[A-Z])"
            r"|(?<=\.)\s+(?=\([A-Z][a-z]{2,}\s[^()]{8,}\.\))"
            r"|(?<=\.)\s+(?=[a-z]\s+[A-Z][a-z]{2,}\s)",
            sentence,
        )


def _try_data_only(pair, fragment, text):
    """If a dense phrase lost physical data, retry with fewer, indivisible markers."""
    flags = set(changes(fragment, text))
    if not flags.intersection({"数值", "单位", "公式", "数值与单位配对", "未识别词或公式标记"}):
        return text
    # Omit optional lexical hints on this pass. Every quantity and sign still
    # has to come back. Do not trade semantic errors for improved typography.
    masked, values = _scientific(fragment, ())
    if not values or len(values) > 28 or TAG.search(fragment) or _MARKER.search(fragment):
        return text
    hints = re.sub(r"\s+", " ", TAG.sub(lambda v: f" X{127 + int(v[1])} ", masked)).strip()
    for alt in pair.alternatives(hints):
        candidate = _unpack(alt, values) or _qualified(alt, values)
        if not candidate or len(candidate) < 0.65 * len(text) or not CJK.search(candidate):
            continue
        if _ARCHIVE.search(candidate):
            continue
        diff = set(changes(fragment, candidate))
        if diff < flags and not diff.intersection({"数值", "单位", "公式", "数值与单位配对"}):
            return candidate
    return text


def heal_segments(pair, pieces, earlier, terms):
    """Do not run an entire scientific paragraph through an unguarded fallback."""
    if not pieces or "".join(translation for _, translation in pieces).strip() != earlier.strip():
        return ""
    output = []
    for fragment, text in pieces:
        if not _BAD.search(text):
            output.append(text)
            continue
        if not fragment:
            return ""
        retry = pair.recover(fragment, terms).strip()
        if not retry or _BAD.search(retry) or not CJK.search(retry):
            return ""
        if len(retry) < 0.12 * len(fragment) or any(not x.endswith("顺序") for x in changes(fragment, retry)):
            return ""
        if text.endswith(("。", "；", "！", "？")):
            retry = retry.rstrip("。.;；!?？！ ") + text[-1]
        output.append(retry)
    return "".join(output)


def translate(pair, source, terms=(), context="", *, fragments=None):
    if TAG.search(source) or _MARKER.search(source):
        return pair.run(source)
    title = context.startswith(("【标题】", "【文献题名】"))
    standalone = _heading(pair, source, terms, title)
    if standalone and not changes(source, standalone):
        return standalone
    heading = ""
    if label := _LABEL.match(source):
        heading = ("图" if label[1].casefold().startswith("f") else "表") + " " + label[2] + "  "
        source = source[label.end() :]
    # Decoding an isolated URL can trigger unrelated boilerplate.
    if address := re.match(r"^(?:https?:)?//[^\s,;]+[,;]?\s*", source):
        heading += address[0]
        source = source[address.end() :]
    result = []

    def save(text, fragment=""):
        if fragments is not None:
            fragments.append((fragment, text))
        result.append(text)

    save(heading)
    for sentence in _segments(source):
        if sentence.casefold() == "(color online.)":
            save("（在线彩图）")
            continue
        if entry := _SUPPLEMENT.match(sentence):
            label = entry["label"].casefold()
            save(
                ("补充" if label.startswith("supplementary") else "")
                + ("表" if "table" in label else "图")
                + " "
                + entry["id"]
                + "："
            )
            sentence = sentence[entry.end() :]
        for fragment in chunks(sentence, 520):
            text = _clean_markers(_piece(pair, fragment, terms, title).strip())
            text = _remove_fabricated_archive(fragment, text)
            if terms and hasattr(pair, "alternatives") and not _BAD.search(text):
                text = _try_data_only(pair, fragment, text)
            if not text:
                raise ValueError("翻译结果为空")
            if CJK.search(text):
                text = re.sub(
                    r"(?<=[一-龥])[,;:](?=[ 一-龥])", lambda m: {",": "，", ";": "；", ":": "："}[m[0]], text
                )
                if fragment.endswith(";"):
                    text = text.rstrip(".。；; ") + "；"
                if fragment.endswith(".") and not text.endswith(("。", "？", "！", "）")):
                    text = text.rstrip(". ") + "。"
            save(text, fragment)
    return "".join(result)
