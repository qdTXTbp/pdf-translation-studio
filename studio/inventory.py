"""Anchor exported items to the original document, not to the model's response."""

from .paths import fingerprint


def coverage_id(block):
    """One reported source unit for all the pieces of an editorial split."""
    if block.get("coverage_id"):
        return block["coverage_id"]
    if not block.get("rect"):
        return block.get("id") or fingerprint([block["page"], block["src"]])[:24]
    return fingerprint([block["page"], block.get("lines") or block["rect"], block["src"]])[:24]


def map_revision(old, new, document, action):
    """Relate revisions by geometry. Never transfer a translation by overlap alone."""
    import pymupdf as fitz

    rows = {b["id"]: b for b in old["blocks"]}
    known = {b["id"] for b in new["blocks"] if b["id"] in rows and b["src"] == rows[b["id"]]["src"]}
    previous = [b for b in rows.values() if b["id"] not in known]
    mapping = []
    covered = set()
    for b in new["blocks"]:
        if b["id"] in known:
            continue
        rect = fitz.Rect(b["rect"])
        prior = []
        for original in previous:
            prev = fitz.Rect(original["rect"])
            area = min(rect.get_area(), prev.get_area())
            if not area or (prev & rect).get_area() < 0.55 * area:
                continue
            prior.append(original)
            covered.add(original["id"])
        if not prior:
            continue
        if len(prior) == 1:
            b["coverage_id"] = coverage_id(prior[0])
        b["previous_ids"] = list(
            dict.fromkeys(v for row in prior for v in (*row.get("previous_ids", ()), *anchors(row, document)))
        )
        mapping.append(
            dict(
                block=b["id"],
                previous=[row["id"] for row in prior],
                action=action,
                source_ids=b["previous_ids"],
            )
        )
    new["meta"]["source_aliases"] = [*old["meta"].get("source_aliases", ()), *mapping]
    if action in ("重新识别", "框选识别"):
        gaps = new["meta"].setdefault("unmapped", [])
        for row in previous:
            if row["id"] not in covered and not row.get("skip") and not row.get("preserve"):
                gaps.append(dict(rect=row["rect"], previous=row["id"]))


def anchors(block, document):
    if block.get("segments"):
        return [v for part in block["segments"] for v in anchors(part, document)]
    # An editor split keeps its source_rows, a merge keeps both sets of lines.
    boxes = [r["rect"] for r in block.get("source_rows", ()) if r.get("rect")]
    return [
        fingerprint([document, block["page"], [round(x, 2) for x in box]])[:24]
        for box in (boxes or block.get("lines") or [block["rect"]])
    ]


def unclassified(pages, groups, *, retained=None):
    from .artwork import label_text

    result = []
    for i, meta in enumerate(pages):
        if meta.get("skip"):
            continue

        def add(reason, rect=None, block=None, page=i + 1):
            result.append(dict(page=page, reason=reason, rect=rect, **({"block": block} if block else {})))

        for gap in meta.get("unmapped", []):
            add("原文字行未匹配", gap.get("rect") if isinstance(gap, dict) else gap)
        for gap in meta.get("image_gaps", []):
            add(gap["reason"], gap["rect"])
        for b in groups.get(i, []):
            if b.get("source_unverified") and not b.get("confirmed"):
                add("来源文字未核实", b["rect"], b["id"])
            elif b.get("label_uncertain") and not b.get("confirmed"):
                if (
                    retained is not None
                    and b.get("kind") == "figure"
                    and b.get("legend_only")
                    and b.get("ocr")
                    and b.get("preserve")
                    and b.get("text") == b.get("src")
                    and not label_text(b)
                ):
                    retained.append(
                        dict(
                            page=i + 1,
                            reason="图中数值或符号按原图保留，OCR 读数待核",
                            rect=b["rect"],
                            block=b["id"],
                        )
                    )
                else:
                    add("图内文字识别置信度较低", b["rect"], b["id"])
            elif b.get("reference_uncertain") and not b.get("confirmed"):
                add("参考文献题名边界待核实", b["rect"], b["id"])
        if not groups.get(i) and (meta.get("scan") or meta.get("images") or meta.get("warnings")):
            add("页面没有可核对文字")
        for r in meta.get("images", ()):
            if (r[2] - r[0]) * (r[3] - r[1]) < 0.10 * meta["w"] * meta["h"]:
                continue
            if not any(item["rect"] == r for item in meta.get("image_gaps", [])) and not any(
                r[0] <= (b["rect"][0] + b["rect"][2]) / 2 <= r[2]
                and r[1] <= (b["rect"][1] + b["rect"][3]) / 2 <= r[3]
                for b in groups.get(i, ())
            ):
                add("图像内文字尚未判定", r)
    return result


