"""Measure text on exported pages separately from model calls or processed blocks."""

from __future__ import annotations

import re
from collections import defaultdict

from .quality import norm
from .scans import prose
from .science import language_risk


def _language_ok(text, target):
    if language_risk(text, target):
        return False
    if target in ("zh", "zh-TW"):
        return bool(re.search(r"[\u3400-\u9fff]", text))
    if target == "ja":
        return bool(re.search(r"[\u3400-\u9fffぁ-ヿ]", text))
    if target == "ko":
        return bool(re.search(r"[가-힣]", text))
    if target in ("en", "fr", "de", "es", "pt", "it"):
        return bool(re.search(r"[a-zA-ZÀ-ɏ]", text))
    if target in ("ru", "ar"):
        return bool(re.search(r"[Ѐ-ӿ]" if target == "ru" else r"[\u0600-\u06ff]", text))
    return True


def _body(block):
    return prose(block["src"]) or block["kind"] == "caption"


def measure(pages, blocks, mapping, errors, target):
    """Count only changed text with a visible target span and successful readback.

    Keep the diagnostics per original page. A running title must not compensate
    for untranslated prose or for a caption on an otherwise graphical page.
    """
    failed = {key for key, _ in errors}
    rows = defaultdict(list)
    annotations = 0
    for key, b in blocks.items():
        p = b["page"]
        if pages[p].get("skip") or b.get("skip") or b.get("confirmed") and b["text"] == b["src"]:
            continue
        if b.get("note_only"):
            annotations += int(any(v["method"] == "note" for v in mapping[key]))
            continue
        suspect = b.get("preserve") and b["kind"] == "figure" and pages[p].get("scan") and prose(b["src"])
        suspended = b.get("source_unverified") and not b.get("confirmed")
        if b.get("preserve") and not suspect and not suspended:
            continue
        methods = {span["method"] for span in mapping[key]}
        if suspended:
            reason = "来源文字未核实，原样保留"
        elif suspect:
            reason = "正文疑似被当作插图"
        elif not b["text"] or b.get("error"):
            reason = "没有译文"
        elif "note" in methods:
            reason = "译文仅在批注中"
        elif norm(b["text"]) == norm(b["src"]) or "source" in methods:
            reason = "候选未采用" if b.get("pending") else "仍是原文"
        elif not _language_ok(b["text"], target):
            reason = "未检出目标语文字"
        elif key in failed:
            reason = "译文回读异常"
        else:
            reason = ""
        rows[p].append((key, reason, _body(b), sum(c.isalpha() for c in b["src"])))

    report = dict(
        expected=0,
        visible=0,
        notes=annotations,
        artwork_notes=annotations,
        pages=[],
        gaps=[],
        low=[],
        details=[],
    )
    for p, meta in enumerate(pages):
        if meta.get("skip"):
            continue
        page = rows[p]
        unreadable = not page and any("OCR" in w for w in meta.get("warnings", []))
        if not page and not unreadable and not meta.get("unmapped"):
            continue
        visible = sum(not v[1] for v in page)
        body = [v for v in page if v[2]]
        count = sum(v[3] for v in body)
        seen = sum(v[3] for v in body if not v[1])
        # Skipping editorial review may permit an export. It cannot turn a
        # completely untranslated page into a successful one.
        if meta.get("unmapped") or unreadable or body and not seen or not visible:
            report["gaps"].append(p + 1)
        elif count and seen < 0.8 * count:
            report["low"].append(p + 1)
        report["expected"] += len(page)
        report["visible"] += visible
        report["notes"] += sum(v[1] == "译文仅在批注中" for v in page)
        report["pages"].append(
            dict(page=p + 1, expected=len(page), visible=visible, body_chars=count, visible_body_chars=seen)
        )
        report["details"].extend(
            dict(page=p + 1, block=k, reason=reason) for k, reason, _, _ in page if reason
        )
    return report


def summary(check):
    if not check:
        return ""
    msg = f"页面可见译文 {check['visible']}/{check['expected']} 段"
    artwork_notes = check.get("artwork_notes", 0)
    if check["notes"] > artwork_notes:
        msg += f" · 另有 {check['notes'] - artwork_notes} 段仅在批注"
    if artwork_notes:
        msg += f" · 图表批注 {artwork_notes} 条"
    for key, hint in (("gaps", "未见有效译文"), ("low", "部分正文未显示译文")):
        if nums := check[key]:
            loc = "、".join(map(str, nums[:6])) + (" 等" if len(nums) > 6 else "")
            msg += f" · 第 {loc} 页{hint}"
    return msg
