import pytest

from studio.crystal import literals
from studio.engines import _protect, _recover
from studio.local_guard import mask, unmask
from studio.quality import changes, keep, review_result


@pytest.mark.parametrize(
    "group",
    [
        "P 4/nmm",
        "P 63/mcm",
        "R -3 m",
        "Fm-3m",
        "I4/mmm",
        "Pmnb",
        "P 1",
        "P 2₁/c",
        "F d 3̄ m",
        "6/mmm",
        "[Gd(hfpd)3(Me2CO)(H2O)]",
    ],
)
def test_literal_round_trip(group):
    src = "Space group " + group + " was observed."
    assert keep(group) and not keep(src)
    assert literals(group) == [group.replace(" ", "")]
    marked, tokens = _protect(src)
    assert tokens == [group] and _recover(marked, tokens) == src
    local, values = mask(src, [])
    assert values == tokens and unmask(local, values) == src
    assert not changes(src, "观察到空间群 " + group + "。")
    assert "空间群或配合物" in changes(src, "观察到空间群。")


@pytest.mark.parametrize(
    "src, translated",
    [
        ("Space group P 4/nmm", "空间群 P 4/纳米米"),
        ("Space group P 4/nmm", "空间群 P 4/mmm"),
        ("Space group P 4/nmm and Fm-3m", "空间群 Fm-3m 和 P 4/nmm"),
        ("Fm-3m with Fm-3m", "Fm-3m"),
        ("The complex [Gd(hfpd)3(Me2CO)(H2O)]", "配合物 [Gd(hfbd)3(Me2CO)(H2O)]"),
    ],
)
def test_corrupted_group_stays_pending(src, translated):
    b = review_result(dict(src=src, text=""), translated)
    assert b["pending"] == translated and b["text"] == src
    assert "空间群或配合物" in b["reason"]


def test_no_incidental_word_or_quantity():
    assert not literals("Carbon. A bad fit. I can add. P 4 mg. A1. P 4%. The B cell.")
    assert not _protect("A man. A bad fit. I can add.")[1]
    assert "单位" in changes("P 4 mg", "P 4 kg")
    assert "数值" in changes("P 4/nmm", "P 6/nmm")
