"""Write both files from one revision, with no engine or network dependencies."""

from __future__ import annotations

import shutil
import unicodedata
import uuid
from collections import defaultdict
from pathlib import Path

import pymupdf as fitz

from .annotations import spread_navigation
from .documents import boxlist
from .flow import paginate, transfer_toc
from .paths import digest, save
from .quality import needs_review
from .typesetting import place_copy, replace

LAYOUTS = {"smart": "智能保真", "strict": "严格原版复刻", "reading": "阅读体验优先"}
DUALS = {"repeat": "原页配续页", "paragraph": "逐段双语对照", "fixed": "固定智能保真双语"}


def _normal(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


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
            locations[key].append({**span, "rect": boxlist(fitz.Rect(span["rect"]) * transform)})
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
            page.get_pixmap(matrix=fitz.Matrix(0.14, 0.14), annots=False)
            tp = page.get_textpage()
            notes = [_normal(a.info.get("content", "")) for a in page.annots(types=[fitz.PDF_ANNOT_TEXT])]
            for key, span in pages[i]:
                b = blocks[key]
                rect = fitz.Rect(span["rect"])
                if rect.is_empty or not rect.intersects(page.rect * page.derotation_matrix):
                    problems.append([key, "内容超出页边界"])
                if span["method"] == "note":
                    if _normal(b["text"]) not in notes:
                        problems.append([key, "批注译文未能回读"])
                elif (
                    span["method"] in ("replace", "paragraph", "table")
                    and b["src"] != b["text"]
                    and b["text"]
                ):
                    area = rect + (-1, -3, 1, 4)
                    extracted[key].append(_normal(tp.extractTextbox(area)))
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
    mode="smart",
    dual="repeat",
    emit=lambda *a: None,
    stop=lambda: False,
    *,
    skip_review=False,
    use_candidates=False,
):
    """Build in a new directory. The caller publishes the resulting manifest atomically."""
    if mode not in LAYOUTS or dual not in DUALS:
        raise ValueError("不支持的排版方式")
    if mode != "reading":
        dual = "repeat"
    # Skipping is an edition choice. Never mark blocks confirmed or mutate a
    # stored translation. A failed or missing translation cannot be bypassed.
    incomplete = [b["id"] for b in record["blocks"] if needs_review(b) or not b.get("text")]
    missing = [b["id"] for b in record["blocks"] if b.get("error") or not b.get("text", "").strip()]
    skipped = bool(skip_review and not missing)
    candidate_ids = []
    blocks = []
    for block in record["blocks"]:
        if (
            skipped
            and use_candidates
            and block.get("pending")
            and not block.get("confirmed")
            and not block.get("preserve")
            and block["pending"].strip()
        ):
            block = {**block, "text": block["pending"]}
            candidate_ids.append(block["id"])
        blocks.append(block)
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
            groups[b["page"]].append(b)
        fixed_map = {}
        origins = list(range(len(src)))
        for i, page in enumerate(fixed):
            if stop():
                raise InterruptedError()
            emit(i, len(src), "原版试排")
            fixed_map.update(replace(page, groups[i], record["pages"][i], mode == "strict"))
        mono, mono_pages, mono_map = fixed, origins, fixed_map
        if mode == "reading":
            mono, mono_pages, mono_map = paginate(
                src, fixed, fixed_map, record["pages"], groups, False, stop, emit
            )
            docs.append(mono)
        if dual == "paragraph":
            both, dual_pages, dual_map = paginate(
                src, fixed, fixed_map, record["pages"], groups, True, stop, emit
            )
        else:
            right, dual_pages, right_map = (
                (fixed, origins, fixed_map) if dual == "fixed" else (mono, mono_pages, mono_map)
            )
            both, dual_map = _spread(src, right, dual_pages, right_map, stop, emit)
        docs.append(both)
        warnings = []
        for p, meta in enumerate(record["pages"]):
            for text in meta["warnings"]:
                warnings.append({"page": p, "reason": text})
        for key, spans in fixed_map.items():
            if spans[0]["method"] == "note" and (mode != "reading" or dual == "fixed"):
                warnings.append(
                    dict(page=index[key]["page"], block=key, reason=spans[0]["reason"] + "，译文见批注")
                )
        applied = set(candidate_ids)
        result = dict(
            revision=rev,
            mode=mode,
            dual_mode=dual,
            source=digest(source),
            unresolved=incomplete,
            missing=missing,
            review_skipped=skipped,
            use_candidates=bool(skipped and use_candidates),
            candidates_used=candidate_ids,
            review_items=[
                dict(
                    block=key,
                    page=index[key]["page"] + 1,
                    issues=index[key].get("issues", []),
                    candidate_used=key in applied,
                )
                for key in incomplete
            ]
            if skipped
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
            _write(doc, path)
            issues = _check(path, seq, lookup, index, stop, emit)
            for key, msg in issues:
                warnings.append(dict(page=index[key]["page"], block=key, reason=msg, output=name))
            result["outputs"][name] = dict(file=path.name, sha256=digest(path), origins=seq, locations=lookup)
        result["draft"] = bool(missing or (not skipped and (incomplete or warnings)))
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
