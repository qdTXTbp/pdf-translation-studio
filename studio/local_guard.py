"""One local-only recovery attempt for lost references or unambiguous terms."""

from __future__ import annotations

import re

from .engines import PROTECTED
from .quality import CJK, changes, is_chemical, norm, review_result

TAG = re.compile(r"[\[［【]\s*T\s*(\d+)\s*[\]］】]", re.I)
LITERAL = re.compile(
    r"\((?:\s*\d+(?:\s*[,;–-]\s*\d+)*\s*)\)"
    r"|(?<!\w)[−+\-±]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+\-]?\d+)?"
    r"(?:\s*(?:%|°[CF]?|Å|μm|mm|cm|mL|kPa|MPa|m/s|g|kg|Hz|V|A)(?![A-Za-z]))?"
)


def mask(src, terms, *, spans=()):
    """Keep terms and symbols intact without allowing the model to invent tags."""
    if TAG.search(src):
        return src, []
    terms = {s.casefold(): t for s, t in terms if len(s) >= 3 and not changes(s, t)}
    choices = sorted(terms, key=len, reverse=True)
    term = (
        re.compile(r"(?<![a-zA-Z])(?:" + "|".join(map(re.escape, choices)) + r")(?![a-zA-Z])", re.I)
        if choices
        else None
    )
    spans = list(spans)
    for m in PROTECTED.finditer(src):
        if m["chemical"] and not is_chemical(m[0]):
            continue
        spans.append((m.start(), m.end(), m[0]))
    spans.extend((m.start(), m.end(), m[0]) for m in LITERAL.finditer(src))
    if term:
        spans.extend((m.start(), m.end(), terms[m[0].casefold()]) for m in term.finditer(src))
    values, parts, end = [], [], 0
    for a, b, replacement in sorted(spans, key=lambda v: (v[0], -v[1])):
        if a < end:
            continue
        values.append(replacement)
        parts.extend((src[end:a], f"[T{len(values)}]"))
        end = b
    return "".join(parts) + src[end:], values


def unmask(raw, values):
    indices = [int(i) for i in TAG.findall(raw)]
    if sorted(indices) != list(range(1, len(values) + 1)):
        return ""
    # "Properties of X" becomes "X 的性质". Allow Chinese terms to move
    # grammatically, while the sequence of scientific literals remains fixed.
    protected = [i for i in indices if not CJK.search(values[i - 1]) or changes(values[i - 1], "")]
    if protected != sorted(protected):
        return ""

    # Small phrase-based decoders occasionally leave "of" between two
    # exact Chinese glossary entries. Only join the two tagged noun phrases.
    def genitive(m):
        left, right = (values[int(g) - 1] for g in m.groups())
        if re.fullmatch(r"[\u3400-\u9fff]{2,}", left) and re.fullmatch(r"[\u3400-\u9fff]{2,}", right):
            return right + "的" + left
        return m[0]

    raw = re.sub(r"\[T(\d+)\]\s+of\s+\[T(\d+)\]", genitive, raw, flags=re.I)
    return TAG.sub(lambda m: values[int(m[1]) - 1], raw)


def recover_unknown(block, engine, lang):
    earlier = block.get("pending") or block.get("text", "")
    pair = getattr(engine, "pair", None)
    if not (pair and hasattr(pair, "recover")) or block.get("confirmed") or block.get("locked"):
        return False
    if not ("<unk>" in earlier or re.search(r"(\S{3,45})\1{5,}", earlier)):
        return False
    engine.calls += 1
    terms = () if block.get("conflicts") else block["terms"]
    try:
        journal = block.get("journal") and lang == "zh"
        if journal:
            from .academic_pair import heal_segments

            fixed = heal_segments(pair, getattr(engine, "local_fragments", ()), earlier, terms)
        else:
            fixed = pair.recover(block["src"], terms).strip()
    except (ValueError, RuntimeError):
        return False
    from .export_policy import usable

    if (
        not usable(block["src"], fixed, lang)
        or norm(fixed) == norm(earlier)
        or re.search(r"(\S{3,45})\1{5,}", fixed)
    ):
        return False
    # The pointer is an estimate. Keep source text and require independent
    # checking even when the associated token is in the selected glossary.
    trial = {**block, "text": ""}
    review_result(trial, fixed, lang, auto_fix=False)
    block.update(
        text=block["src"],
        pending=fixed,
        reason="离线未知词或重复已重试，请对照原文",
        issues=list(dict.fromkeys(["离线重试，词语和符号需核对", *trial["issues"]])),
        retry_reason="离线未知词或重复",
        force_flow=bool(block.get("force_flow")) if journal else True,
    )
    block.setdefault("auto", []).append([earlier, fixed, "离线未知词修复"])
    return True


