"""Conservative block-level checks. Never infer missing content from alignment alone."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from functools import lru_cache

from .crystal import CELL_CODE, PATTERN
from .formula_bank import KNOWN, evidence
from .science import language_risk, risks, sentences

NUM = re.compile(r"(?:[+\-−±]?\s*)(?:\d+(?:[.．,]\d+)*|\.\d+)(?:[eE][+\-]?\d+)?")
UNITS = re.compile(
    r"(?<![A-Za-z'’])(?:[nμµumckMG]?m(?:ol)?|[mμµnk]?g|[mkMG]?Hz|Å|[kMGh]?Pa|°[CF]|[mk]?V|m?L|[km]?s|mol|K|k?J|dB|rpm|wt\.?%|vol\.?%|at\.?%|%|℃|℉|Ω|[μµ]A|mAh)(?![A-Za-z])"
)
# Require actual element symbols. This keeps title words and CamelCase identifiers
# translatable while retaining grouped chemical formulas, charges and hydrates.
ELEMENTS = set(
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr "
    "Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb "
    "Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf "
    "Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og".split()
)
ATOM = r"[A-Z][a-z]?[0-9₀-₉]*"
GROUP = rf"\((?:{ATOM})+(?:,(?:{ATOM})+)*\)[0-9₀-₉]*"
CHEM = rf"(?<![A-Za-z])(?:{ATOM}|{GROUP})+(?:·(?:[0-9₀-₉]+|n)?(?:{ATOM})+)*(?:[⁰¹²³⁴⁵⁶⁷⁸⁹]*[⁺⁻])?(?![A-Za-z])"
FORMULA = re.compile(
    rf"{CHEM}|[⁰¹²³⁴⁵⁶⁷⁸⁹₀-₉₊₋⁺⁻α-ωΑ-Ω∫∑√∞≠≤≥±×÷≈]|(?<![A-Za-z])[A-Za-z]\s*[\^_=]\s*[a-zA-Zα-ωΑ-Ω0-9+\-]+"
)
SHORT_WORDS = {
    "NO",
    "ON",
    "IN",
    "OFF",
    "GO",
    "UP",
    "TO",
    "AT",
    "IT",
    "AS",
    "OK",
    "YES",
    "ION",
    "IONS",
    "IONIC",
    "IF",
    "OF",
    "BY",
    "IS",
    "OR",
    "AN",
    "DO",
    "BE",
}
CJK = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]")
TARGETS = {
    "zh": "简体中文",
    "zh-TW": "繁體中文",
    "en": "英语",
    "ja": "日语",
    "ko": "韩语",
    "fr": "法语",
    "de": "德语",
    "es": "西班牙语",
    "pt": "葡萄牙语",
    "ru": "俄语",
    "it": "意大利语",
    "ar": "阿拉伯语",
}
EXCLUDED = {
    "PDF",
    "DOI",
    "URL",
    "FIG",
    "USA",
    "HTML",
    "HTTP",
    "ISBN",
    "ISSN",
    "API",
    "OCR",
    "AI",
    "ID",
    "LED",
    "CPU",
    "GPU",
}
ALIASES = {
    "微米": "μm",
    "毫米": "mm",
    "厘米": "cm",
    "千米": "km",
    "纳米": "nm",
    "皮米": "pm",
    "米": "m",
    "毫克": "mg",
    "微克": "μg",
    "千克": "kg",
    "克": "g",
    "毫升": "mL",
    "升": "L",
    "小时": "h",
    "分钟": "min",
    "秒": "s",
    "毫秒": "ms",
    "摄氏度": "°C",
    "℃": "°C",
    "华氏度": "°F",
    "℉": "°F",
    "兆帕": "MPa",
    "千帕": "kPa",
    "帕斯卡": "Pa",
    "伏特": "V",
    "毫伏": "mV",
    "安培": "A",
    "开尔文": "K",
    "赫兹": "Hz",
    "焦耳": "J",
    "欧姆": "Ω",
}
WORD_UNIT = re.compile(r"(?<=\d)\s*(" + "|".join(sorted(ALIASES, key=len, reverse=True)) + ")")
NANOMATERIAL = re.compile(rf"({CHEM})\s*纳米(?=材料|结构|线|粒子|颗粒|片|棒|管|膜|带)")
QUANTITY_UNIT = re.compile(
    r"(?<=\d)\s*(?:[fpnumμmkMG]?mol|[fpnumμckMG]?m|[μmk]?g|[μmkMG]?Hz|Å|[kMGh]?Pa|°[CF]|[μmk]?V|[μm]?L|[μmn]?s|min|h|K|[km]?J|dB|rpm|wt\.?%|vol\.?%|at\.?%|%|Ω|[μm]?A|mAh|[mkM]?W|[kμm]?N|eV|bar|ppm|mg|psi|mmHg)(?![A-Za-z])"
)
EQUATION = re.compile(
    r"(?<![A-Za-z0-9₀-₉])[a-zA-Zα-ωΑ-Ω][\d₀-₉]*(?:\s*[+*/^_−\-≈=<>≤≥]\s*[a-zA-Zα-ωΑ-Ω0-9²³₀-₉]+)+(?![A-Za-z])"
)


def unit_forms(s):
    # In WO3纳米颗粒, 3 is a chemical subscript. A measured 3纳米颗粒 still has a length unit.
    if "纳米" in s:
        s = NANOMATERIAL.sub(lambda m: m[1] + "·纳米" if is_chemical(m[1]) else m[0], s)
    supplied = WORD_UNIT.sub(lambda m: " " + ALIASES[m[1]], s)
    names = [m.group(1) for m in WORD_UNIT.finditer(s)]
    for name, symbol in ALIASES.items():
        if re.search(r"[(（]\s*" + name + r"\s*[)）]", supplied):
            supplied = supplied.replace(name, symbol)
            names.append(name)
    units = []
    supplied = re.sub(r"(?<=\d)\s*per\s*cent\b", "%", supplied, flags=re.I)
    for match in QUANTITY_UNIT.finditer(supplied):
        suffix = re.match(
            r"(?:[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+|\^[-+]?\d+)?(?:\s*[/·]\s*(?:[μmckM]?(?:m|g|L|s|mol|N|J|K|Hz|Pa)|h|min)(?:[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+|\^[-+]?\d+)?(?![a-zA-Z]))*",
            supplied[match.end() :],
        )
        units.append(re.sub(r"\s", "", match[0] + suffix[0]))
    if not units:
        # A person's middle initial and a standalone article are not amperes.
        # Continue validating quantities, units in table headings and compound units.
        # Citation initials and a plural suffix in a copyright line are not
        # unscaled energy or time units. Quantities above remain unaffected.
        supplied = re.sub(r"(?i)\b(?:author|editor|holder|contributor)\(s\)", " ", supplied)
        supplied = re.sub(r"(?<![A-Za-z])[A-Z]\.(?=\s+[A-Z]|\s*[:：])", " ", supplied)
        supplied = re.sub(r"(?<![A-Za-z])(?:[a-z]\.){2,}(?![A-Za-z])", " ", supplied)
        units = [
            m[0]
            for m in UNITS.finditer(supplied)
            if m[0] != "A" or supplied.strip() == "A" or re.search(r"[(（/\[]\s*$", supplied[: m.start()])
        ]
    return names, units


def is_chemical(text):
    if text in EXCLUDED or text in SHORT_WORDS - {"NO"} or not re.fullmatch(CHEM, text):
        return False
    atoms = re.findall(r"[A-Z][a-z]?", text)
    return (len(atoms) >= 2 or any(c.isdigit() or c in "⁺⁻" for c in text)) and all(
        a in ELEMENTS for a in atoms
    )


def significant_formula(t):
    return not re.fullmatch(CHEM, t) or is_chemical(t)


# Keep arithmetic signs in both directions even when a hyphen introduces a range elsewhere.
_NUMBER = r"(?:\d+(?:\.\d+)?)"
_SUBTRACTION = re.compile(
    rf"(?<![\w.]){_NUMBER}\s*[-−]\s*[-−+]?{_NUMBER}\s*(?=[=≈<>≤≥])"
    rf"|(?<=[=≈])\s*{_NUMBER}\s*[-−]\s*[-−+]?{_NUMBER}(?![\d.])"
)


def _numeric_forms(value):
    # A range separator is distinct from a leading negative sign. In particular
    # '−2.5' is not equivalent to '2.5', and '−2.5–−1.5' retains both signs.
    value = re.sub(r"(?<=\d)\s*[～~–]\s*(?=[−+\-]?\d)", "~", value)
    value = re.sub(r"(?<=\d)-(?=[\-−+]?\d)", "~", value)
    value = re.sub(r"(?<=\d)\s*micron(?:s)?\b", " μm", value, flags=re.I)
    value = re.sub(r"(?<![A-Za-z])(wt|vol|at)\.\s+%", r"\1.%", value)
    return value.replace("◦C", "°C").replace("◦F", "°F")


_CARDINAL = {
    word: n
    for n, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
    )
}
_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
_SMALL = "(?:" + "|".join(_CARDINAL) + ")"
_TEN = "(?:" + "|".join(_TENS) + ")"
_PAIR = rf"(?:{_TEN}(?:[- ]{_SMALL})?|{_SMALL})"
_SPELLED = re.compile(rf"\b(?:{_SMALL} hundred(?:(?: and)? {_PAIR})?|{_PAIR})\b", re.I)


def _spelled_numbers(value, original, compared):
    """Accept an exact sequence with an English cardinal rendered as digits.

    Keep every existing digit and its order. Do not excuse any substituted,
    deleted or extra repeated measurements.
    """
    if len(compared) <= len(original) or not re.search("[a-zA-Z]", value):
        return False
    need = Counter(compared) - Counter(original)
    if sum(need.values()) != len(compared) - len(original):
        return False

    def render(m):
        n = 0
        for word in m[0].lower().replace("-", " ").split():
            if word == "hundred":
                n *= 100
            else:
                n += _CARDINAL.get(word, _TENS.get(word, 0))
        spelling = str(n)
        if not need[spelling]:
            return m[0]
        need[spelling] -= 1
        return spelling

    new = _SPELLED.sub(render, value)
    return new != value and not any(need.values()) and symbols(new)["数值"] == compared


def symbols(s):
    arithmetic = [re.sub(r"\s+", "", x[0].replace("−", "-")) for x in _SUBTRACTION.finditer(s)]
    s = _numeric_forms(s).translate(str.maketrans("（）", "()"))
    normalized = unicodedata.normalize("NFC", s).translate(
        str.maketrans({"µ": "μ", "−": "-", "‑": "-", "–": "-", "－": "-", "＋": "+", "．": ".", "％": "%"})
    )
    # Compare space groups and complexes as whole tokens in science.anchors.
    # A mirror plane 'm' inside a group is not a length unit.
    numeric_input = normalized
    normalized = PATTERN.sub(" ", normalized)
    formula_input = re.sub(r"\b[Xx][-‐]rays?\b", " ", normalized, flags=re.I)
    # Hyphenated qualifiers are not subtractions (A-site, W-containing).
    # Site identities have their own bilingual check in science.anchors.
    formula_input = re.sub(
        r"(?<![A-Za-z])([A-Z][\d₀-₉]*|[a-z][\d₀-₉]+)[-‐](?:sites?|containing|bearing|rich|poor|type|based|fold|axis|axes|phase|linked)\b",
        r"\1 ",
        formula_input,
    )
    formula_input = re.sub(r"(?<=\d)\s*μ(?=m(?![a-zA-Z]))", " u", formula_input)
    formula_input = re.sub(r"(?<=\d)\s+by\s+(?=\d)", "×", formula_input, flags=re.I)
    return {
        "数值": [
            re.sub(r"^([+\-±]?)\.", r"\g<1>0.", re.sub(r"\s+", "", n.group(0)))
            for n in NUM.finditer(numeric_input)
        ],
        "单位": unit_forms(normalized)[1],
        "公式": [re.sub(r"\s", "", t) for t in FORMULA.findall(formula_input) if significant_formula(t)]
        + [re.sub(r"\s", "", t) for t in EQUATION.findall(formula_input)]
        + evidence(formula_input)
        + arithmetic,
    }


_MONTHS = "January February March April May June July August September October November December".split()
_DATE = re.compile(
    r"\b(?:(\d{1,2})\s+(" + "|".join(_MONTHS) + r")|(" + "|".join(_MONTHS) + r")\s+(\d{1,2}),?)\s+(\d{4})\b",
    re.I,
)
_CENTURIES = {
    "sixteenth": 16,
    "seventeenth": 17,
    "eighteenth": 18,
    "nineteenth": 19,
    "twentieth": 20,
    "twenty-first": 21,
    "twenty-second": 22,
}
_CENTURY = re.compile(r"\b(" + "|".join(_CENTURIES) + r")\s+century\b", re.I)
_IN_MONTH = re.compile(r"\b(?i:in|during|since|until|from|by)\s+(" + "|".join(_MONTHS) + r")\b")
_ZH_MONTH = re.compile(r"(?<![\d.+\-−±])([1-9]|1[0-2])\s*月(?!份?度)")


def _calendar_pair(src, tgt):
    """Only align explicit calendar expressions. 'May' as a modal is not a date."""

    def pair(en, zh):
        def ymd(m):
            return int(m[5]), _MONTHS.index((m[2] or m[3]).title()) + 1, int(m[1] or m[4])

        dates = [ymd(m) for m in _DATE.finditer(en)]
        if dates and dates == [
            tuple(map(int, row)) for row in re.findall(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", zh)
        ]:
            return _DATE.sub(lambda m: "{} 年 {} 月 {} 日".format(*ymd(m)), en)
        months = [_MONTHS.index(m[1]) + 1 for m in _IN_MONTH.finditer(en)]
        if not months or months != [int(m[1]) for m in _ZH_MONTH.finditer(zh)]:
            return None
        return _IN_MONTH.sub(lambda m: f" {_MONTHS.index(m[1]) + 1} ", en)

    if "月" in tgt and (value := pair(src, tgt)):
        return value, tgt
    if "月" in src and (value := pair(tgt, src)):
        return src, value
    return src, tgt


def measured_pairs(value):
    value = _numeric_forms(value)
    value = WORD_UNIT.sub(lambda m: " " + ALIASES[m[1]], value.replace("−", "-").replace("µ", "μ"))
    values = []
    for m in NUM.finditer(value):
        if unit := QUANTITY_UNIT.match(value, m.end()):
            number = re.sub(r"\s+", "", m[0])
            values.append((re.sub(r"^([+\-±]?)\.", r"\g<1>0.", number), unit[0].strip()))
    return values


_LOCANT = re.compile(r"(?<![A-Za-z])(?:[nmtopNγδ]-[a-z(]|K-feldspar|[0-9]+-fluoro-[omp]-)")


@lru_cache(maxsize=1)
def _name_pairs():
    """Only built-in, explicitly bilingual chemical names can explain an apparent equation."""
    from .vocabulary import builtins

    table = {}
    libs = builtins()
    for name in ("chemistry-plus", "earth"):
        for term in libs.get(name, {}).get("terms", ()):
            src, tgt = term["source"], term["target"]
            if _LOCANT.search(src) and re.findall(r"\d+", src) == re.findall(r"\d+", tgt):
                table.setdefault(src, set()).add(tgt)
    names = {k: next(iter(v)) for k, v in table.items() if len(v) == 1}
    choices = "|".join(map(re.escape, sorted(names, key=len, reverse=True))) or "(?!)"
    return re.compile(r"(?<![A-Za-z0-9-])(?:" + choices + r")(?![A-Za-z0-9-])"), names


def _named_equivalents(english, chinese):
    # In '5-fluoro-m-xylene' m is a locant, not metres or a subtraction.
    # Do not suppress any mismatch if a name, its multiplicity or its locant changed.
    if not CJK.search(chinese) or not _LOCANT.search(english):
        return english
    pattern, table = _name_pairs()
    occurrences = Counter(table[m[0]] for m in pattern.finditer(english))
    return pattern.sub(
        lambda m: table[m[0]] if chinese.count(table[m[0]]) == occurrences[table[m[0]]] else m[0],
        english,
    )


def changes(src, tgt):
    source, target = _named_equivalents(src, tgt), _named_equivalents(tgt, src)
    a, b = symbols(source), symbols(target)
    if a["数值"] != b["数值"] and ("月" in src + tgt or "世纪" in src + tgt):
        left, right = _calendar_pair(src, tgt)
        if "世纪" in tgt:
            left = _CENTURY.sub(lambda m: str(_CENTURIES[m[1].lower()]) + "世纪", left)
        if "世纪" in src:
            right = _CENTURY.sub(lambda m: str(_CENTURIES[m[1].lower()]) + "世纪", right)
        if left != src:
            a["数值"] = symbols(left)["数值"]
        if right != tgt:
            b["数值"] = symbols(right)["数值"]
    if _spelled_numbers(src, a["数值"], b["数值"]):
        a["数值"] = b["数值"]
    elif _spelled_numbers(tgt, b["数值"], a["数值"]):
        b["数值"] = a["数值"]
    diff = [(k + "顺序" if Counter(a[k]) == Counter(b[k]) else k) for k in a if a[k] != b[k]]
    if "单位" not in diff and unit_forms(source)[0] != unit_forms(target)[0]:
        diff.append("单位译名")
    if len(a["单位"]) > 1 and Counter(a["单位"]) == Counter(b["单位"]):
        if Counter(measured_pairs(source)) != Counter(measured_pairs(target)):
            diff.append("数值与单位配对")
    if "□" in tgt and "□" not in src:
        diff.append("未识别词或公式标记")
    return diff + risks(src, tgt)


def norm(s):
    return "".join(s.split()).casefold()


def display_equation(s):
    """A standalone relation. Do not classify prose containing a relation as math."""
    s = s.strip()
    if not re.match(r"^[A-Za-zΑ-ω][\w]{0,16}\s*=\s*\S", s):
        return False
    if CJK.search(s) or re.search(
        r"[,;:]|\b(?:and|or|for|in|to|is|was|with|of|at|where|the|respectively)\b", s, re.I
    ):
        return False
    right = s.split("=", 1)[1]
    return bool(
        re.fullmatch(r"[\wσπΩ²³⁻⁺±\s().*/+^=−–\-·×√∑]+", right)
        and (len(re.findall(r"[+×*/−–\-^]", right)) >= 2 or not re.search(r"[A-Za-z]{3,}", right))
    )


def mostly_formula(s):
    if not s.strip():
        return True
    if CJK.search(s) or s.strip().upper() in SHORT_WORDS:
        return False
    if (
        KNOWN.fullmatch(s)
        or PATTERN.fullmatch(s)
        or CELL_CODE.fullmatch(s)
        or is_chemical(s)
        or display_equation(s)
    ):
        return True
    # Prose next to a formula (e.g. "Condition x >= 0") still needs translation.
    remainder = re.sub(CHEM, lambda m: "" if is_chemical(m[0]) else m[0], s)
    words = re.findall(r"[^\W\d_]{3,}", re.sub("[⁰¹²³⁴⁵⁶⁷⁸⁹₀-₉]", "", remainder))
    if not words:
        return True
    return all(
        w in {"sin", "cos", "tan", "log", "lim", "exp", "min", "max", "mol", "kPa", "MPa", "rpm"}
        for w in words
    ) and bool(re.search(r"[\d∫∑√≥≤≈=]|[₀-₉]", s))


def keep(s):
    s = s.strip()
    return (
        not s
        or bool(re.fullmatch(r"(?:https?://|doi:|10\.\d{4,9}/|www\.)\S+|[\w.\-+]+@[\w.\-]+", s, re.I))
        or mostly_formula(s)
        or s in EXCLUDED
        or s not in SHORT_WORDS
        and is_chemical(s)
    )


def copied_sentences(source, text, target):
    """Find entire unchanged sentences. A retained proper name alone is not a gap."""
    if (
        target not in ("zh", "zh-TW")
        or not text
        or not CJK.search(text)
        or not re.search(r"[A-Za-z]{2,}", text)
    ):
        return []
    original = {norm(s).rstrip(".。!?！？") for s in sentences(source)}
    return [
        s
        for s in sentences(text)
        if not CJK.search(s)
        and len(re.findall(r"[A-Za-z]{2,}", s)) >= 4
        and norm(s).rstrip(".。!?！？") in original
        and not keep(s)
    ]


def diagnose(block, target="zh"):
    src, txt = block["src"], block.get("text", "")
    if block.get("preserve"):
        return []
    warnings = []
    if block.get("cell") and not re.search("[|｜]", src) and re.search("[|｜]", txt):
        warnings.append("疑似混入相邻单元格")
    if block.get("risk"):
        warnings.append(block["risk"])
    if block.get("spelling_review"):
        warnings.append(block["spelling_review"])
    if not txt.strip():
        return warnings + ["正文未译"]
    if norm(src) == norm(txt) and not block.get("confirmed"):
        warnings.append("原样返回")
    if len(src) > 60 and len(txt.strip()) < 0.14 * len(src):
        warnings.append("疑似漏译")
    if (
        len(src) > 100
        and len(re.findall(r"[。！？]|[.!?](?=\s|$)", src)) >= 3
        and len(re.findall(r"[。！？]|[.!?](?=\s|$)", txt)) <= 1
        and len(txt) < len(src) * 0.27
    ):
        warnings.append("疑似漏译")
    if target.startswith("zh") and re.search(r"[A-Za-z]{3,}", src) and len(src) > 20 and not CJK.search(txt):
        warnings.append("缺少中文")
    if target.startswith("zh") and CJK.search(txt) and block.get("kind") != "references":
        if copied_sentences(src, txt, target):
            warnings.append("残留未译句")
        for segment in re.findall(r"(?:[A-Za-z]{2,}[\s,]+){4,}[A-Za-z]{2,}", txt):
            if segment.casefold() in src.casefold():
                warnings.append("疑似英文残留")
                break
    if "\ufffd" in txt or re.search(r"(\S{7,50})\1{3,}", txt):
        warnings.append("异常文本")
    if not block.get("confirmed"):
        if block.get("protected_names"):
            warnings.append("新矿物名待审定 · " + "、".join(block["protected_names"]))
        if warning := language_risk(txt, target):
            warnings.append(warning)
        if len(sentences(src)) >= 2 and len(sentences(txt)) < len(sentences(src)):
            warnings.append("句数减少，核对漏句或合句")
        ch = changes(src, txt)
        if ch:
            warnings.append("、".join(ch) + "变化")
    for s, t in block.get("terms", []):
        if norm(t) not in norm(txt) and not block.get("confirmed"):
            warnings.append("术语不一致")
            break
    if block.get("conflicts") and not block.get("confirmed"):
        warnings.append("术语歧义")
    return list(dict.fromkeys(warnings))


def review_result(block, raw, lang="zh", *, retry=False, auto_fix=True):
    """Client-side guards for any engine, including a late local retranslation."""
    prev = block.get("text", "")
    src = block["src"]
    txt = raw.strip()
    if not txt:
        raise ValueError("翻译结果为空")
    ch = changes(src, txt)
    if retry and prev:
        ch = list(dict.fromkeys(ch + changes(prev, txt)))
    if auto_fix and not ch and not block.get("conflicts"):
        exact = block.get("exact_term")
        if exact and norm(exact) not in norm(txt) and not changes(txt, exact) and not block.get("confirmed"):
            block.setdefault("auto", []).append([txt, exact, "整项术语统一"])
            txt = exact
        # Only correct an unambiguous, untranslated literal. Never blanket-replace a homonym.
        for s, t in block.get("terms", []):
            if t not in txt and s != t and len(s) >= 3 and not (CJK.search(s) and not CJK.search(t)):
                fixed = re.sub(
                    r"(?<![a-zA-Z0-9])" + re.escape(s) + r"(?![a-zA-Z0-9])",
                    lambda _, term=t: term,
                    txt,
                    flags=re.I,
                )
                if fixed != txt and not changes(txt, fixed):
                    block.setdefault("auto", []).append([txt, fixed, "术语统一"])
                    txt = fixed
    ch = list(dict.fromkeys(ch + changes(src, txt)))
    if block.get("numbered_labels"):
        from . import caption_index

        if not caption_index.check(block, txt):
            ch.append("图注编号、名称或化学式对应关系")
    for name, translation in block.get("mineral_terms", []):
        if norm(translation) not in norm(txt):
            ch.append(f"矿物名 {name}")
    for name in block.get("protected_names", []):
        pattern = r"(?<![a-zA-Z])" + re.escape(name) + r"(?![a-zA-Z])"
        if len(re.findall(pattern, src, re.I)) != len(re.findall(pattern, txt, re.I)):
            ch.append(f"矿物名 {name}")
    if warning := language_risk(txt, lang):
        ch.append(warning)
    if ch or block.get("confirmed"):
        block["pending"] = txt
        block["reason"] = "、".join(ch) + "变化" if ch else "保护人工修订"
        if not prev:
            block["text"] = src
    else:
        block["text"] = txt
        block.pop("pending", None)
        block.pop("reason", None)
    # Diagnose the candidate, not the original fallback temporarily shown under it.
    block["issues"] = diagnose({**block, "text": txt}, lang)
    if block.get("pending") and block["reason"] not in block["issues"]:
        block["issues"].insert(0, block["reason"])
    return block


def accept(block, text):
    if not text.strip():
        raise ValueError("修订内容不能为空")
    block.update(text=text.strip(), confirmed=True, preserve=False, issues=[])
    for key in ["pending", "reason", "error"]:
        block.pop(key, None)


def needs_review(b):
    return bool(b.get("pending") or b.get("error") or b.get("issues") and not b.get("confirmed"))


def for_delivery(record, stop=lambda: False):
    """Recheck saved machine text with today's science guards in an export-only copy.

    2.0 and prerelease jobs can contain translations which passed older rules.
    Preserve both the stored value and any newer retry awaiting a decision.
    """
    from . import artwork

    view = artwork.for_output(record)
    for i, b in enumerate(view["blocks"]):
        if i % 32 == 0 and stop():
            raise InterruptedError()
        if (
            b.get("confirmed")
            or b.get("locked")
            or b.get("preserve")
            or b.get("skip")
            or b.get("error")
            or not b.get("text")
            or b["text"] == b["src"]
        ):
            continue
        diff = changes(b["src"], b["text"])
        if not diff:
            continue
        warning = "已保存的机器译文需复核（" + "、".join(diff) + "）。请对照原文确认或修订。"
        b.update(
            recheck_warning=warning,
            reason=warning,
            issues=[warning, *b.get("issues", ())],
            pending=b.get("pending") or b["text"],
            text=b["src"],
        )
    return view
