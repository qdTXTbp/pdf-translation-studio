"""Measure text on exported pages separately from model calls or processed blocks."""

from __future__ import annotations

import re
from collections import defaultdict

from .inventory import coverage_id
from .quality import copied_sentences, norm
from .scans import prose
from .science import language_risk


def language_ok(text, target):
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
    failed.update(blocks[k]["paper_segment"] for k in tuple(failed) if blocks.get(k, {}).get("paper_segment"))
    rows = defaultdict(list)
    legacy_notes = 0
    for key, b in blocks.items():
        p = b["page"]
        if (
            pages[p].get("skip")
            or b.get("skip")
            or (b.get("confirmed") or b.get("locked"))
            and b["text"] == b["src"]
            and not b.get("unrenderable")
        ):
            continue
        suspect = b.get("preserve") and b["kind"] == "figure" and pages[p].get("scan") and prose(b["src"])
        suspended = b.get("source_unverified") and not b.get("confirmed")
        if b.get("preserve") and not suspect and not suspended and not b.get("unsupported_language"):
            continue
        methods = {span["method"] for span in mapping.get(key, [])}
        if "note" in methods:
            legacy_notes += 1
        if b.get("unrenderable"):
            reason = "文字方向或字体暂不支持，译文保存在清单"
        elif b.get("unresolved_word"):
            reason = "译文有未识别词，已显示可读部分"
        elif b.get("unsupported_language") and not b.get("confirmed"):
            reason = "语言包不支持此语种"
        elif suspended and not b.get("unverified_original"):
            reason = "来源文字未核实，原样保留"
        elif suspect:
            reason = "正文疑似被当作插图"
        elif not b["text"] or b.get("error"):
            reason = "没有译文"
        elif not methods - {"anchor"}:
            reason = "缺少成品位置"
        elif "overflow" in methods:
            reason = "原页未能安全容纳完整译文，已保留原文，请在工作台调整"
        elif (
            not methods.intersection({"replace", "paragraph", "legend", "continuation", "table"})
            and "source" not in methods
        ):
            reason = "未找到可见译文"
        elif norm(b["text"]) == norm(b["src"]) or "source" in methods:
            reason = "候选未采用" if b.get("pending") else "仍是原文"
        elif not language_ok(b["text"], target):
            reason = "未检出目标语文字"
        elif not (b.get("confirmed") or b.get("locked")) and copied_sentences(b["src"], b["text"], target):
            reason = "残留未译句"
        elif key in failed:
            reason = "译文回读异常"
        else:
            reason = ""
        on_page = (
            not reason
            and not methods.intersection({"continuation", "legend"})
            and not any(s.get("continued") and s["method"] != "source_continuation" for s in mapping[key])
        )
        rows[p].append(
            (key, reason, _body(b), sum(c.isalpha() for c in b.get("paper_source", b["src"])), on_page)
        )

    report = dict(
        expected=0,
        visible=0,
        original_visible=0,
        notes=legacy_notes,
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
        # Counting a duplicated extraction twice would inflate the denominator.
        # All distinct children of a split must be present, even across sheets.
        units = defaultdict(lambda: defaultdict(list))
        for row in page:
            block = blocks[row[0]]
            component = (tuple(block.get("rect", ())), block["src"])
            identity = coverage_id(block) if block.get("rect") else row[0]
            units[identity][component].append(row)
        visible = sum(all(any(not v[1] for v in piece) for piece in unit.values()) for unit in units.values())
        body = [v for v in page if v[2]]
        count = sum(v[3] for v in body)
        seen = sum(v[3] for v in body if not v[1])
        # Skipping editorial review may permit an export. It cannot turn a
        # completely untranslated page into a successful one.
        if meta.get("unmapped") or unreadable or body and not seen or not visible:
            report["gaps"].append(p + 1)
        elif count and seen < 0.8 * count:
            report["low"].append(p + 1)
        report["expected"] += len(units)
        report["visible"] += visible
        original = sum(all(any(v[4] for v in piece) for piece in unit.values()) for unit in units.values())
        report["original_visible"] += original
        report["pages"].append(
            dict(
                page=p + 1,
                expected=len(units),
                visible=visible,
                original_visible=original,
                body_chars=count,
                visible_body_chars=seen,
            )
        )
        report["details"].extend(
            dict(page=p + 1, block=v[0], reason=v[1])
            for unit in units.values()
            for piece in unit.values()
            if all(r[1] for r in piece)
            for v in piece[:1]
        )
    report["original_rate"] = report["original_visible"] / report["expected"] if report["expected"] else None
    report["full_rate"] = report["visible"] / report["expected"] if report["expected"] else None
    return report


def summary(check):
    if not check:
        return ""
    msg = f"页面可见译文 {check['visible']}/{check['expected']} 段"
    if not check["expected"]:
        msg = "译文可见率不适用"
    elif "original_visible" in check:
        msg += f" · 原页 {check['original_visible']}/{check['expected']}"
    for key, hint in (("gaps", "未见有效译文"), ("low", "部分正文未显示译文")):
        if nums := check[key]:
            loc = "、".join(map(str, nums[:6])) + (" 等" if len(nums) > 6 else "")
            msg += f" · 第 {loc} 页{hint}"
    return msg
