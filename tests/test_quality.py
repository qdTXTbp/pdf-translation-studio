import pytest

from studio.engines import _protect, _recover
from studio.pipeline import _translate
from studio.quality import accept, changes, diagnose, keep, needs_review, review_result


@pytest.mark.parametrize(
    ("src", "tgt", "field"),
    [
        ("Thickness 0.25 mm", "厚度 25 mm", "数值"),
        ("Pressure is −5 kPa", "压力为5 kPa", "数值"),
        ("Gauge –0.05 mm", "量规 0.05 mm", "数值"),
        ("Voltage 1.0e-4 V", "电压 1.0e4 V", "数值"),
        ("Length: 3 μm", "长度 3 mm", "单位"),
        ("The speed is 10 m/s", "速度为10 m", "单位"),
        ("The distance is 250 mm", "距离为250毫米", "单位译名"),
        ("Thickness (mm)", "厚度（毫米）", "单位译名"),
        ("Initially 25 °C; eventually 63 °C", "末值63 °C，初值25 °C", "数值顺序"),
        ("Area x²", "面积 x", "公式"),
        ("Side H₂O", "侧面H2O", "公式"),
        ("Equation E=mc²", "公式 E=mc", "公式"),
        ("The formula x+y=z", "公式 x-y=z", "公式"),
        ("Sodium NaCl", "钠 Na", "公式"),
        ("At 15%", "在 15", "单位"),
        ("Condition: x ≤ 3", "条件为 x ≥ 3", "公式"),
    ],
)
def test_protected_edits(src, tgt, field):
    assert field in changes(src, tgt)
    b = {"src": src, "text": ""}
    review_result(b, tgt)
    assert b["text"] == src and b["pending"] == tgt
    assert "原样返回" not in b["issues"]
    assert needs_review(b)
    accept(b, tgt)
    assert b["text"] == tgt and not needs_review(b)


@pytest.mark.parametrize(
    ("src", "tgt"),
    [
        ("The field is 25 μm", "视场为25 µm"),
        ("FIELD NOTES / SAMPLE FOR LAYOUT TESTING", "现场记录 / 版面测试样本"),
        ("Equation E=mc^2", "方程 E = mc^2"),
        ("Test 0.34 mm at 20 °C.", "测试0.34 mm，在20 °C下。"),
    ],
)
def test_matching(src, tgt):
    assert not changes(src, tgt)


@pytest.mark.parametrize("s", ["E = mc²", "0.25", "H₂O", "https://example.org/file", "10.1000/abcd", "25 μm"])
def test_preserve(s):
    assert keep(s)


def test_manual_update_wins():
    b = dict(src="Sample A", text="样本 A", confirmed=True)
    review_result(b, "试样 A", retry=True)
    assert b["text"] == "样本 A" and b["pending"] == "试样 A"


def test_terms_ambiguity_and_repair():
    b = dict(src="Young alloy", text="", terms=[["alloy", "合金"]])
    review_result(b, "新 alloy")
    assert b["text"] == "新 合金"
    assert b["auto"][-1][2] == "术语统一"
    b.update(conflicts=[["alloy", ["合金", "合金材料"]]])
    review_result(b, "新 alloy")
    assert b["text"] == "新 alloy" and "术语歧义" in b["issues"]


def test_template_recovery():
    src = "Element NaCl in equation E=mc². See https://example.org/2."
    marked, objects = _protect(src)
    assert objects and _recover(marked, objects) == src
    with pytest.raises(ValueError):
        _recover(marked + " ⟦F8⟧", objects)


def test_repair_once_only():
    class TestEngine:
        pair = None
        calls = 0

        def translate(self, s, t, **kw):
            self.calls += 1
            return "对照组" if kw.get("retry") else s

    b = dict(src="The control group", terms=[], text="")
    e = TestEngine()
    _translate(b, dict(target="zh"), e)
    assert b["initial"] == b["src"] and b["text"] == "对照组" and e.calls == 2
    assert not b["issues"]


def test_missing():
    assert "疑似漏译" in diagnose({"src": "The controls are listed in the table. " * 8, "text": "表格。"})
    assert "正文未译" in diagnose({"src": "The control group", "text": ""})


@pytest.mark.parametrize(
    "title",
    [
        "FIELD NOTES / SAMPLE FOR LAYOUT TESTING",
        "INTRODUCTION",
        "ON",
        "OFF",
        "OK",
        "YES",
        "Section x+y=2",
        "Figure 1. H₂O",
    ],
)
def test_translate_prose_and_uppercase_headings(title):
    assert not keep(title)
    marked, objects = _protect(title)
    assert marked.split()[0] == title.split()[0]
    assert _recover(marked, objects) == title


@pytest.mark.parametrize(
    ("src", "dst"),
    [
        ("Fe(OH)3", "Cu(OH)3"),
        ("Al₂(SO₄)₃", "Al₂(SO₃)₃"),
        ("CuSO4·5H2O", "ZnSO4·5H2O"),
        ("Fe³⁺", "Fe²⁺"),
        ("x+y=2", "x-y=2"),
    ],
)
def test_grouped_formula_guards(src, dst):
    assert keep(src)
    assert _protect("Material " + src)[1] == [src]
    assert "公式" in changes("Material " + src, "材料 " + dst)
