"""Unicode reference templates. They are never used to fill unknown source text."""

import re

# Plain, editable examples. No TeX interpreter or network resources.
FORMULAS = {
    "晶体与光学": {
        "布拉格定律 · Bragg": "2d sin θ = nλ",
        "立方晶系晶面间距": "d = a/√(h² + k² + l²)",
        "正交晶系晶胞体积": "V = abc",
        "真空波长与频率": "c = λν",
        "光子能量": "E = hν",
        "绝对折射率": "n = c/v",
        "折射定律 · Snell": "n₁ sin θ₁ = n₂ sin θ₂",
        "波数": "ν̃ = 1/λ",
        "单轴晶体双折射": "Δn = nₑ − nₒ",
        "吸光度": "A = log₁₀(I₀/I)",
    },
    "材料与化学": {
        "密度": "ρ = m/V",
        "工程应力": "σ = F/A₀",
        "工程应变": "ε = ΔL/L₀",
        "单轴线弹性": "σ = Eε",
        "物质的量浓度": "c = n/V",
        "理想气体": "PV = nRT",
        "吉布斯自由能": "G = H − TS",
        "水的生成反应": "2H₂ + O₂ → 2H₂O",
        "电离平衡": "H₂O ⇌ H⁺ + OH⁻",
        "铁离子还原": "Fe³⁺ + e⁻ → Fe²⁺",
        "堇青石 · 理想镁端元": "Mg₂Al₄Si₅O₁₈",
        "绿柱石 · 理想组成": "Be₃Al₂Si₆O₁₈",
        "水合硫酸铜": "CuSO₄·5H₂O",
    },
    "物理与测量": {
        "牛顿第二定律 · 质量恒定": "F = ma",
        "经典动能": "Eₖ = mv²/2",
        "动量大小 · 经典": "p = mv",
        "静能": "E = mc²",
        "欧姆定律": "U = IR",
        "直流电功率": "P = UI",
        "电容": "C = Q/U",
        "德布罗意波长": "λ = h/p",
        "周期与频率": "T = 1/f",
        "相对标准不确定度 · x ≠ 0": "uᵣ(x) = u(x)/|x|",
    },
    "数学与统计": {
        "勾股定理": "a² + b² = c²",
        "二次方程求根 · a ≠ 0": "x = (−b ± √(b² − 4ac))/(2a)",
        "对数换底": "logₐ b = ln b/ln a",
        "三角恒等式": "sin² θ + cos² θ = 1",
        "自然指数函数": "d(eˣ)/dx = eˣ",
        "幂函数求导": "d(xⁿ)/dx = nxⁿ⁻¹",
        "概率补集": "P(Aᶜ) = 1 − P(A)",
        "标准分数 · σ > 0": "z = (x − μ)/σ",
        "标准误 · 独立同分布": "SE = σ/√n",
    },
}
SYMBOLS = {
    "希腊字母": "αβγδεζηθικλμνξοπρστυφχψωΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩϕϑϵ",
    "上下标": "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ",
    "数学符号": "±∓−×÷·⋅≈≡≠≤≥≪≫∝∂∇∑∏∫∮√∞∈∉∩∪∅∀∃⊂⊆∼⊗⟨⟩→←↔⇒⇌⟶↑↓ℏℝℂℕ𝑥𝑦𝑧",
    "晶体与单位": [
        "(hkl)",
        "[uvw]",
        "{hkl}",
        "⟨uvw⟩",
        "2θ",
        "P 4/nmm",
        "P 6₃/mcm",
        "Fm-3m",
        "P 2₁/c",
        "R -3 m",
        "□",
        "∠",
        "∥",
        "⊥",
        "°",
        "Å",
        "μm",
        "nm",
        "cm⁻¹",
        "wt.%",
        "vol.%",
        "mol·L⁻¹",
        "g·cm⁻³",
        "MPa",
        "GPa",
        "eV",
        "°C",
        "K",
        "Ω",
        "µ",
        "‰",
        "× 10⁻³",
    ],
}

# The source may be a plain PDF containing literal TeX. Protect delimiters
# only in balanced pairs. Never evaluate macros or treat arbitrary prices as math.
_TEX = (
    r"\\\([^\n]{1,700}?\\\)|\\\[[^\n]{1,700}?\\\]"
    r"|\$\$[^$\n]{1,700}\$\$"
    r"|(?<![$\\])\$(?!\s)(?=[^$\n]{0,699}[\\^_+=*/])[^$\n]{1,700}(?<!\s)\$(?!\d)"
)
_TEMPLATES = sorted({f for section in FORMULAS.values() for f in section.values()}, key=len, reverse=True)
_PLAIN = "|".join(re.escape(f).replace(r"\ ", r"[ \t]*") for f in _TEMPLATES)
EQUATIONS = rf"(?:{_TEX}|(?<![a-zA-Z0-9])(?:{_PLAIN})(?![a-zA-Z0-9]))"
KNOWN = re.compile(EQUATIONS)
SPECIAL = re.compile(r"[∂∇∏∮∝∓≡∈∉∩∪∅∀∃⊂⊆⊗⟨⟩↔⇌⟶ℏℝℂℕϕϑϵ\u0300-\u036f\u2090-\u209c\U0001d400-\U0001d7ff]")


def evidence(text):
    return [re.sub(r"[ \t]+", "", m[0]) for m in KNOWN.finditer(text)] + SPECIAL.findall(text)


def entries(source=""):
    # Exact literals in the active source first, followed by curated examples.
    from .engines import PROTECTED
    from .quality import is_chemical

    found = []
    if source:
        for m in PROTECTED.finditer(source):
            if m["chemical"] and not is_chemical(m[0]) or m[0].startswith("http"):
                continue
            if m[0] not in found:
                found.append(m[0])
                yield "本段原文", "保留原有写法", m[0]
    for group, formulas in FORMULAS.items():
        for name, text in formulas.items():
            yield group, name, text
    for group, symbols in SYMBOLS.items():
        for text in symbols:
            yield group, group, text
