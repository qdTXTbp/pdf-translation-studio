from __future__ import annotations

import pytest

from studio import local_guard, quality, vocabulary
from studio.engines import _protect
from studio.pipeline import _translate


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("Smith's measurements (21)", "Smith 的测量（21）"),
        ("Brown’s paper", "布朗的论文"),
        ("A measurement", "一项测量"),
        ("IONIC RADII OF IONS", "离子的离子半径"),
        ("Unit cell = ionic ratio × 24", "晶胞 = 离子比 × 24"),
        ("the H₂O+ content", "H₂O+ 含量"),
        ("a 4 by 2 by 2 prism", "一个 4 × 2 × 2 的棱柱"),
        ("the .78 mm sample", "0.78 mm 样品"),
        ("2 per cent", "2%"),
        ("an X-ray study", "一项 X 射线研究"),
    ],
)
def test_prose_is_not_a_unit_or_equation(before, after):
    assert not quality.changes(before, after)


def test_quantities_still_protected():
    assert "单位" in quality.changes("The current is 1 A.", "电流为 1 mA。")
    assert "公式" in quality.changes("H₂O+ content", "水含量")
    assert "数值" in quality.changes(".78 mm", "7.8 mm")
    assert "数值顺序" in quality.changes("15 and 7", "7 和 15")
    assert not _protect("TABLE 3. IONS AND IONIC RADII")[1]


def test_local_glossary_reorders_terms_but_locks_literals():
    masked, values = local_guard.mask(
        "The strength of steel at 23 mm (19).", [("steel", "钢材"), ("strength", "强度")]
    )
    assert values == ["强度", "钢材", "23 mm", "(19)"]
    assert local_guard.unmask("[T1] of [T2] 在 [T3] [T4]", values) == "钢材的强度 在 23 mm (19)"
    assert local_guard.unmask("[T2]的[T1]为[T3][T4]", values) == "钢材的强度为23 mm(19)"
    assert not local_guard.unmask("[T2]的[T1]为[T4][T3]", values)
    assert not local_guard.unmask(masked + "[T1]", values)
    assert not local_guard.unmask(masked.replace("[T2]", ""), values)
    assert not local_guard.mask("Already contains [T1] and 23 mm", [])[1]


class Local:
    pair = None
    server = True

    def __init__(self, candidate):
        self.calls = 0
        self.candidate = candidate

    def translate(self, src, terms, retry=False, **kwargs):
        self.calls += 1
        if retry:
            assert "[T1]" in src and "[T2]" in src
            return self.candidate
        return "测量的样品厚度为 25 mm。"


@pytest.mark.parametrize("candidate", ["测量的样品厚度为 [T1][T2]。", "测量的样品厚度为 [T1]。"])
def test_only_verified_local_retry_can_replace_source(candidate):
    engine = Local(candidate)
    b = dict(src="The measured thickness is 0.25 mm (12).", terms=[], text="")
    _translate(b, dict(target="zh"), engine)
    assert engine.calls == 2
    if "[T2]" in candidate:
        assert b["text"] == "测量的样品厚度为 0.25 mm(12)。"
        assert not b.get("pending") and b["auto"]
    else:
        assert b["text"] == b["src"] and b["pending"]


@pytest.mark.parametrize(("local", "auto_fix"), [(False, True), (True, False)])
def test_no_added_online_calls_or_unrequested_fixes(local, auto_fix):
    engine = Local("no retry")
    engine.server = local
    b = dict(src="The thickness is 0.25 mm (12).", terms=[], text="")
    _translate(b, dict(target="zh", auto_fix=auto_fix), engine)
    assert engine.calls == 1 and b["pending"] and b["text"] == b["src"]


def test_identify_paper_with_corrupted_heading():
    assert vocabulary.detect_genre("Fig. 1. Table 2. " + "a " * 8000 + "(1989) (1992) (1998)") == "学术论文"
    assert vocabulary.detect_genre("Table 4. A small invoice (2010).") == "普通文档"
