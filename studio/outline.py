"""A derived, version-aware view of the stored reading order and its source evidence."""

import re
from collections import defaultdict

from .quality import symbols
from .science import anchors, sentences
from .structure import KINDS

CUES = (
    ("XRD", r"\bXRD\b|X[- ‐]ray (?:powder )?diffraction|2θ|粉末衍射"),
    ("拉曼", r"\bRaman\b|拉曼"),
    ("红外", r"\b(?:FT[- ]?)?IR\b|infrared|红外"),
    ("光谱", r"\bspectr(?:a|um|al)\b|光谱"),
    ("结构图", r"molecular (?:structure|model)|crystal structure|分子结构|晶体结构"),
)


def chapters(record):
    """Use only the source PDF outline. Broken or out-of-range destinations are ignored."""
    titles = defaultdict(list)
    count = len(record["pages"])
    for item in record.get("toc", []):
        if len(item) >= 3 and isinstance(item[2], int) and 1 <= item[2] <= count:
            titles[item[2] - 1].append((max(1, int(item[0])), str(item[1])))
    chain = []
    for i in range(count):
        for level, title in titles[i]:
            chain = chain[: level - 1]
            chain.append(title)
        yield i, tuple(chain)


def label_for(b):
    kind = KINDS.get(b["kind"], "未分类")
    if b.get("cell"):
        table, row, col = b["cell"]
        return f"表 {table} · 第 {row} 行 第 {col} 列" + (" · 跨页表头" if b.get("repeat_header") else "")
    if b["kind"] in ("caption", "figure"):
        cues = [name for name, pattern in CUES if re.search(pattern, b["src"], re.I)]
        if cues:
            return kind + " · " + " / ".join(cues) + " 线索"
    return kind


def regions(rows):
    """Group contiguous rows without moving a heading or crossing a page/table boundary."""
    current = None
    group = []
    for b in rows:
        col = b.get("column", 0)
        if b.get("cell"):
            name = f"表 {b['cell'][0]}"
        elif b["kind"] in ("text", "references", "footnote") and col:
            name = f"第 {col} 栏 · " + KINDS[b["kind"]]
        else:
            name = KINDS.get(b["kind"], "其他区域")
        key = (b["page"], b.get("column_group"), name)
        if current != key:
            if current is not None:
                yield current[-1], group
            current = key
            group = []
        group.append(b)
    if current is not None:
        yield current[-1], group


def evidence(b):
    """Offsets belong to the current source revision. This does not infer target sentence alignment."""
    lines = []
    for row in b.get("source_rows", []):
        label = {"ocr": "OCR", "hidden": "隐藏层", "pdf": "原生"}.get(row.get("origin"), "未知")
        score = row.get("confidence")
        if score is not None:
            label += f" {score:.0%}"
        lines.append((label, row.get("text", ""), row.get("rect", [])))
        for g in row.get("unknown_glyphs", []):
            lines.append(("待核字形", f"{g['font']} · 偏移 {g['offset']}", g["rect"]))
        for g in row.get("font_evidence", []):
            lines.append(
                (
                    "字形还原",
                    f"{g['symbol']} · {g['font']} · 字码 {g['code']} · 偏移 {g['offset']}",
                    g["rect"],
                )
            )
    offset = 0
    parts = []
    for i, text in enumerate(sentences(b["src"]), 1):
        pos = b["src"].index(text, offset)
        offset = pos + len(text)
        guards = {k: v for k, v in {**symbols(text), **anchors(text)}.items() if v}
        parts.append(dict(id=b["id"] + f"/s{i}", start=pos, end=offset, text=text, protected=guards))
    return parts, lines


def populate(container, review, jump):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

    from .ui import button, label

    role = Qt.ItemDataRole.UserRole
    tree = QTreeWidget()
    tree.setColumnCount(2)
    tree.setHeaderLabels(["章节与来源", "原文、保护内容与坐标"])
    tree.setAccessibleName("原件章节、页面、区域、段落和句子定位")
    tree.setColumnWidth(0, 260)
    tree.setUniformRowHeights(True)
    tree.setIndentation(15)
    container.addWidget(
        label(
            "展开原页查看当前修订的段落和原始行证据。图表标签来自原文关键词，需对照原图。双击文字跳回校对。",
            "sub",
            True,
        )
    )
    container.addWidget(tree, 1)

    def add(parent, left, right, location):
        item = QTreeWidgetItem(parent, [left, right])
        item.setData(0, role, location)
        item.setToolTip(1, right.replace("&", "&amp;").replace("<", "&lt;"))
        return item

    root = add(
        tree, review.data.get("title") or review.value["name"], f"修订 {review.value['revision']}", [0, None]
    )
    section = root
    last = ()
    page_items = []
    for i, path in chapters(review.data):
        if path != last:
            section = add(root, " / ".join(path), "原件目录", [i, None]) if path else root
            last = path
        meta = review.data["pages"][i]
        item = add(
            section, f"第 {i + 1} 页", "、".join(meta.get("analysis", {}).get("labels", [])), [i, None]
        )
        item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        page_items.append(item)

    def load(item):
        loc = item.data(0, role)
        if not loc or item.childCount():
            return
        i, k = loc
        if item is page_items[i]:
            for name, blocks in regions([review.blocks[key] for key in review.by_page[i]]):
                region = add(item, name, f"{len(blocks)} 段", [i, blocks[0]["id"]])
                for b in blocks:
                    node = add(region, label_for(b), b["src"], [i, b["id"]])
                    node.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
                    if b["id"] == review.current:
                        region.setExpanded(True)
                        tree.setCurrentItem(node)
            if not item.childCount():
                add(item, "本页无段落", "可在原件上框选识别", [i, None])
        elif k and k in review.blocks:
            b = review.blocks[k]
            parts, lines = evidence(b)
            for n, part in enumerate(parts, 1):
                sentence = add(item, f"句 {n} · {part['start']}–{part['end']}", part["text"], loc)
                for kind, values in part["protected"].items():
                    add(
                        sentence,
                        kind,
                        "   ".join(" = ".join(v) if isinstance(v, list) else v for v in values),
                        loc,
                    )
            if lines:
                detail = add(item, "源行与字形", b["id"], loc)
                for name, text, rect in lines:
                    add(detail, name + "  " + " ".join(str(round(x, 1)) for x in rect), text, loc)

    tree.itemExpanded.connect(load)
    selected = page_items[review.idx]
    root.setExpanded(True)
    selected.parent().setExpanded(True)
    tree.setCurrentItem(selected)
    selected.setExpanded(True)
    tree.scrollToItem(tree.currentItem())

    def open_selected(*_):
        cur = tree.currentItem()
        if cur:
            page, key = cur.data(0, role)
            jump(page, key)

    tree.itemActivated.connect(open_selected)
    container.addWidget(button("定位所选内容", open_selected, "primary"))
