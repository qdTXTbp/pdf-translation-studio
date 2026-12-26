import pymupdf as fitz
import pytest

from studio.audit import inspect
from studio.quality import review_result


@pytest.mark.parametrize(
    "src,txt",
    [
        ("Sample A was 0.25, sample B was 25.", "样品 B 为 0.25，样品 A 为 25。"),
        ("The signal did not increase.", "信号增加。"),
        ("The signal was higher.", "信号更低，低于参考值。"),
        ("The peak (110) lies at 2θ = 25°.", "峰 [110] 位于 2θ = 25°。"),
        ("The spacing is 4 Å.", "间距为 4。"),
        ("P21/c was dominant.", "P21/m 占主导。"),
        ("Data [17] are given.", "给出数据 17。"),
        ("Raman shift 45 cm⁻¹", "拉曼位移 45 cm¹"),
        ("Fe²⁺ is present.", "有 Fe³⁺。"),
        ("Value < 2", "值 > 2"),
    ],
)
def test_evidence(src, txt):
    b = review_result(dict(src=src, text=""), txt)
    assert b["pending"] == txt and b["text"] == src and b["reason"]


def test_raman_and_entity_specific_thickness():
    from studio.quality import changes

    assert not changes("The Raman spectra of the two crystals were compared.", "比较了两种晶体的拉曼光谱。")
    source = "Sample A was 0.25 mm thick and sample B was 25 mm thick."
    assert not changes(source, "样品 A 的厚度为 0.25 mm，样品 B 的厚度为 25 mm。")
    assert "实体与数值" in changes(source, "样品 B 的厚度为 0.25 mm，样品 A 的厚度为 25 mm。")


def test_wrong_latin_language():
    src = "这是在实验室中通过测量得到的样本。"
    b = review_result(dict(src=src, text=""), "The sample was measured in the laboratory with a scale.", "fr")
    assert "目标语" in b["reason"]


def test_blank_overpaint_and_figure(tmp_path):
    out = tmp_path / "test.pdf"
    with fitz.open() as ref, fitz.open() as new:
        a = ref.new_page()
        a.draw_rect((50, 50, 130, 90), fill=(0, 0, 0))
        b = new.new_page()
        b.insert_text((100, 160), "Hidden text")
        b.draw_rect((90, 130, 240, 180), fill=(1, 1, 1))
        new.save(out)
        rows = inspect(
            out,
            ref,
            [dict(images=[[50, 50, 130, 90]])],
            {"k": dict(rect=[100, 140, 221, 165])},
            [0],
            {"k": [dict(rect=[100, 140, 221, 165], page=0, method="replace", size=5)]},
            False,
            lambda: False,
        )
        assert rows[0]["protected_checked"] == 1 and len(rows[0]["issues"]) == 3


@pytest.mark.parametrize(
    ("src", "txt", "reason"),
    [
        ("Sample A rose, and B fell.", "样品 A 下降，B 上升。", "实体与比较方向"),
        ("A did not change. B was not measured.", "A 没有变化。B 已测量。", "否定关系"),
        ("We analyzed the Raman spectrum.", "分析了光谱。", "关键词"),
        ("The mineral was identified.", "发现了<unk>矿石。", "未知词"),
        ("The mineral was identified.", "发现了该矿石。原始内容存档于网页。", "增译"),
        ("Further reading.", "延伸阅读见 https://example.org/resource", "链接"),
    ],
)
def test_review_high_risk_holds_proposal(src, txt, reason):
    proposal = review_result(dict(src=src, text=""), txt)
    assert proposal["text"] == src and proposal["pending"] == txt and reason in proposal["reason"]


def test_uncertainty_is_not_a_negation():
    from studio.quality import changes
    from studio.science import sentences

    assert not changes("The measurement uncertainty increased.", "测量不确定度增加。")
    assert not changes("The uncertainties were not measured.", "没有测量不确定性。")
    assert "否定关系" in changes("The uncertainty did not increase.", "不确定度上升。")
    assert sentences("See Fig. 2 from Li et al. (2022). Compare results.") == [
        "See Fig. 2 from Li et al. (2022).",
        "Compare results.",
    ]


def test_journal_abbreviations_and_sites():
    from studio.quality import changes

    assert not changes("Eur. J. Mineral., 2022", "欧洲矿物学杂志，2022")
    assert not changes("© Author(s) 2022", "© 作者 2022")
    assert not changes("The IR spectrum of the A-site was measured.", "测量了A位的红外光谱。")
    assert "晶位" in changes("A-site and B-site", "B位及A位")
    assert "单位" in changes("Energy (J)", "能量")
    assert "单位" in changes("Energy 2 J.", "能量 2。")
    assert "公式" in changes("A-B = 3", "A+B = 3")


def test_unlisted_mineral_is_not_replaced_by_an_unrelated_name():
    from studio.science import protect_names

    rows = [
        dict(src=t, terms=[], text="")
        for t in [
            "Exampleite, a new mineral species",
            "The specimen is exampleite.",
            "We obtained exampleite.",
        ]
    ]
    rows[1]["terms"] = [["exampleite", "示例矿物"]]
    assert protect_names(rows) == ["exampleite"]
    assert not rows[1].get("protected_names")
    assert rows[2]["terms"] == [["exampleite", "exampleite"]]
    review_result(rows[2], "获得了闪锌矿。")
    assert rows[2]["pending"] and "矿物名" in rows[2]["reason"]
    review_result(rows[2], "获得了 exampleite。")
    assert not rows[2].get("pending")
    assert any("待审定" in w for w in rows[2]["issues"])


def test_physical_qualifiers_and_nanomaterial_nouns():
    from studio.quality import changes

    assert not changes("The irregular sample is disordered.", "不规则的样品是无序的。")
    assert not changes("The asymmetric peak was unchanged.", "不对称峰保持不变。")
    assert "否定关系" in changes("The asymmetric peak was unchanged.", "对称峰保持不变。")
    assert "否定关系" in changes("No material was present.", "存在材料。")
    assert "否定关系" in changes("No.", "是。")
    assert not changes("No. of reflections", "反射数")
    assert not changes("WO3 nanoparticles", "WO3纳米颗粒")
    assert "单位" in changes("Size of particles 3", "3纳米颗粒")
    assert "单位译名" in changes("3 nm particles", "3纳米颗粒")
    assert "单位" in changes("Energy 2 J.", "能量 2。")
