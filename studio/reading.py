"""Native rich text. No remote resources or source-provided markup."""

import difflib
from html import escape

from .science import sentences


def marked(before, after, accent):
    if max(len(before), len(after)) > 1800:
        return escape(before), escape(after)
    old = []
    new = []
    for tag, i, j, u, v in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        a, b = escape(before[i:j]), escape(after[u:v])
        if tag != "equal":
            a = f'<s style="color:{accent}">{a}</s>' if a else ""
            b = f'<u style="color:{accent}">{b}</u>' if b else ""
        old.append(a)
        new.append(b)
    return "".join(old), "".join(new)


def sheet(blocks, selected, mode, palette):
    sub, brand, ink = palette["sub"], palette["brand"], palette["ink"]
    out = []
    for i, b in enumerate(blocks):
        code = escape(b["id"], quote=True)
        label = (
            "原样保留"
            if b.get("preserve")
            else "人工确认"
            if b.get("confirmed")
            else "待核对"
            if b.get("issues") or b.get("pending")
            else "译文"
        )
        if b["id"] == selected:
            label = "当前段  ·  " + label
        out.append(
            f'<p><a name="p{i}" href="block:{code}" style="color:{brand}"><b>{i + 1:02}　{label}</b></a></p>'
        )
        src = b["src"]
        txt = b.get("text") or ""
        if mode == "changes":
            other = b.get("pending") or txt
            base = txt if b.get("pending") else b.get("initial") or src
            prev = "已存稿" if b.get("pending") else ("初译" if b.get("initial") else "原文")
            cur = "候选" if b.get("pending") else "当前"
            a, t = marked(base, other, brand)
            pairs = [(prev + "　" + a, cur + "　" + (t or "暂无译文"))]
        else:
            s, t = sentences(src), sentences(txt)
            if not txt or txt == src:
                message = (
                    "已保留原文"
                    if b.get("preserve")
                    else "候选尚未确认"
                    if b.get("pending")
                    else "暂无可见译文"
                )
                pairs = [(escape(src), message)]
            elif len(s) == len(t) and s:
                pairs = [(escape(a), escape(z)) for a, z in zip(s, t, strict=True)]
            else:
                pairs = [(escape(src), "整段对照 · " + escape(txt))]
        for original, translation in pairs:
            out.append(
                f'<p style="color:{sub};margin-bottom:4px">{original}</p><p style="color:{ink};margin-top:1px">{translation}</p>'
            )
    return "".join(out) or "<p>本页没有可读段落，可在文献工具中核查来源。</p>"
