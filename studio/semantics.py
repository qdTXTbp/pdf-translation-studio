"""Bind unambiguous printed seams to one translation, retaining each page's geometry."""

import re
from collections import defaultdict

from . import artwork
from .documents import joined
from .science import sentences


def _prose(b, meta):
    if b["kind"] != "text" or artwork.protected(b) or b.get("skip") or b.get("preserve"):
        return False
    if any(b.get(k) for k in ("locked", "confirmed", "source_unverified", "joined_to", "segments", "text")):
        return False
    y = b["rect"][1]
    return (
        0.06 * meta["h"] < y < 0.94 * meta["h"]
        and len(b["src"]) >= 32
        and not re.match(r"^(?:Downloaded from|https?://|DOI:|\*|©|Copyright\b)", b["src"], re.I)
    )


def _seam(a, b, pages):
    if abs(a["size"] - b["size"]) > 0.5:
        return False
    left, right = a["src"].rstrip(), b["src"].lstrip()
    if not re.search(r"[a-zA-Z,⁺⁻\-‐\u00ad]$", left) or not re.match(r"(?:[a-z]|\(Fig[s]?\.)", right):
        return False
    if left.isupper() or (left.endswith("-") and not re.search(r"[a-z]-$", left)):
        return False
    if a["page"] == b["page"]:
        return bool(
            a.get("column")
            and b.get("column") == a["column"] + 1
            and a.get("column_group") == b.get("column_group")
            and a["rect"][3] > b["rect"][1]
        )
    return (
        a["page"] + 1 == b["page"]
        and a["rect"][3] >= 0.78 * pages[a["page"]]["h"]
        and b["rect"][1] < 0.24 * pages[b["page"]]["h"]
        and b.get("column", 0) <= 1
    )


def _part(b):
    return dict(
        block=b["id"],
        page=b["page"],
        rect=b["rect"],
        src=b["src"],
        lines=b.get("lines") or [b["rect"]],
        source_rows=b.get("source_rows", []),
    )


def connect(record):
    pages = record["pages"]
    seq = [b for b in record["blocks"] if _prose(b, pages[b["page"]])]
    owner = None
    for a, b in zip(seq, seq[1:]):
        if not _seam(a, b, pages):
            owner = None
            continue
        head = owner or a
        # Limit to one intact model request on low-memory backends.
        text = joined([head["src"], b["src"]])
        if len(text) > 1040:
            owner = None
            continue
        head.setdefault("segments", [_part(head)]).append(_part(b))
        head["src"] = text
        b.update(
            joined_to=head["id"],
            preserve=True,
            text=b["src"],
            issues=[],
            skip=f"合译见原第 {head['page'] + 1} 页",
        )
        owner = head


def context(record):
    """Only use selected, translatable page text. Context must never supply a missing source."""
    selected = [
        b
        for b in record["blocks"]
        if not b.get("skip")
        and not b.get("source_unverified")
        and not b.get("preserve")
        and not record["pages"][b["page"]].get("skip")
    ]
    caption = defaultdict(list)
    body = []
    for b in selected:
        if b["kind"] == "caption":
            caption[b["page"]].append(b)
        if b["kind"] in ("text", "title") and not b.get("art_label"):
            body.append(b)
    adjacent = {}
    for i, b in enumerate(body):
        hints = []
        for j, label in ((i - 1, "上句"), (i + 1, "下句")):
            if 0 <= j < len(body) and abs(body[j]["page"] - b["page"]) <= 1:
                lines = sentences(body[j]["src"])
                if lines and body[j]["kind"] == "text":
                    piece = lines[-1][-125:] if j < i else lines[0][:125]
                    if piece != b["src"] and not piece.lower().startswith("downloaded from"):
                        hints.append(label + "　" + piece)
        adjacent[b["id"]] = hints
    title = ""
    last = None
    for b in selected:
        if last is not None and b["page"] > last + 1:
            title = ""
        last = b["page"]
        kind = b["kind"]
        hints = []
        if kind == "title":
            title = b["src"][:110]
        if b.get("journal") and b.get("paper_title"):
            hints.append("论文题名，保持完整，不附说明")
        elif title:
            if kind != "title":
                hints.append("章节　" + title)
        if b.get("cell"):
            role = "表格"
            hints = [b.get("context", "")]
        elif b.get("art_label"):
            role = "图表标签"
            if b.get("panel"):
                hints.append(f"图 {b['figure']} · {b['panel']}")
            if field := b.get("art_index"):
                if field.get("row"):
                    hints.append("行键　" + field["row"] + "　表头　" + field["column"])
            if b.get("caption"):
                hints.append(b["caption"][:170])
        elif kind == "references":
            role = "文献题名"
            hints = []
        elif kind == "caption":
            role = "图注"
        elif kind == "title":
            role = "标题"
        else:
            role = "正文"
            hints += adjacent.get(b["id"], [])
            ref = re.search(r"\b(?:Fig(?:ure)?|Table)\.?\s*(\d+)\b", b["src"], re.I)
            if ref:
                for row in caption[last]:
                    num = re.match(r"(?:Fig(?:ure)?|Table)\.?\s*(\d+)\b", row["src"], re.I)
                    if (
                        num
                        and num[1] == ref[1]
                        and num[0].lower().startswith("t") == ref[0].lower().startswith("t")
                    ):
                        hints.append(row["src"][:130])
                        break
        b["context_type"] = role
        b["context"] = ("【" + role + "】\n" + "\n".join(dict.fromkeys(h for h in hints if h)))[:650]
