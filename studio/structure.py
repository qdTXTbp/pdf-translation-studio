"""Page-level, undoable source revisions. Never merge or reuse rows across cells."""

import json
import time
import uuid
from copy import deepcopy

import pymupdf as fitz

from . import documents, store
from .paths import taskdir

KINDS = {
    "text": "正文",
    "title": "标题",
    "caption": "图表题注",
    "figure": "图内标注",
    "formula": "公式",
    "footnote": "脚注",
    "references": "参考文献",
    "cell": "表格单元",
}
PREFIX = "@page:"


def write_page(conn, key, snapshot, rev):
    page = snapshot["page"]
    # Position is local to the ordered block set, not part of the stable block identity.
    ordered = conn.execute("SELECT bid,data FROM blocks WHERE job=? ORDER BY pos", (key,)).fetchall()
    order = []
    inserted = False
    for bid, raw in ordered:
        p = json.loads(raw)["page"]
        if not inserted and p >= page:
            order.extend(b["id"] for b in snapshot["blocks"])
            inserted = True
        if p == page:
            conn.execute("DELETE FROM blocks WHERE job=? AND bid=?", (key, bid))
        else:
            order.append(bid)
    if not inserted:
        order.extend(b["id"] for b in snapshot["blocks"])
    conn.executemany(
        "INSERT INTO blocks VALUES(?,?,?,?,?,?)",
        [(key, b["id"], 0, store.encode(b), *store._flags(b)) for b in snapshot["blocks"]],
    )
    conn.executemany(
        "UPDATE blocks SET pos=? WHERE job=? AND bid=?", [(n, key, k) for n, k in enumerate(order)]
    )
    conn.execute(
        "INSERT OR REPLACE INTO page_versions VALUES(?,?,?)", (key, page, store.encode(snapshot["meta"]))
    )
    stats = conn.execute(
        "SELECT count(*),total(translated),total(flag) FROM blocks WHERE job=?", (key,)
    ).fetchone()
    conn.execute(
        "UPDATE jobs SET revision=?,total=?,done=?,pending=?,state='已修订',message=?,updated=? WHERE id=?",
        (rev, *stats, "原文结构已更新，请核对冲突并继续翻译或试排", time.time(), key),
    )


def reset(block, src, preserve=False):
    src = src.strip()
    if not src:
        raise ValueError("原文不能为空。")
    fresh = {
        k: v
        for k, v in block.items()
        if k
        in (
            "page",
            "lines",
            "rect",
            "ocr",
            "rotated",
            "color",
            "size",
            "rich",
            "kind",
            "column",
            "column_bounds",
            "column_group",
            "inset",
            "bound",
            "cell",
            "backdrop",
            "source_rows",
        )
    }
    fresh.update(
        id=f"p{block['page'] + 1:05}-s{uuid.uuid4().hex[:15]}",
        src=src,
        preserve=preserve,
        text=src if preserve else "",
        issues=[] if preserve else ["正文未译"],
        terms=[],
    )
    return fresh


