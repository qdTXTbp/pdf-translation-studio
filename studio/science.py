"""Evidence for a reviewer. No inference of unprinted values or semantic scores."""

import re
import unicodedata
from collections import Counter

from .crystal import PATTERN, literals

# A sample identifier can be different in a caption and the methods. Do not
# "correct" it by majority voting. Compare each occurrence to its own source.
SAMPLE_ID = re.compile(r"(?<![a-zA-Z0-9])[A-Z]{2,8}(?:[-‐])?\d{2,8}(?:[-‐]?[A-Z]\d?)?(?![a-zA-Z0-9])")

ENTITY = re.compile(
    r"(?<![A-Za-z])([A-Z](?:[0-9]{1,3})?|[a-zα-ω])\s*(?:的?(?:厚度|压力|温度|长度|浓度|含量|质量|数值|值|宽度|峰位|直径|高度)|(?:thickness|pressure|temperature|length|mass|width)\s+)?(?:=|:|：|为|是|测得|was|is|at|has|gave|yielded|measured|showed)\s*([±+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][-+]?\d+)?)"
)
CRYSTAL = re.compile(
    r"(?:\(|\[)\s*(?:[-]?[0-9hkluvw]\s*){3,4}[\])]|\[[0-9 ,;\-–]+\]|2θ|Å|[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻₀-₉]+|[<>≤≥≠]"
)
NEG = re.compile(
    r"\b(?:not(?!\s+only\b)|never|without|neither|no(?!\.\s*(?:\d|of\b|unique\b|reflections?\b))|cannot|absen(?:t|ce)|lack(?:s|ed|ing)?|asymmetr(?:y|ies|ic|ical|ically)|irregular(?:ly|ity|ities)?|invalid|impossible|unchanged|unable|unrelated|disorder(?:ed)?)\b|没有|并非|未(?!来|知)|不(?!同|仅|断|均)|无(?!机|色|定形)|缺乏",
    re.I,
)
DIRECTIONS = [
    r"\b(?:increase[ds]?|increasing|rose|rises?|rising|higher|larger|greater|exceeds?|above|stronger)\b|增加|增大|上升|提高|高于|大于|超过|升高|增强|更高|更大|更强",
    r"\b(?:decrease[ds]?|decreasing|decline[ds]?|declining|fell|falls?|falling|lower|smaller|less|below|reduced?|weaker)\b|减少|减小|下降|降低|低于|小于|减弱|更低|更小|更弱",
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
    # Do not count references to figures or author initials as omitted sentences.
    starts = [0]
    for m in re.finditer(r"[。！？]+|[.!?](?=\s+[A-ZÀ-Þ0-9]|\s*[\u3400-\u9fff])", s):
        if (
            m[0] == "."
            and not re.search(r"[°◦]\s*[CF]$", s[max(0, m.start() - 4) : m.start()])
            and re.search(
                r"(?:\b(?i:figs?|eqs?|refs?|dr|prof|vol|no|vs|et al|e\.g|i\.e)|\b[A-Z])$",
                s[max(0, m.start() - 10) : m.start()],
            )
        ):
            continue
        starts.append(m.end())
    return [s[a:b].strip() for a, b in zip(starts, starts[1:] + [len(s)]) if s[a:b].strip()]


def anchors(s):
    s = unicodedata.normalize("NFC", s).translate(str.maketrans("−（ ）［］", "-( )[]"))
    values = sorted([list(m.groups()) for m in ENTITY.finditer(s)])
    groups = literals(s)
    s = PATTERN.sub(" ", s)
    tokens = [re.sub(r"\s+", "", m[0]) for m in CRYSTAL.finditer(s)]
    sites = re.findall(r"(?<![A-Za-z])([A-Z][\d₀-₉]*)\s*[-‐ ]?\s*(?:sites?\b|位(?:点|置)?)", s)
    return {"实体与数值": values, "空间群或配合物": groups, "晶体符号、上下标或引文": tokens, "晶位": sites}


TERMS = {
    "拉曼": r"(?<![a-z0-9])raman(?![a-z0-9])|拉曼|拉姆[安恩]",
    "X 射线衍射": r"(?<![a-z0-9])(?:xrd|x[\s‐-]?ray\s+diffraction)(?![a-z0-9])|[xＸ][\s‐-]?(?:射线|光)衍射",
    "红外": r"(?<![A-Za-z])(?:infra[- ]?red|(?-i:(?:N|M|F)?IR)|ftir|ft-ir)(?![A-Za-z])|红外",
    "不确定度": r"\buncertaint(?:y|ies)\b|不确定[度性]|不確定[度性]",
}
DIRECTION_ANCHOR = re.compile(
    r"(?<![A-Za-z0-9])([A-Z]\d{0,3}|[α-ω])(?![A-Za-z0-9])\s*(?:(?:was|is|had|became|has|were|are|significantly|slightly)\s+|的|明显|显著|略有|有所|会|已)*"
)


def directed_entities(s):
    found = []
    for match in DIRECTION_ANCHOR.finditer(s):
        for direction, pattern in enumerate(DIRECTIONS):
            if re.match(pattern, s[match.end() :], re.I):
                found.append((match[1], direction))
                break
    return sorted(found)


# Lexical negatives with specific scientific meanings must match their
# counterpart. Counting 'not' alone misses "unstable" -> "stable", and mere
# negative counts cannot detect "anhydrous" becoming "unidentified".
QUALIFIERS = (
    (r"\bunstable\b", r"不稳[定固]"),
    (r"\bdiscontinu(?:ity|ities|ous(?:ly)?)\b", r"不连续[性]?|间断[性]?"),
    (r"\b(?:unidentified|unidentified-phase)\b", r"未(?:被)?(?:鉴定|识别|确定)"),
    (r"\bundeformed\b", r"未(?:发生|经历)?变形|无变形"),
    (r"\bunprocessed\b", r"未(?:经)?处理"),
    (r"\bunaffected\b", r"未受|不受"),
    (r"\binconsistent\b", r"不一致|不相符"),
    (r"\binsufficient(?:ly)?\b", r"不足(?:以)?|不充分"),
    (r"\binseparable\b", r"不可分(?:割|离)?|难以分离"),
    (r"\bopaque\b", r"不透明"),
    (r"\banhydrous\b", r"无水"),
    (r"\bnon[-‐]?fluorescent\b", r"不发(?:荧)?光|无荧光"),
    (r"\bgapless\b", r"无间断|无间隙"),
    (r"\bnegligible\b", r"可(?:以)?忽略(?:不计)?|微不足道"),
)
_QUALIFIER_WORDS = re.compile("|".join(f"({en}|{zh})" for en, zh in QUALIFIERS), re.I)
_EXPLICIT_TREND = re.compile(
    r"\b(?:increas(?:e[ds]?|ing)|decreas(?:e[ds]?|ing)|declin(?:e[ds]?|ing)|rose|fell|stronger|weaker|higher than|lower than|greater than|less than)\b|增加|增大|上升|升高|减少|减小|下降|降低|高于|低于|更强|更弱",
    re.I,
)


def _negations(s):
    if s.strip() == "否":
        return 1
    s = re.sub(r"不[确確]定[度性]|不锈钢|无论|为数不多", "", s)
    # A paired Chinese construction expresses one "neither ... nor".
    s = re.sub(r"既不([^，。；]{1,50})[，,]?也不", r"不\1", s)
    return len(NEG.findall(_QUALIFIER_WORDS.sub(" ", s)))


def _qualifiers(s):
    return Counter(m.lastindex for m in _QUALIFIER_WORDS.finditer(s))


def _urls(s):
    return sorted(u.rstrip(".,);") for u in re.findall(r"https?://[a-zA-Z0-9_./%:\-?=+#&~]+", s, re.I))


# "Loss of A and enhanced B band intensity" can be misread as two
# opposite trends. Preserve the identities, the modifier and the direction.
_SIGNAL = r"[A-Za-zΑ-Ωα-ω][A-Za-zΑ-Ωα-ω0-9₀-₉⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻+/‐–-]{0,19}"
_PAIRED_DROP = re.compile(
    rf"\b(?:depletion|loss|attenuation|reduction|decrease|decline|drop) (?:of|in) "
    rf"(?P<a>{_SIGNAL}(?: {_SIGNAL}){{0,2}}) and enhanced "
    rf"(?P<b>{_SIGNAL}(?: {_SIGNAL}){{0,2}}) (?:peak|band|line|signal) intensit(?:y|ies)\b"
)
_HOT = re.compile(r"\b(?:at (?:higher|elevated|high) temperatures?|(?:upon|on|with) heating)\b", re.I)


def intensity_scope(src, txt):
    """Return None for no match, an empty string for review, or a corroborated repair."""
    if "and enhanced " not in src or "强度" not in txt:
        return None
    pairs = list(_PAIRED_DROP.finditer(src))
    if len(pairs) != 1:
        return None
    pair = pairs[0]
    a, b = pair["a"], pair["b"]
    if a == b or not all(re.search("[A-ZΑ-Ω]", token) for token in (a, b)):
        return None

    def label(token):
        return r"\s+".join(map(re.escape, token.split()))

    pattern = re.compile(
        rf"(?<![a-zA-Z0-9])(?P<head>{label(a)}\s*的?(?:减弱|降低|下降|衰减|耗尽|减少)\s*(?:以及|和|与|及)\s*)"
        rf"(?P<feature>{label(b)}\s*(?:谱带|峰|谱线|信号)(?:的)?强度)(?:的)?(?:增强|升高|增大|上升|提高)"
    )
    found = list(pattern.finditer(txt))
    if not found:
        return None
    if len(found) != 1 or not _HOT.match(src, pair.end() + 1):
        return ""
    if NEG.search(re.split(r"[.;!?]", src[: pair.start()])[-1]) or NEG.search(
        re.split(r"[。；！？]", txt[: found[0].start()])[-1]
    ):
        return ""
    # Only an earlier, unqualified observation about each named signal in
    # the same conditions can resolve the scope. A heading alone cannot.
    evidence = set()
    for clause in re.split(r"[.;!?]", src[: pair.start()]):
        if not _HOT.search(clause):
            continue
        for signal in (a, b):
            name = rf"(?<![A-Za-z0-9]){re.escape(signal)}(?![A-Za-z0-9])"
            if not re.search(name, clause):
                continue
            if NEG.search(clause) or re.search(
                r"\b(?:may|might|could|possibly|whether|if|increase[ds]?|rose|gain(?:ed)?|unchanged)\b",
                clause,
                re.I,
            ):
                return ""
            if re.search(
                rf"(?:{name} (?:features?|bands?|peaks?|lines?|signals?) (?:also )?"
                rf"(?:decrease[ds]?|decline[ds]?|drop(?:s|ped)?) in (?:integral |integrated )?intensity"
                rf"|(?:lose|lost) (?:significant )?{name} (?:feature |band |peak |signal )?intensity)\b",
                clause,
            ):
                evidence.add(signal)
    if evidence != {a, b}:
        return ""
    return pattern.sub(lambda m: m["head"].rstrip() + "增强型 " + m["feature"] + "的降低", txt, count=1)


def relations(src, txt):
    """Only flag a relation supported by lexical evidence on the source side."""
    result = []
    if Counter(SAMPLE_ID.findall(src)) != Counter(SAMPLE_ID.findall(txt)):
        result.append("样品编号")
    if not re.search("[一-龥]", txt) or not re.search("[a-zA-Z]{3}", src):
        return result
    if intensity_scope(src, txt) is not None:
        result.append("并列谱带强度的变化方向")
    limits = (
        (
            r"\b(?:may|might|could|possibly|probably|perhaps|likely|seem[s]?|suggests?|appears? to)\b",
            r"可能|或许|也许|大概|或可|或为|可[能以]?|很有希望|似乎|看来|推测|提示|表明|倾向|不排除|也能",
            "可能性",
        ),
        (
            r"\b(?:no|not|without|never)\b[^.;]{0,145}\b(?:observ\w+|identifi\w+|detect\w+|found|seen|discern\w+|recogniz\w+)\b",
            r"(?:没[有能]?|未|不|无[法]?|难以|不能).{0,22}(?:发现|查明|辨|观察|见|检测|检出|识别|找到|确定|显示|证实)",
            "观察范围",
        ),
        (
            r"\b(?:because|therefore|consequently|thus|due to|result(?:s|ed)? in|led to|caused by)\b",
            r"因|故|由于|为此|所以|导致|引起|归因|使|从而|造成|可见|于是|所致|缘于",
            "因果关系",
        ),
        (
            r"\b(?:except(?:ing)?|apart from|with the exception of)\b",
            r"除|例外|之外|仅|唯[一独]|只有",
            "例外范围",
        ),
    )
    for english, chinese, label in limits:
        test = re.sub(r"\b(?:in|during|by|from|since|until)\s+May\b", "", src) if label == "可能性" else src
        if re.search(english, test, re.I) and not re.search(chinese, txt):
            result.append(label)
    if re.search(r"\b(?:peak|maximum)\b", src, re.I) and re.search(r"\bintegrated intensit", src, re.I):
        if not (re.search(r"峰[值高顶]?|最大", txt) and re.search(r"积分|峰面积", txt)):
            result.append("峰高与积分强度")
    if (
        re.search(r"\b(?:all|each)\b", src, re.I)
        and re.search(r"\b(?:except|exception)\b", src, re.I)
        and re.search(r"\bsignificant", src, re.I)
    ):
        # The exception may qualify significance alone, not the sign of the trend.
        if (
            re.search(r"\b(?:all|each)\b[^.;]{0,105}\b(?:decreas\w+|declin\w+|fell|increas\w+)\b", src, re.I)
            and re.search(r"(?:显著|明显|大幅)", txt)
            and re.search(r"(?:除.{1,20}外|除了.{1,18})[^。；]{0,18}(?:降低|下降|增加|升高|减小)", txt)
            and not re.search(
                r"(?:均|都|全部|所有).{0,12}(?:降低|下降|增加|升高|减小)[，。；]", txt.split("除")[0]
            )
        ):
            result.append("显著性的例外范围")
        if not re.search(r"显著|明显|大幅", txt):
            result.append("显著性")
    return result


def risks(src, txt):
    a, b = anchors(src), anchors(txt)
    diff = [k for k in a if a[k] != b[k]] + relations(src, txt)
    if _negations(src) != _negations(txt) and (
        re.search("[一-龥]", txt + src) or src.isascii() and txt.isascii()
    ):
        diff.append("否定关系")

    if (re.search("[一-龥]", src + txt) or src.isascii() and txt.isascii()) and _qualifiers(
        src
    ) != _qualifiers(txt):
        diff.append("否定关系或限定词")

    def directions(s):
        return Counter(i for i, r in enumerate(DIRECTIONS) for _ in re.finditer(r, s, re.I))

    left, right = directions(src), directions(txt)
    if left.keys() != right.keys() and (
        left
        and right
        or _EXPLICIT_TREND.search(src + txt)
        and (re.search("[一-龥]", src + txt) or src.isascii() and txt.isascii())
    ):
        diff.append("比较方向")
    entities, other = directed_entities(src), directed_entities(txt)
    if entities and other and entities != other:
        diff.append("实体与比较方向")
    if re.search("[一-龥]", src + txt) and re.search("[A-Za-z]{3,}", src + txt):
        missing = [
            term
            for term, pattern in TERMS.items()
            if bool(re.search(pattern, src, re.I)) != bool(re.search(pattern, txt, re.I))
        ]
        if missing:
            diff.append("关键词（" + "、".join(missing) + "）")
    if _urls(src) != _urls(txt):
        diff.append("链接")
    if re.search(r"(?i)<\s*(?:unk|pad|think|eos)\s*>|⟦F\d+⟧|\[UNK\]|\ufffd", txt) and not re.search(
        r"(?i)<\s*(?:unk|pad|think|eos)\s*>|⟦F\d+⟧|\[UNK\]|\ufffd", src
    ):
        diff.append("未知词或残留标记")
    if re.search(
        r"(?:原始内容存档于|互联网档案馆|作为(?:一名|一个)?(?:人工智能|语言模型)|我无法(?:提供|翻译)|As an AI language model)",
        txt,
        re.I,
    ) and not re.search(
        r"(?:archived?|wayback machine|AI language model|原始内容存档于|互联网档案馆|我无法)", src, re.I
    ):
        diff.append("疑似无关增译")
    return diff


def protect_names(blocks, known=()):
    """Keep repeated unglossed mineral names verbatim in reports on new minerals."""
    # Only candidates anchored by a mineralogical context. This is a review hint,
    # not a machine-generated translation or an entry in a global dictionary.
    intro = " ".join(b["src"] for b in blocks[:80])[:20000]
    names = set(known)
    if re.search(
        r"\b(?:new (?:\w+ ){0,4}mineral|new member|new species|newly discovered|type locality)\b", intro, re.I
    ) and re.search(r"\b(?:mineral[s]?|crystal structure|perovskite|silicate[s]?)\b", intro, re.I):
        word = re.compile(r"(?<![A-Za-z])([A-Za-z]{5,}ite)(?![A-Za-z])", re.I)
        counts = Counter(m[1].lower() for b in blocks for m in word.finditer(b["src"]))
        generic = {
            "opposite",
            "composite",
            "requisite",
            "satellite",
            "definite",
            "indefinite",
            "favourite",
            "favorite",
            "infinite",
            "appetite",
            "website",
            "despite",
            "granite",
            "diorite",
        }
        for match in word.finditer(intro[:5000]):
            token = match[1].lower()
            nearby = intro[max(0, match.start() - 28) : match.end() + 60]
            if (
                counts[token] >= 3
                and token not in generic
                and re.search(r"\b(?:a new|new mineral|named|new member)\b", nearby, re.I)
            ):
                names.add(token)
    if not names:
        return []
    for b in blocks:
        if b.get("preserve") or b.get("confirmed"):
            continue
        covered = {w.casefold() for term, _ in b.get("terms", []) for w in term.split()}
        pairs = [(src, tgt) for src, tgt in b.get("terms", []) if src.casefold() in names]
        if pairs:
            b["mineral_terms"] = pairs
        protected = []
        for name in sorted(names - covered):
            m = re.search(r"(?<![A-Za-z])" + re.escape(name) + r"(?![A-Za-z])", b["src"], re.I)
            if m:
                protected.append(m[0])
        if protected:
            b["protected_names"] = protected
            b["terms"] = [[v, v] for v in protected] + b.get("terms", [])
    return sorted(names)
