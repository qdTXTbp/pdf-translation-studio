"""Choose an output view independently of job state and editorial decisions."""

from __future__ import annotations

import re

from . import artwork
from .quality import copied_sentences, needs_review, norm
from .visibility import language_ok

UNRESOLVED = re.compile(r"<unk>|\[UNK\]|\ufffd", re.I)


def legible_fragment(source, text, target):
    """Keep readable prose in a separate location. A box is never a completed translation."""
    if not text or not UNRESOLVED.search(text):
        return ""
    cleaned = UNRESOLVED.sub("□", text)
    if not usable(source, cleaned, target) or not language_ok(cleaned.replace("□", ""), target):
        return ""
    return cleaned


def usable(source, text, target):
    if not text or not text.strip() or norm(source) == norm(text):
        return False
    if "\ufffd" in text or re.search(r"⟦\s*F\s*\d+\s*⟧|\[T\d+\]|<unk>|\[UNK\]", text):
        return False
    return language_ok(text, target)


def needs_translation(block, target):
    if any(block.get(k) for k in ("confirmed", "locked", "preserve", "skip")) or (
        block.get("source_unverified") and not block.get("unverified_original")
    ):
        return False
    if artwork.locked(block):
        return False
    for field in ("text", "pending"):
        text = block.get(field)
        if usable(block["src"], text, target):
            return bool(
                ("□" in text and "□" not in block["src"]) or copied_sentences(block["src"], text, target)
            )
    return True


def project(record, skip_review, use_candidates):
    """Return new block dictionaries. Never write a pending choice into the database."""
    view = artwork.for_output(record)
    target = view.get("target")
    skipped = skip_review is True
    allow = use_candidates is True
    missing, used, unresolved, translated, details = [], [], [], [], []
    seen = set()
    for b in view["blocks"]:
        key = b["id"]
        if key in seen:
            raise ValueError("段落编号重复。")
        seen.add(key)
        flagged = needs_review(b)
        if flagged:
            unresolved.append(key)
        if b.get("skip") or view["pages"][b["page"]].get("skip"):
            continue
        manual = b.get("confirmed") or b.get("locked")
        if (
            b.get("preserve")
            and not (b.get("source_unverified") or b.get("unsupported_language"))
            and not manual
        ):
            continue
        src = b["src"]
        text = b.get("text") or ""
        trial = b.get("pending") or ""
        if manual and text.strip() and norm(text) == norm(src):
            continue
        accepted = bool(text.strip()) if manual else usable(src, text, target)
        if not accepted and not manual and allow and not b.get("preserve") and usable(src, trial, target):
            b["text"] = trial
            used.append(key)
            accepted = True
        if not manual and not accepted and not b.get("preserve"):
            fragment = legible_fragment(src, text, target)
            if not fragment and allow:
                fragment = legible_fragment(src, trial, target)
                if fragment:
                    used.append(key)
            if fragment:
                b.update(text=fragment, force_flow=True)
                accepted = True
        if accepted:
            # Failed retries may coexist with an older valid result. Retain the
            # failure in the review report, not as a veto on page readback.
            if b.get("error"):
                b["delivery_error"] = b.pop("error")
            translated.append(key)
            if not manual and "□" in b["text"] and "□" not in src:
                b.update(unresolved_word=True, force_flow=True)
                missing.append(key)
                details.append(dict(block=key, page=b["page"] + 1, reason="译文有未识别词，已显示可读部分"))
                if not flagged:
                    unresolved.append(key)
            if not manual and re.search(r"(\S{7,50})\1{3,}", b["text"]):
                b["issues"] = list(dict.fromkeys([*b.get("issues", ()), "译文重复，需核对"]))
                if not flagged and not b.get("unresolved_word"):
                    unresolved.append(key)
            if not manual and not b.get("unresolved_word") and copied_sentences(src, b["text"], target):
                missing.append(key)
                details.append(dict(block=key, page=b["page"] + 1, reason="残留未译句"))
            continue
        if not manual:
            b["text"] = src
        if not flagged:
            unresolved.append(key)
        missing.append(key)
        reason = (
            "语言包不支持此语种"
            if b.get("unsupported_language")
            else "来源文字未核实"
            if b.get("source_unverified")
            else "翻译失败"
            if b.get("error")
            else "候选未采用"
            if trial and not allow
            else "没有可用译文"
            if trial or text
            else "尚未翻译"
        )
        details.append(dict(block=key, page=b["page"] + 1, reason=reason))
    return view, dict(
        review_skipped=skipped,
        use_candidates=allow,
        candidates_used=used,
        missing=missing,
        missing_items=details,
        unresolved=unresolved,
        translated_count=len(translated),
        partial=bool(missing),
        status=(
            "未翻译"
            if missing and not translated
            else "部分已译"
            if missing
            else "机器翻译，未校对"
            if skipped
            else "待校对"
            if unresolved
            else "已完成"
        ),
    )
