"""Evidence for a reviewer. No inference of unprinted values or semantic scores."""

import re
import unicodedata
from collections import Counter

ENTITY = re.compile(
    r"(?<![A-Za-z])([A-Z](?:[0-9]{1,3})?|[a-zα-ω])\s*(?:的?(?:厚度|压力|温度|长度|浓度|含量|质量|数值|值|宽度|峰位|直径|高度)|(?:thickness|pressure|temperature|length|mass|width)\s+)?(?:=|:|：|为|是|测得|was|is|at|has|gave|yielded|measured|showed)\s*([±+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][-+]?\d+)?)"
)
CRYSTAL = re.compile(
    r"(?<![a-zA-Z])(?:[PIFCRAB](?:[-]?\d+[a-z]?/?[a-z]*|[abcmnd]{2,3}))(?![a-zA-Z])|(?:\(|\[)\s*(?:[-]?[0-9hkluvw]\s*){3,4}[\])]|\[[0-9 ,;\-–]+\]|2θ|Å|[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻₀-₉]+|[<>≤≥≠]"
)
NEG = re.compile(
    r"\b(?:not|never|without|neither|no(?!\.\s*\d)|cannot|absent|lacks?)\b|没有|并非|未(?!来|知)|不(?!同|仅|断|均)|无(?!机|色|定形)|缺乏",
    re.I,
)
DIRECTIONS = [
    r"\b(?:increase[ds]?|increasing|rose|rises?|higher|larger|greater|exceeds?|above)\b|增加|增大|上升|提高|高于|大于|超过|升高",
    r"\b(?:decrease[ds]?|decreasing|fell|lower|smaller|less|below|reduced?)\b|减少|减小|下降|降低|低于|小于|减弱",
]
LANG = {
    "en": "the a an in from with are is this was and as that of for by to on were between",
    "fr": "le la les du des de une un et est dans cette sont avec pour sur par au aux",
    "es": "el la los las un una con en de del se y para por es son estos esta que",
    "de": "und die der das mit von im ist sind eine ein den für bei auf zu aus dem",
    "pt": "uma um os as o em da do das dos ao com para pelo são é nos por",
    "it": "il gli i per una nel del nella da dei delle con la sono che alla della di",
}


def language_risk(text, target):
    if target not in LANG:
        return ""
    words = set(re.findall(r"[^\W\d_]+", text.casefold()))
    counts = {k: len(words.intersection(v.split())) for k, v in LANG.items()}
    winner = max(counts, key=counts.get)
    if counts[winner] >= 3 and counts[winner] - counts[target] >= 3:
        return f"目标语存疑（{winner} 功能词证据）"
    return ""


def sentences(s):
    return [p.strip() for p in re.split(r"(?<=[。！？])|(?<=[.!?])\s+(?=[A-ZÀ-Þ0-9])", s) if p.strip()]


def anchors(s):
    s = unicodedata.normalize("NFC", s).translate(str.maketrans("−（ ）［］", "-( )[]"))
    values = sorted([list(m.groups()) for m in ENTITY.finditer(s)])
    tokens = [re.sub(r"\s+", "", m[0]) for m in CRYSTAL.finditer(s)]
    return {"实体与数值": values, "晶体符号、上下标或引文": tokens}


def risks(src, txt):
    a, b = anchors(src), anchors(txt)
    diff = [k for k in a if a[k] != b[k]]
    if bool(NEG.search(src)) != bool(NEG.search(txt)) and (
        re.search("[一-龥]", txt + src) or src.isascii() and txt.isascii()
    ):
        diff.append("否定关系")

    def directions(s):
        return Counter(i for i, r in enumerate(DIRECTIONS) for _ in re.finditer(r, s, re.I))

    left, right = directions(src), directions(txt)
    if left and right and left.keys() != right.keys():
        diff.append("比较方向")
    return diff
