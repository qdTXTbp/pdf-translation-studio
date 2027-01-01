"""Write both files from one revision, with no engine or network dependencies."""

from __future__ import annotations

import shutil
import unicodedata
import uuid
from collections import defaultdict
from pathlib import Path

import pymupdf as fitz

from .annotations import (
    add_destinations,
    link_printed_dois,
    spread_navigation,
    transfer_toc,
    verify_navigation,
)
from .audit import inspect
from .documents import boxlist
from .export_policy import project
from .paths import digest, save
from .performance import trim_pdf
from .typesetting import place_copy, replace
from .visibility import measure

PAGE_LAYOUTS = {"complete": "完整译文优先", "smart": "同页保真", "strict": "固定原框"}
LAYOUTS = {**PAGE_LAYOUTS, "reading": "历史阅读版"}
DUALS = {"repeat": "左原文 · 右译文", "paragraph": "历史逐段版", "fixed": "历史固定双语版"}


_LIGATURES = str.maketrans({c: unicodedata.normalize("NFKC", c) for c in "ﬀﬁﬂﬃﬄﬅﬆ"})


def _normal(text):
    # PDF extractors expand typographic ligatures. Never use compatibility
    # folding for the whole string: e.g. 10², 10₂ and 102 must stay distinct.
    return "".join(unicodedata.normalize("NFC", text.translate(_LIGATURES)).split())


def _place(page, source, index, x, y):
    src = source[index]
    r = src.rect + (x, y, x, y)
    place_copy(page, r, source, index)
    return fitz.Matrix(1, 0, 0, 1, x, y)


def _spread(src, right, origins, mapping, stop, emit):
    paired = fitz.open()
    left_shifts, right_shifts = [], []
    locations = defaultdict(list)
    by_page = defaultdict(list)
    for key, spans in mapping.items():
        for span in spans:
            by_page[span["page"]].append((key, span))
    for n, i in enumerate(origins):
        if stop():
            raise InterruptedError()
        emit(n, len(origins), "拼合双语页")
        a = src[i].rect
        b = right[n].rect
        h = max(a.height, b.height)
        sheet = paired.new_page(width=a.width + b.width, height=h)
        left_shifts.append(_place(sheet, src, i, 0, (h - a.height) / 2))
        right_shifts.append(_place(sheet, right, n, a.width, (h - b.height) / 2))
        transform = right[n].rotation_matrix * right_shifts[-1]
        for key, span in by_page[n]:
            mapped = dict(span)
            for attr in ("rect", "source_rect", "marker"):
                if attr in span:
                    mapped[attr] = boxlist(fitz.Rect(span[attr]) * transform)
            locations[key].append(mapped)
    for spans in locations.values():
        if len(spans) > 1:
            spans.sort(key=lambda row: row["method"] == "anchor")
    spread_navigation(src, paired, origins, left_shifts, stop)
    spread_navigation(right, paired, range(len(right)), right_shifts, stop)
    transfer_toc(src, paired, origins)
    return paired, dict(locations)


def _check(path, origins, mapping, blocks, stop, emit):
    problems = []
    with fitz.open(path) as pdf:
        if pdf.page_count != len(origins):
            raise ValueError("导出页数校验失败，保留上一版本。")
        pages = defaultdict(list)
        missing = set(blocks) - set(mapping)
        if missing:
            raise ValueError("输出缺少原文段落映射，已停止发布。")
        for key, spans in mapping.items():
            if not spans:
                raise ValueError("发现无输出区域的段落。")
            for span in spans:
                if not 0 <= span["page"] < len(pdf) or origins[span["page"]] != blocks[key]["page"]:
                    raise ValueError("输出页与原页不一致。")
                pages[span["page"]].append((key, span))
        extracted = defaultdict(list)
        for i, page in enumerate(pdf):
            if stop():
                raise InterruptedError()
            emit(i, len(pdf), "回读检查")
            scale = min(0.14, 1800 / max(page.rect.width, page.rect.height, 1))
            page.get_pixmap(matrix=fitz.Matrix(scale, scale), annots=False)
            trim_pdf(fitz, page.number)
            tp = page.get_textpage()
            # Text extraction also returns invisible OCR. Check paint opacity on
            # pages that carry such a layer so it cannot stand in for a translation.
            spans = [
                span
                for group in tp.extractDICT()["blocks"]
                for row in group.get("lines", [])
                for span in row["spans"]
            ]
            visible = None
            if any(span.get("alpha", 255) == 0 for span in spans):
                visible = [fitz.Rect(span["bbox"]) for span in spans if span.get("alpha", 255) > 0]
            for key, span in pages[i]:
                b = blocks[key]
                rect = fitz.Rect(span["rect"])
                if rect.is_empty or not rect.intersects(page.rect * page.derotation_matrix):
                    problems.append([key, "内容超出页边界"])
                if (
                    span["method"] in ("replace", "paragraph", "table", "continuation", "legend")
                    and b["src"] != b["text"]
                    and b["text"]
                ):
                    area = rect + (-1, -3, 1, 4)
                    if visible is not None and not any(rect.intersects(box) for box in visible):
                        problems.append([key, "输出区域仅有不可见文字层"])
                    extracted[key].append(_normal(tp.extractTextbox(area)))
                    if span["method"] == "replace" and not b.get("ocr"):
                        source_text = _normal(b.get("paper_source", b["src"]))
                        if len(source_text) >= 14 and source_text not in _normal(b["text"]):
                            # This area is in sheet coordinates, so the left-hand original
                            # of a bilingual spread cannot trigger a false residual hit.
                            src_box = fitz.Rect(span.get("source_rect", span["rect"]))
                            if source_text in _normal(tp.extractTextbox((src_box | rect) + (-1, -1, 1, 1))):
                                problems.append([key, "译区仍有原文，需核对重影"])
        for key, pieces in extracted.items():
            text = _normal(blocks[key]["text"])
            if text not in "".join(pieces):
                problems.append([key, "译文复制结果需核查"])
    return problems


