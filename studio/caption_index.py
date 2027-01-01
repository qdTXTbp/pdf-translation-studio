"""Preserve the identity of every numbered item in analytical captions."""

from __future__ import annotations

import re
import unicodedata

_ENTRY = re.compile(r"(?<![\w–—-])(\d{1,3})([—–])(?=[a-zA-Zα-ωΑ-Ω]|\d+(?:,\d+)*-)")
_FORMULA = re.compile(r"(.+?)\s+\(([A-Z][A-Za-z₀-₉0-9⁺⁻·]*)\)")


def parse(source, terms):
    """Require an uninterrupted run of complete and unambiguous dictionary entries.

    Numbered items and their associated formula travel together. The model
    translates the explanatory prose. No partial pattern is ever discarded.
    """
    if not terms or "—" not in source and "–" not in source:
        return
    entries = list(_ENTRY.finditer(source))
    if not 4 <= len(entries) <= 150:
        return
    table = {}
    for name, target in terms:
        key = name.casefold()
        if key in table and table[key] != target:
            return
        table[key] = target
    items = []
    start = int(entries[0][1])
    for i, m in enumerate(entries):
        if int(m[1]) != start + i:
            return
        end = entries[i + 1].start() if i + 1 < len(entries) else len(source)
        part = source[m.end() : end].strip()
        if i + 1 < len(entries) and not part.endswith((",", ";")):
            return
        part = part.rstrip(",;.").strip()
        formula = ""
        name = part
        if found := _FORMULA.fullmatch(part):
            name, formula = found.groups()
        dst = table.get(name.casefold())
        if not dst or not re.search("[一-龥]", dst) or len(dst) > 128 or "\n" in dst:
            return
        if re.findall(r"\d+", name) != re.findall(r"\d+", dst):
            return
        items.append(dict(index=m[1], separator=m[2], source=name, target=dst, formula=formula))
    if sum(bool(item["formula"]) for item in items) < 3:
        return
    prefix = source[: entries[0].start()].strip()
    suffix = "；".join(
        item["index"]
        + item["separator"]
        + item["target"]
        + ("（" + item["formula"] + "）" if item["formula"] else "")
        for item in items
    )
    return dict(prose=prefix, items=items, labels=suffix + ("。" if source.rstrip().endswith(".") else ""))


def resolve_spelling(b, settings):
    """Flag a possible missing 'c' in a lactone name only for a matching molecular formula.

    Formula alone cannot identify an isomer. Keep the locant and original spelling
    available for review. A configured translation always has priority.
    """
    if not b.get("journal") or b.get("conflicts") or b.get("preserve") or b.get("text"):
        return
    if settings.get("vocabulary") == "manual" or "chemistry-plus" in settings.get("excluded", ()):
        return
    chain = {
        "octa": (8, "辛"),
        "nona": (9, "壬"),
        "deca": (10, "癸"),
        "undeca": (11, "十一"),
        "dodeca": (12, "十二"),
    }
    for m in re.finditer(r"(([γδ])-([a-z]+)latone)\s+\((C[₀-₉0-9]+H[₀-₉0-9]+O[₂2])\)", b["src"]):
        if m[3] not in chain or any(a.casefold() == m[1].casefold() for a, _ in b["terms"]):
            continue
        n, stem = chain[m[3]]
        if unicodedata.normalize("NFKC", m[4]) != f"C{n}H{2 * n - 2}O2":
            continue
        b["terms"].append([m[1], m[2] + "-" + stem + "内酯"])
        b["spelling_review"] = m[1] + " 疑有拼写缺字，内酯名称待核"


def prepare(b):
    if not b.get("journal") or b.get("conflicts") or b.get("locked") or b.get("confirmed"):
        return
    if data := parse(b["src"], b.get("terms", ())):
        b["numbered_labels"] = data


def check(b, text):
    if not b.get("numbered_labels"):
        return True
    expected = b["numbered_labels"]["labels"]

    def compact(line):
        return re.sub(r"\s+", "", unicodedata.normalize("NFC", line)).translate(
            str.maketrans("();", "（）；")
        )

    return compact(text).endswith(compact(expected))