def ledger(report, blocks, pages, groups):
    """Project both actual readbacks onto the same immutable set of source positions."""
    records = []
    outputs = report["outputs"]
    reasons = {
        name: {d["block"]: d["reason"] for d in out["coverage"]["details"]} for name, out in outputs.items()
    }
    for key, b in blocks.items():
        p = b["page"]
        fixed = b.get("skip") or ("页码范围外" if pages[p].get("skip") else "")
        if (
            not fixed
            and not b.get("unrenderable")
            and (b.get("confirmed") or b.get("locked"))
            and b["src"] == b.get("text")
        ):
            fixed = "明确保留原文"
        if (
            not fixed
            and b.get("preserve")
            and not (b.get("source_unverified") or b.get("unsupported_language"))
        ):
            fixed = b.get("literal_reason") or b.get("risk") or "公式、数据或图形保真"
        entry = dict(
            block=key,
            page=p + 1,
            rect=b["rect"],
            kind=b["kind"],
            source_ids=anchors(b, report["source"]),
            coverage_id=coverage_id(b),
            previous_ids=b.get("previous_ids", []),
            fixed=fixed,
            outputs={},
        )
        if not fixed and b.get("text") and b["text"] != b["src"]:
            entry["translation"] = b["text"]
        if b.get("segments"):
            entry["segments"] = [
                dict(page=s["page"] + 1, rect=s["rect"], block=s["block"]) for s in b["segments"]
            ]
        if b.get("joined_to"):
            entry["joined_to"] = b["joined_to"]
        if b.get("paper_segment"):
            entry["translation_owner"] = b["paper_segment"]
            entry["printed_fragment"] = b["paper_source"]
            if b.get("full_translation"):
                entry["full_translation"] = b["full_translation"]
        if b.get("reference"):
            entry["reference"] = dict(
                number=b["reference"]["number"],
                title=b["src"],
                translation=b.get("text", ""),
                doi=b["reference"].get("doi", ""),
            )
        if b.get("art_index"):
            entry["table_position"] = b["art_index"]
        if b.get("figure"):
            entry.update(figure=b["figure"], panel=b.get("panel", ""))
        if b.get("local_caption"):
            entry["local_caption"] = dict(original=b["src"], translation=b.get("text", ""))
        if b.get("legend_only") and b.get("ocr") and b.get("source_rows"):
            rows = b["source_rows"]
            if len(rows) > 1 or rows[0].get("detail") or rows[0]["text"] != b["src"]:
                entry["label_evidence"] = rows
        if index := b.get("numbered_labels"):
            from . import caption_index

            entry["numbered_labels"] = dict(items=index["items"], matched=caption_index.check(b, b["text"]))
        if b.get("document_term"):
            entry["document_term"] = b["document_term"]
        if b.get("unrenderable"):
            entry["unrenderable"] = b["unrenderable"]
        if b.get("unverified_original"):
            entry["unverified_original"] = b["unverified_original"]
        for name, out in outputs.items():
            spans = out["locations"][key]
            entry["outputs"][name] = dict(
                reason=reasons[name].get(key, ""),
                pages=sorted({s["page"] + 1 for s in spans if s["method"] != "anchor"}),
                methods=list(dict.fromkeys(s["method"] for s in spans)),
            )
        records.append(entry)
    from .figures import evidence

    retained = []
    unknown = unclassified(pages, groups, retained=retained)
    return dict(
        version=3,
        items=records,
        unclassified=unknown,
        retained_symbols=retained,
        source_aliases=[row for page in pages for row in page.get("source_aliases", ())],
        **evidence(pages, blocks),
    )