def revise(
    key,
    page,
    rev,
    action,
    bid=None,
    *,
    src="",
    kind="text",
    preserve=False,
    attempt=None,
    clip=None,
    stop=lambda: False,
):
    job = store.job(key)
    if (
        job["revision"] != rev
        or job["readonly"]
        or (attempt is None and job["state"] in store.BUSY | {"排队"})
    ):
        raise ValueError("任务正在运行或修订已变化，请刷新后重试。")
    rec = store.record(key)
    if not 0 <= page < len(rec["pages"]) or rec["pages"][page].get("skip"):
        raise ValueError("该页不在本次翻译范围。")
    old = dict(page=page, meta=rec["pages"][page], blocks=[b for b in rec["blocks"] if b["page"] == page])
    new = deepcopy(old)
    rows = new["blocks"]
    pos = next((i for i, b in enumerate(rows) if b["id"] == bid), -1)
    if action == "重新识别":
        path = store.ensure_original(key, stop)
        with fitz.open(path) as pdf:
            fresh, meta = documents.extract(
                pdf[page], "always", cache=(taskdir(key) / "ocr", job["sha"]), refresh=True
            )
        if (
            not fresh
            or not any(b.get("ocr") for b in fresh)
            or any("OCR 不可用" in w or "OCR 未识别" in w for w in meta["warnings"])
        ):
            raise ValueError("未识别出可靠文字，原稿保持不变。")
        exact = {(b["src"], tuple(b["rect"]), b["kind"]): b for b in rows}
        rows[:] = [exact.get((b["src"], tuple(b["rect"]), b["kind"]), b) for b in fresh]
        conflicts = [
            {"id": b["id"], "src": b["src"], "text": b["text"], "confirmed": b.get("confirmed", False)}
            for b in old["blocks"]
            if b not in rows and b.get("text") and not b["preserve"]
        ]
        meta["conflicts"] = conflicts
        if conflicts:
            meta["warnings"].append(f"{len(conflicts)} 段原译映射变化，见来源冲突，未套用旧译")
        new["meta"] = meta
    elif action == "框选识别":
        path = store.ensure_original(key, stop)
        with fitz.open(path) as pdf:
            region = fitz.Rect(clip)
            if region.is_empty or not (pdf[page].rect * pdf[page].derotation_matrix).contains(region):
                raise ValueError("请选择页面内的区域。")
            lines = documents._ocr(pdf[page], list(region))
        if not lines:
            raise ValueError("选区未识别出文字。")
        inside = [b for b in rows if region.intersects(fitz.Rect(b["rect"]))]
        if any(not region.contains(fitz.Rect(b["rect"])) for b in inside):
            raise ValueError("选区切断原段落，请完整框选后重试。")
        idx = rows.index(inside[0]) if inside else len(rows)
        rows[:] = [b for b in rows if b not in inside]
        for line in lines:
            rows.insert(
                idx,
                reset(
                    dict(
                        page=page,
                        kind="text",
                        ocr=True,
                        backdrop=True,
                        source_rows=[
                            dict(
                                text=line["src"],
                                rect=line["rect"],
                                confidence=line.get("confidence"),
                                origin="ocr",
                            )
                        ],
                        rect=line["rect"],
                        lines=[line["rect"]],
                        size=line["size"],
                        color=0,
                    ),
                    line["src"],
                ),
            )
            idx += 1
        new["meta"].setdefault("conflicts", []).extend(
            dict(id=b["id"], src=b["src"], text=b["text"]) for b in inside if b["text"] and not b["preserve"]
        )
    elif action == "本页排版":
        if kind not in ("strict", "smart", "inherit"):
            raise ValueError("无效排版策略")
        new["meta"]["policy"] = kind
    else:
        if pos < 0:
            raise ValueError("请先选择当前页中的段落。")
        b = rows[pos]
        if action == "更正原文":
            if kind not in KINDS or bool(b.get("cell")) != (kind == "cell"):
                raise ValueError("请保留原有单元格边界。")
            rows[pos] = reset({**b, "kind": kind}, src, preserve)
        elif action == "反转栏序":
            group = b.get("column_group")
            if not group:
                raise ValueError("当前段落不在多栏区域，请选择正文栏。")
            slots = [i for i, v in enumerate(rows) if v.get("column_group") == group]
            if slots != list(range(slots[0], slots[-1] + 1)):
                raise ValueError("该组已被其他段落隔开，请先逐段调整。")
            order = {}
            for i in slots:
                order.setdefault(rows[i]["column"], []).append(rows[i])
            if len(order) < 2:
                raise ValueError("当前区域不足两栏。")
            rows[slots[0] : slots[-1] + 1] = [item for col in reversed(order.values()) for item in col]
            pos = rows.index(b)
        elif action in ("上移", "下移"):
            end = pos + (-1 if action == "上移" else 1)
            if not 0 <= end < len(rows):
                raise ValueError("已到页边界。")
            rows[pos], rows[end] = rows[end], rows[pos]
        elif action == "合并下段":
            if (
                pos + 1 >= len(rows)
                or b.get("cell")
                or rows[pos + 1].get("cell")
                or b.get("column") != rows[pos + 1].get("column")
                or b.get("column_group") != rows[pos + 1].get("column_group")
            ):
                raise ValueError("仅可合并同栏相邻普通段落。")
            nxt = rows[pos + 1]
            left, right = fitz.Rect(b["rect"]), fitz.Rect(nxt["rect"])
            if (
                right.y0 < left.y0
                or right.y0 - left.y1 > max(5 * max(b["size"], nxt["size"]), new["meta"]["h"] * 0.10)
                or any(fitz.Rect(r).intersects(left | right) for r in new["meta"].get("images", []))
                or right.x1 <= left.x0
                or left.x1 <= right.x0
                or b["kind"] in ("figure", "formula")
                or nxt["kind"] in ("figure", "formula")
            ):
                raise ValueError("两段之间有较大间隔、图形或顺序冲突，请分别编辑。")
            rows.pop(pos + 1)
            b["lines"] += nxt["lines"]
            b["rect"] = documents.combine(b["lines"])
            b["source_rows"] = b.get("source_rows", []) + nxt.get("source_rows", [])
            b["ocr"] = b.get("ocr") or nxt.get("ocr")
            rows[pos] = reset(b, documents.joined([b["src"], nxt["src"]]))
        elif action == "拆分":
            cut = int(src)
            parts = b.get("source_rows", [])
            if b.get("cell") or len(parts) != len(b["lines"]) or not 0 < cut < len(parts):
                raise ValueError("只能按原始文字行拆分多行普通段落。")
            if documents.joined([r["text"] for r in parts]) != b["src"]:
                raise ValueError("本段已有人工原文更正，不能按旧文字行拆分。请先撤销更正或保留整段。")
            pair = []
            for group in (parts[:cut], parts[cut:]):
                rects = [r["rect"] for r in group]
                pair.append(
                    reset(
                        dict(b, lines=rects, rect=documents.combine(rects), source_rows=group),
                        documents.joined([r["text"] for r in group]),
                    )
                )
            rows[pos : pos + 1] = pair
        else:
            raise ValueError("未知来源操作。")
    if stop():
        raise InterruptedError()
    previous = {b["id"]: b for b in old["blocks"]}
    if action in ("框选识别", "重新识别", "合并下段", "拆分", "更正原文"):
        from .pipeline import configure

        draft = {
            "pages": rec["pages"],
            "blocks": deepcopy(rows),
            "protected_names": rec.get("protected_names", []),
        }
        configure(draft, {**job["settings"], "pages": ""})
        for i, b in enumerate(rows):
            if b["id"] not in previous:
                rows[i] = draft["blocks"][i]
    new["meta"]["source_revision"] = rev + 1
    with store.db(True) as c:
        store.check_attempt(c, key, attempt)
        current = c.execute("SELECT revision,state,attempt FROM jobs WHERE id=?", (key,)).fetchone()
        if current[0] != rev or current[2] != job["attempt"] or current[1] == "正在停止" or stop():
            raise InterruptedError()
        write_page(c, key, new, rev + 1)
        c.execute(
            "INSERT INTO edits(job,rev,bid,action,before,after,stamp) VALUES(?,?,?,?,?,?,?)",
            (key, rev + 1, PREFIX + str(page), action, store.encode(old), store.encode(new), time.time()),
        )
    return rows[min(max(pos, 0), len(rows) - 1)]["id"] if rows else None