def repair(block, engine, lang):
    """A rejected retry must not change or discard the first model response."""
    if not (engine.pair or getattr(engine, "server", None)) or block.get("confirmed"):
        return
    mismatch = "术语不一致" in block["issues"] and not block.get("conflicts")
    if not (block.get("pending") or mismatch and (engine.pair or block.get("journal"))):
        return
    if block.get("journal") and not engine.pair and len(block["src"]) > 460:
        # Long prompts with many numbered placeholders often lose the original
        # argument. Prefer a single sentence-aware retry with the raw evidence.
        return
    terms = (
        list(block["terms"])
        if (engine.pair or block.get("journal") and mismatch) and not block.get("conflicts")
        else []
    )
    terms.extend((name, name) for name in block.get("protected_names", []))
    terms.extend(block.get("mineral_terms", []))
    if lang == "zh" and "数值" in block.get("reason", ""):
        # Some decoders convert words to digits. Preserve the source notation
        # by translating the cardinal literally whenever an extra digit appeared.
        words = "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty"
        chinese = "二 三 四 五 六 七 八 九 十 十一 十二 十三 十四 十五 十六 十七 十八 十九 二十"
        for i, (word, han) in enumerate(zip(words.split(), chinese.split()), 2):
            if re.search(rf"\b{word}\b", block["src"], re.I) and re.search(
                rf"(?<!\d){i}(?!\d)", block["pending"]
            ):
                terms.append((word, han))
    masked, values = mask(block["src"], terms)
    if not values or len(values) > 48:
        return
    if not TAG.sub("", masked).strip(" .,;:?!-"):
        candidate = unmask(masked, values)
    else:
        try:
            raw = engine.translate(masked, () if engine.pair else block["terms"], retry=True)
        except ValueError:
            return
        candidate = unmask(raw, values).strip()
        if not candidate and engine.pair and block["src"].isupper() and len(masked) <= 155:
            # Uppercase headings sometimes lose a bracketed tag. Try a second
            # spelling only if the source cannot be mistaken for a marker.
            alternate = re.compile(r"(?<![a-zA-Z0-9])T(\d{3})(?![a-zA-Z0-9])")
            if not alternate.search(masked):
                try:
                    retry = engine.translate(TAG.sub(lambda m: f"T{170 + int(m[1])}", masked))
                except ValueError:
                    return
                if not TAG.search(retry):
                    canonical = alternate.sub(lambda m: f"[T{int(m[1]) - 170}]", retry)
                    candidate = unmask(canonical, values).strip()
    if not candidate or changes(block["src"], candidate) or "<unk>" in candidate:
        return
    previous = block.get("pending") or block["text"]
    runaway = len(previous) > 3 * len(block["src"]) and re.search(r"(\S{3,45})\1{5,}", previous)
    if norm(candidate) == norm(previous) or len(candidate) < 0.55 * len(previous) and not runaway:
        return
    trial = {**block, "text": "", "auto": []}
    review_result(trial, candidate, lang, auto_fix=False)
    if trial.get("pending") or set(trial["issues"]) & {"原样返回", "疑似漏译", "异常文本", "缺少中文"}:
        return
    if not block.get("pending") and "术语不一致" in trial["issues"]:
        return
    trial["auto"] = [*block.get("auto", []), [previous, candidate, "本机保留数值与术语重译"]]
    block.pop("pending", None)
    block.pop("reason", None)
    block.update(trial)
