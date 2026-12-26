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