def _write(doc, path):
    doc.subset_fonts()
    doc.save(path, deflate=True, garbage=3, use_objstms=1)


def render(
    source,
    record,
    folder,
    rev,
    mode="complete",
    dual="repeat",
    emit=lambda *a: None,
    stop=lambda: False,
    *,
    skip_review=False,
    use_candidates=False,
    continuation=False,
    _reflow=(),
):
    """Build in a new directory. The caller publishes the resulting manifest atomically."""
    if mode not in LAYOUTS or dual not in DUALS:
        raise ValueError("不支持的排版方式")
    # A legacy reading edition retains the v2.1.2 page-locked rebuild policy.
    if mode == "reading":
        mode = "smart"
    dual = "repeat"
    from . import artwork, chart_labels

    saved = record
    record, decision = project(record, skip_review, use_candidates)
    compose = None
    if mode in ("smart", "complete") and record.get("journal"):
        from .journal import compose, restore_columns

        restore_columns(record)
    blocks = record["blocks"]
    skipped = decision["review_skipped"]
    incomplete = decision["unresolved"]
    dest = Path(folder)
    dest.mkdir(exist_ok=True, parents=True)
    token = uuid.uuid4().hex
    tmp = dest / (".writing-" + token)
    final = dest / f"r{rev:05}-{mode}-{dual}-{token[:8]}"
    tmp.mkdir()
    docs = []
    try:
        src = fitz.open(source)
        fixed = fitz.open(source)
        docs.extend((src, fixed))
        if len(src) != len(record["pages"]):
            raise ValueError("原件页数变化，请重新导入。")
        groups = defaultdict(list)
        index = {}
        for b in blocks:
            if b["id"] in index:
                raise ValueError("段落编号重复。")
            index[b["id"]] = b
            if b["id"] in _reflow:
                b["force_flow"] = True
            groups[b["page"]].append(b)
        pages = []
        from .typesetting import supported

        for i, info in enumerate(record["pages"]):
            text = [b for b in groups[i] if b.get("text") and b["src"] != b["text"]]
            for b in text:
                if not supported(b["text"]):
                    b["unrenderable"] = b["text"]
                    b["text"] = b["src"]
                    info = dict(
                        info,
                        warnings=[*info.get("warnings", ()), "该段字体或文字方向暂不支持，译文已列入清单"],
                    )
            pages.append(info)
        fixed_map = {}
        origins = list(range(len(src)))
        for i, page in enumerate(fixed):
            trim_pdf(fitz, i)
            if stop():
                raise InterruptedError()
            emit(i, len(src), "原版试排")
            policy = pages[i].get("policy", "inherit")
            if compose is not None:
                laid_out = compose(page, groups[i], pages[i])
                if laid_out is not None:
                    fixed_map.update(laid_out)
                    continue
            spots = replace(
                page,
                groups[i],
                dict(pages[i], readable=False),
                mode == "strict" if policy == "inherit" else policy == "strict",
            )
            chart_labels.fit_remaining(page, groups[i], spots)
            fixed_map.update(spots)
        mono, mono_pages, mono_map = fixed, origins, fixed_map
        if mode == "complete" and any(s["method"] == "overflow" for rows in fixed_map.values() for s in rows):
            from .continuations import paginate

            origins, mono_map = paginate(src, fixed, fixed_map, groups, pages, stop, emit)
            mono_pages = origins
        extra = len(mono) - len(src)
        add_destinations(mono, mono_map, index)
        both, dual_map = _spread(src, mono, origins, mono_map, stop, emit)
        dual_pages = origins
        docs.append(both)
        if len(mono) != len(both) or list(dict.fromkeys(origins)) != list(range(len(src))):
            raise ValueError("原页与译页数量不一致。")
        warnings = [
            dict(page=b["page"], block=b["id"], reason=b["recheck_warning"])
            for b in blocks
            if b.get("recheck_warning")
        ]
        for p, meta in enumerate(pages):
            for text in meta["warnings"]:
                warnings.append({"page": p, "reason": text})
        for key, spans in mono_map.items():
            for span in spans:
                if span["method"] == "overflow":
                    warnings.append(
                        dict(
                            page=index[key]["page"],
                            block=key,
                            reason=span.get("reason") or "完整译文未能放回原页，请在工作台调整",
                        )
                    )
        applied = set(decision["candidates_used"])
        result = dict(
            protected_art=sum(artwork.protected(b) for b in blocks),
            artwork_labels=[b["id"] for b in blocks if b.get("art_label")],
            local_reflow=sorted(_reflow),
            continuation=bool(extra),
            continuation_pages=extra,
            continued_blocks=[
                k for k, spans in mono_map.items() if any(s["method"] == "continuation" for s in spans)
            ],
            page_locked=not extra,
            overflow_blocks=[
                key for key, spans in mono_map.items() if any(t["method"] == "overflow" for t in spans)
            ],
            revision=rev,
            mode=mode,
            dual_mode=dual,
            source=digest(source),
            **decision,
            review_items=[
                dict(
                    block=key,
                    page=index[key]["page"] + 1,
                    issues=index[key].get("issues", []),
                    retry_failed=bool(index[key].get("delivery_error") or index[key].get("error")),
                    candidate_used=key in applied,
                )
                for key in incomplete
            ]
            if skipped or applied
            else [],
            warnings=warnings,
            outputs={},
        )
        for num, (name, doc, seq, lookup) in enumerate(
            (("mono", mono, mono_pages, mono_map), ("dual", both, dual_pages, dual_map))
        ):
            if stop():
                raise InterruptedError()
            path = tmp / (name + ".pdf")
            emit(num, 2, "写出单语 PDF" if name == "mono" else "写出双语 PDF")
            trim_pdf(fitz, release=True)
            printed = link_printed_dois(doc, lookup, index)
            _write(doc, path)
            navigation = verify_navigation(src, path, stop, printed)
            if (
                navigation["broken_destinations"]
                or navigation["missing_uris"]
                or navigation["unexpected_uris"]
                or not navigation["toc_ok"]
            ):
                warnings.append(
                    dict(page=0, output=name, reason="书签、页内链接或文献网址与原件不符，请核对")
                )
            issues = _check(path, seq, lookup, index, stop, emit)
            audit = inspect(
                path, src, pages, index, seq, lookup, name == "dual" and dual != "paragraph", stop
            )
            for row in audit:
                for item in row["issues"]:
                    if item["block"] and "墨迹" in item["reason"]:
                        issues.append((item["block"], item["reason"]))
                    else:
                        warnings.append(dict(page=row["page"], output=name, **item))
            for key, msg in issues:
                if any(s["method"] == "continuation" for s in lookup[key]):
                    raise ValueError(
                        f"原第 {index[key]['page'] + 1} 页续排未通过回读检查（{msg}），已保留上一版。"
                    )
                warnings.append(dict(page=index[key]["page"], block=key, reason=msg, output=name))
            check = measure(pages, index, lookup, issues, record.get("target"))
            for key, reason in (
                ("gaps", "未见有效译文，请检查 OCR 或被保留的原文"),
                ("low", "部分正文未显示译文"),
            ):
                for number in check[key]:
                    warnings.append(dict(page=number - 1, reason=reason, output=name))
            result["outputs"][name] = dict(
                file=path.name,
                navigation=navigation,
                audit=audit,
                sha256=digest(path),
                origins=seq,
                locations=lookup,
                coverage=check,
            )
        if not _reflow:
            retry = {
                row["block"]
                for out in result["outputs"].values()
                for row in out["coverage"]["details"]
                if row["reason"] == "译文回读异常"
                and any(s["method"] == "replace" for s in out["locations"][row["block"]])
            }
            if retry:
                emit(0, len(retry), "个别译区回读异常，保留原件并标为待核")
                for doc in reversed(docs):
                    if not doc.is_closed:
                        doc.close()
                return render(
                    source,
                    saved,
                    folder,
                    rev,
                    mode,
                    dual,
                    emit,
                    stop,
                    skip_review=skip_review,
                    use_candidates=use_candidates,
                    continuation=continuation,
                    _reflow=retry,
                )
        result["coverage"] = result["outputs"]["mono"]["coverage"]
        from .inventory import ledger

        result["inventory"] = ledger(result, index, pages, groups)
        unknown = result["inventory"]["unclassified"]
        retained = result["inventory"]["retained_symbols"]
        warnings.extend({**item, "page": item["page"] - 1} for item in [*unknown, *retained])
        if unknown or any(item["coverage"]["details"] for item in result["outputs"].values()):
            result["partial"] = True
            result["status"] = "部分已译" if decision["translated_count"] else "未翻译"
        result["coverage_alert"] = any(
            item["coverage"]["gaps"] or item["coverage"]["low"] for item in result["outputs"].values()
        )
        result["draft"] = bool(
            result["partial"]
            or retained
            or any(row["issues"] for out in result["outputs"].values() for row in out["audit"])
            or result["coverage_alert"]
            or (not skipped and (incomplete or warnings))
        )
        if stop():
            raise InterruptedError()
        save(tmp / "manifest.json", result)
        tmp.rename(final)
        return final, result
    finally:
        for doc in reversed(docs):
            if not doc.is_closed:
                doc.close()
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
