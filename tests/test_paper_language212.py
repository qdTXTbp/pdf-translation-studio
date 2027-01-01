from copy import deepcopy

import pytest

from studio import academic_pair, caption_index, inventory, paper_text
from studio.local_guard import unmask
from studio.quality import changes
from studio.science import sentences


@pytest.mark.parametrize(
    "source,target",
    [
        ("P = 1.7–2.3 kbar", "P = 1.7～2.3 kbar"),
        ("two hundred and fifty-seven samples", "257 个样品"),
        ("twelve peaks", "12 个峰"),
        ("4 microns", "4 μm"),
        ("(Na₂O)", "（Na₂O）"),
        ("NIR spectra", "近红外光谱"),
    ],
)
def test_equivalent_notation(source, target):
    assert changes(source, target) == []


@pytest.mark.parametrize(
    "source,target",
    [
        ("−2.5–−1.5", "−2.5～1.5"),
        ("Fe²⁺", "Fe³⁺"),
        ("two hundred and fifty-seven samples", "275 个样品"),
        ("5 microns", "5 mm"),
        ("5 μm and 8 nm", "5 nm 和 8 μm"),
        ("NIR spectra", "可见光光谱"),
        ("P = 1.7–2.3 kbar", "P = 1.7～3.2 kbar"),
        ("12 samples", "12 和 12 个样品"),
    ],
)
def test_real_differences_remain(source, target):
    assert changes(source, target)


def test_type_preserving_equations_and_cardinals():
    assert len(sentences("See Fig. 1 at 27 °C. The peak shifts.")) == 2
    src = "E∥c reached ∼525 nm and E⊥c reached 220 cm⁻¹."
    masked, values = academic_pair._scientific(src, [])
    assert unmask(masked, values) == src
    assert values == ["E∥c", "∼525 nm", "E⊥c", "220 cm⁻¹"]
    assert academic_pair._scientific("The ⁵T2g →⁵Eg peak", [])[1] == ["⁵T2g →⁵Eg"]
    assert academic_pair._unpack("X129，X128", ["20 K", "25 K"]) == ""
    assert academic_pair._unpack("X128，X128", ["20 K", "25 K"]) == ""
    assert academic_pair._unpack("X128，X129", ["20 K", "25 K"]) == "20 K，25 K"
    assert academic_pair._unpack("X129的X128", ["光谱", "堇青石"]) == "堇青石的光谱"


class Decoder:
    def run(self, src):
        raise AssertionError("An intact beam was available")

    def alternatives(self, src):
        assert "X128" in src and "X129" in src
        return ["<unk>", "样品为X128", "X128对应X128", "X128处的X129"]


def test_small_decoder_uses_intact_candidate_only():
    text = academic_pair.translate(
        Decoder(), "At 570 nm the feature is cordierite", [["cordierite", "堇青石"]]
    )
    assert text == "570 nm处的堇青石"


def test_conflicts_and_user_lexicon_win():
    sample = dict(src="Raman spectra with bands.", journal=True, terms=[])
    alternate = dict(sample, terms=[["bands", "指定表述"]])
    conflict = dict(sample, terms=[], conflicts=[["bands", ["带", "谱带"]]])
    gap = dict(sample, terms=[], src="Raman spectra and the phase transition at the band gap.")
    manual = deepcopy(sample)
    paper_text.spectral_terms([manual], {"vocabulary": "manual"})
    paper_text.spectral_terms([sample, alternate, conflict, gap], {})
    assert sample["terms"] == [["bands", "谱带"]]
    assert alternate["terms"] == [["bands", "指定表述"]]
    assert manual["terms"] == conflict["terms"] == gap["terms"] == []


def test_numbered_identifiers_preserve_formula_and_order():
    terms = [("hydrogen", "氢气"), ("water", "水"), ("argon", "氩"), ("oxygen", "氧气")]
    source = "Run 43–51. 1—oxygen (O₂); 2—argon (Ar), 3—water (H₂O);4—hydrogen (H₂)."
    parsed = caption_index.parse(source, terms)
    assert parsed["prose"] == "Run 43–51."
    assert parsed["labels"] == "1—氧气（O₂）；2—氩（Ar）；3—水（H₂O）；4—氢气（H₂）。"
    b = dict(numbered_labels=parsed)
    assert caption_index.check(b, "第43–51次。" + parsed["labels"])
    assert not caption_index.check(b, parsed["labels"].replace("O₂", "O₃"))
    assert not caption_index.check(b, parsed["labels"].replace("2—", "3—"))
    assert not caption_index.parse(source.replace("3—", "5—"), terms)
    assert not caption_index.parse(source, terms[:-1])
    assert not caption_index.parse(source, terms + [("argon", "别的译名")])
    assert not caption_index.parse(source + " Extra text must not vanish.", terms)


def test_unverified_spelling_is_never_silently_substituted():
    original = dict(src="δ-decalatone (C₁₀H₁₈O₂)", terms=[], journal=True)
    b = deepcopy(original)
    caption_index.resolve_spelling(b, {})
    assert b["terms"] == [["δ-decalatone", "δ-癸内酯"]] and b["spelling_review"]
    for opt in (dict(vocabulary="manual"), dict(excluded=["chemistry-plus"])):
        test = deepcopy(original)
        caption_index.resolve_spelling(test, opt)
        assert test == original
    b = dict(original, src="δ-decalatone (C₁₀H₁₈O₃)")
    caption_index.resolve_spelling(b, {})
    assert not b["terms"]


def test_only_protected_non_words_are_counted_separately():
    b = dict(
        id="a",
        ocr=True,
        legend_only=True,
        kind="figure",
        preserve=True,
        label_uncertain=True,
        rect=[0, 0, 5, 8],
        src="8",
        text="8",
    )
    uncertain = dict(b, src="concentration", text="concentration", id="b")
    raw = dict(b, source_unverified=True, id="c")
    retained = []
    unknown = inventory.unclassified([{}], {0: [b, uncertain, raw]}, retained=retained)
    assert [x["block"] for x in retained] == ["a"]
    assert [x["block"] for x in unknown] == ["b", "c"]


def test_citation_after_physical_unit_and_multi_sentence_titles():
    from studio.references import _parts

    item = "Jones (2003) Spin changes between 100 and 500 K. Spectral Studies, 14, 200–220, https://doi.org/10.1234/example."
    prefix, title, suffix = _parts(item)
    assert title.endswith("500 K") and suffix.startswith(". Spectral Studies, 14, 200–220")
    assert prefix + title + suffix == item
    multi = "1. Smith, L. New work on quartz. A second structural investigation. J. Sci. 2011, 5, 32–37."
    prefix, title, suffix = _parts(multi)
    assert title == "New work on quartz. A second structural investigation"
    assert suffix == ". J. Sci. 2011, 5, 32–37."
    assert prefix + title + suffix == multi


def test_names_protect_real_locants_and_units_and_signs():
    assert not changes("3-fluoro-o-xylene, 5-fluoro-m-xylene", "3-氟邻二甲苯、5-氟间二甲苯")
    assert changes("5-fluoro-m-xylene", "3-氟间二甲苯")
    assert changes("m-xylene", "对二甲苯")
    assert changes("n-octane and n-octane", "正辛烷")
    assert changes("m-xylene at 5 m", "间二甲苯（5 mm）")
    assert changes("8-2=6", "8 2=6")
    assert changes("5-2=3", "5+2=3")
    assert not changes("3-8 nm", "3～8 nm")


def test_reordered_locators_do_not_let_two_magnitudes_trade_places():
    restore = academic_pair._qualified
    assert restore("X129的X128", ["450 nm", "(Fig. 2)"]) == "(Fig. 2)的450 nm"
    assert not restore("X129的X128", ["450 nm", "200 K"])
    assert not restore("X128和X128", ["450 nm", "(Fig. 2)"])
    assert not restore("X129的X128", ["E⊥a", "E∥a"])
    assert not restore("X130的X128", ["450 nm", "(Fig. 2)"])


def test_only_unknown_sentence_recovered_in_compact_model():
    class Decoder:
        def recover(self, line, terms):
            assert line == "Peak at 36 nm."
            return "峰位为 36 nm"

    previous = [
        ("This is the first.", "第一句。"),
        ("Peak at 36 nm.", "<unk>位为 36 nm。"),
        ("The end.", "末句。"),
    ]
    raw = "".join(x[1] for x in previous)
    assert academic_pair.heal_segments(Decoder(), previous, raw, []) == "第一句。峰位为 36 nm。末句。"
    assert not academic_pair.heal_segments(Decoder(), previous, "不同的句子", [])

    class Missing:
        def recover(self, line, terms):
            return "峰位为 30 nm"

    assert not academic_pair.heal_segments(Missing(), previous, raw, [])


def test_physical_lists_and_supplementary_ids_are_not_sent_to_the_decoder():
    class Decoder:
        def run(self, line):
            assert not any(word in line for word in ("://", "S6", "S7"))
            return "数据。" if "measurements" in line else "记录。"

    out = academic_pair.translate(
        Decoder(), "https://example.org/data, Table S6: measurements; Table S7: description."
    )
    assert out.startswith("https://example.org/data, 表 S6：数据；表 S7：记录。")
    raw, values = academic_pair._scientific("Lines at 290, 385, 504, 657 and 732 nm", [])
    assert "290, 385, 504, 657" in values and unmask(raw, values) == "Lines at 290, 385, 504, 657 and 732 nm"


def test_numbered_reference_subtitle_and_ignored_old_exclusions():
    from studio import settings
    from studio.references import _parts

    title = _parts("Doe (2015) Thermal spectra of silicates. Part II – quartz. Optical Letters, 83, 10–28.")[
        1
    ]
    assert title.endswith("Part II – quartz")
    prefs = dict(settings.defaults(), vocabulary="auto", selected=["chemistry"], excluded=["optics"])
    job = settings.snapshot(prefs)
    assert job["selected"] == job["excluded"] == [] and prefs["excluded"] == ["optics"]
    prefs["vocabulary"] = "assist"
    assert settings.snapshot(prefs)["excluded"] == ["optics"]


def test_handled_nested_nominals_preserve_qualifiers_and_never_swallow_unknown_clauses():
    class Local:
        def run(self, t):
            assert t == "France"
            return "法国"

    terms = [
        ("iron", "铁"),
        ("quartz", "石英"),
        ("granite", "花岗岩"),
        ("Rennes", "雷恩"),
        ("Brest", "布雷斯特"),
        ("Raman", "拉曼"),
        ("XRD", "XRD"),
    ]
    src = "Iron in quartz from granite of the Rennes and Brest, France: Evidence from Raman and XRD"
    dst = academic_pair._grouped_title(Local(), src, terms)
    assert dst == "法国雷恩与布雷斯特的花岗岩中石英的铁：来自拉曼和XRD的证据"
    assert not academic_pair._grouped_title(Local(), src.replace("from granite", "not from granite"), terms)
    assert not academic_pair._grouped_title(Local(), src + " not IR", terms)
    assert not academic_pair._grouped_title(Local(), "Unknown in quartz", terms)


def test_measured_assignments_survive_parenthesized_conditions():
    src = "Results (measured at T = 700–800 ◦C at P = 5.0–6.0 kbar, below 8.0 rel.%)."
    marked, values = academic_pair._scientific(src, [])
    assert unmask(marked, values) == src
    assert "T = 700–800 ◦C" in values and "P = 5.0–6.0 kbar" in values
    assert "8.0 rel.%" in values
    assert len(sentences("Comparisons (q = 1 vs. X = 2) were retained. Another sentence.")) == 2


def test_compact_decoder_rejects_unrelated_archive_notices():
    clean = academic_pair._remove_fabricated_archive
    raw = "(原始内容存档于2018-09-21). 样品为蓝色。"
    assert clean("The specimen is blue.", raw) == "样品为蓝色。"
    assert clean("The archive is blue.", raw) == raw
    assert clean("The specimen was measured in 2018.", raw) == raw


def test_data_only_decode_requires_a_complete_recovery():
    class Retry:
        def alternatives(self, hint):
            return ["温度为X128，压力为X128。", "温度为X128，压力为X129。"]

    s = "Temperature 800 °C, pressure 4 kbar."
    assert academic_pair._try_data_only(Retry(), s, "温度为800，压力为4。") == "温度为800 °C，压力为4 kbar。"


def test_descriptor_dash_charge_and_probe_units_are_literal():
    src = "Diameter—4 microns, length—1 m, bias −2 V, (rel. %), ϵ, RCOO⁻, C=O²⁻."
    raw, values = academic_pair._scientific(src, [])
    assert unmask(raw, values) == src.replace("4 microns", "4 μm")
    assert {"—4 μm", "—1 m", "rel. %", "ϵ", "RCOO⁻", "C=O²⁻"}.issubset(values)
    assert changes("length—1 m", "长度-1 m")
    assert changes("bias −2 V", "偏压2 V")
    assert changes("2 microns", "2 微秒")


def test_unit_spacing_is_not_a_license_to_change_concentration_basis():
    assert not changes("12 wt. %", "12 wt.%")
    assert not changes("(wt. %)", "（wt.%）")
    assert changes("12 wt. %", "12 vol.%")
    assert changes("12 wt. %", "12%")


def test_compact_science_respects_acronyms_sites_and_non_numeric_labels():
    source = "Groups (I–XI) contain APCs on M₁ and M2 sites."
    raw, values = academic_pair._scientific(source, [])
    assert unmask(raw, values) == "Groups (I–XI) contain APCs on M₁和M2位点."
    assert {"I–XI", "APCs", "M₁和M2位点"}.issubset(values)
    assert academic_pair._scientific("Some ABCs", [("ABCs", "术语")])[1] == ["术语"]
    assert academic_pair._qualified("X129中的X128", ["Fe²⁺", "M₁和M2位点"]) == "M₁和M2位点中的Fe²⁺"
    assert not academic_pair._qualified("X129和X128", ["M₁位点", "M₂位点"])


def test_parallel_modifiers_require_complete_unambiguous_terms():
    lead = academic_pair._leading_terms
    terms = [("boundary", "边界"), ("basin", "盆地"), ("zone", "地带"), ("belt", "岩带")]
    src = "(boundary of the basin and zone of the belt) were mapped."
    assert lead(src, terms) == "（盆地的边界与岩带的地带）"
    assert not lead(src, terms[:-1])
    assert not lead(src.replace("and zone", "without zone"), terms)
    assert not lead(src.replace("basin", "basin 12"), terms)
    assert not lead(src.replace(" and zone of the belt", " and belt"), terms)


def test_compact_map_labels_do_not_let_the_decoder_change_roman_indices():
    class Legend:
        def alternatives(self, s):
            assert s == "Zones ( X128 )"
            return ["分区（X128）"]

    src = "Zones (IX–XI): IX—Dorset; X—Kent; XI—Devon."
    response = academic_pair.translate(Legend(), src, [("Kent", "肯特")])
    assert response == "分区（IX–XI）：IX—Dorset；X—肯特；XI—Devon。"


def test_caption_percent_notation_requires_a_single_matching_unit_and_stable_data():
    block = dict(src="Table 3. Sample composition (wt. %).", kind="caption")
    raw = "表3. 样品组成（质量分数）。"
    assert paper_text.polish(block, raw) == "表3. 样品组成（wt.%）。"
    assert block["auto"][-1][0] == raw
    assert paper_text.polish(block, raw.replace("质量分数", "质量%")) == "表3. 样品组成（wt.%）。"
    assert paper_text.polish(block, raw.replace("质量分数", "体积%")) == raw.replace("质量分数", "体积%")
    for extra in (dict(locked=True), dict(kind="text"), dict(src=block["src"] + " (vol. %)")):
        assert paper_text.polish({**block, **extra}, raw) == raw
    for other in (raw.replace("3", "2"), raw.replace("质量", "体积"), raw + "（质量分数）", raw + " 3%"):
        assert paper_text.polish(block, other) == other


def test_fused_map_label_retry_is_local_and_preserves_matched_terms_and_codes():
    def prompt(src="UpperDorset", context="【图表标签】\n章节　Geology", local=True, retry=True, terms=()):
        return paper_text.messages(src, terms, context, local, retry, [])[-1]["content"]

    assert prompt().endswith("Upper Dorset")
    assert prompt(retry=False).endswith("UpperDorset")
    assert prompt(local=False).endswith("UpperDorset")
    assert prompt(context="【图表标签】\nOptical spectra").endswith("UpperDorset")
    assert prompt(context="【正文】\nGeology").endswith("UpperDorset")
    assert prompt(terms=[("UpperDorset", "上多塞特")]).endswith("UpperDorset")
    assert prompt("NorthFe²⁺").endswith("NorthFe²⁺")


def test_figure_label_drops_only_an_unprompted_resource_key_and_records_it():
    block = dict(ocr=True, art_label=True, src="Toulouse")
    raw = "图卢兹语Name"
    assert paper_text.polish(block, raw) == "图卢兹"
    assert block["auto"][0][:2] == [raw, "图卢兹"]
    assert paper_text.polish(dict(block, ocr=False), raw) == raw
    assert paper_text.polish(dict(block, src="LanguageName"), raw) == raw
    assert paper_text.polish(block, "图卢兹语") == "图卢兹语"


def test_nir_is_disambiguated_only_with_spectral_support():
    src = "Measurements (i.e., visible or NIR)."
    b = dict(src=src, journal=True, terms=[])
    report = dict(b, src="National inventory report (NIR) visible on screen.", terms=[])
    custom = dict(b, terms=[["NIR", "近红外区"]])
    expanded = dict(b, src="Near-infrared (NIR) spectra.", terms=[])
    paper_text.spectral_terms([b, report, custom, expanded], {})
    assert ["NIR", "近红外"] in b["terms"] and not report["terms"]
    assert not expanded["terms"]
    assert custom["terms"] == [["NIR", "近红外区"]]
    assert academic_pair._scientific(src, b["terms"])[1] == ["近红外"]
    assert academic_pair._scientific(src, [])[1] == ["NIR"]


def test_compact_decoder_separates_footnotes_and_legend_items():
    rows = ["a Source (2001).", "b Number of recorded spectra.", "(Each spectrum uses a reference.)"]
    assert list(academic_pair._segments(" ".join(rows))) == rows
    parts = ["Formula CnH2n+2;", "1, 2—West;", "3—East."]
    assert list(academic_pair._segments(" ".join(parts))) == parts
    assert academic_pair._scientific(parts[0], [])[1] == ["CnH2n+2"]


_OBSERVATIONS = (
    "The specimens lose UV signal intensity upon heating. "
    "PL peaks also decrease in integrated intensity at high temperatures. "
)
_CONCLUSION = "The reduction of UV and enhanced PL peak intensity upon heating may explain this."
_WRONG = "加热时，UV 的减弱以及 PL 峰强度的增强可能解释这一现象。"


def test_modifier_of_signal_is_not_an_independent_direction_of_change():
    src = _OBSERVATIONS + _CONCLUSION
    row = dict(src=src, journal=True)
    assert "并列谱带强度的变化方向" in changes(src, _WRONG)
    result = paper_text.polish(row, _WRONG)
    assert "UV 的减弱以及增强型 PL 峰强度的降低" in result
    assert "可能解释这一现象" in result and row["auto"][0][:2] == [_WRONG, result]
    assert paper_text.polish(row, result) == result
    assert len(row["auto"]) == 1
    for field in ("confirmed", "locked", "conflicts", "preserve"):
        assert paper_text.polish(dict(row, **{field: True}), _WRONG) == _WRONG


@pytest.mark.parametrize(
    "src",
    [
        _CONCLUSION,
        _OBSERVATIONS.replace("UV", "IR") + _CONCLUSION,
        _OBSERVATIONS.replace("also decrease", "increase") + _CONCLUSION,
        _OBSERVATIONS.replace("also decrease", "do not decrease") + _CONCLUSION,
        _OBSERVATIONS.replace("also decrease", "may decrease") + _CONCLUSION,
        _OBSERVATIONS.replace("high temperatures", "room temperature") + _CONCLUSION,
        _OBSERVATIONS + _CONCLUSION.replace("upon heating", "upon cooling"),
        _OBSERVATIONS + _CONCLUSION.replace("The reduction", "No reduction"),
    ],
)
def test_inconclusive_parallel_trends_stay_for_review(src):
    assert paper_text.polish(dict(src=src, journal=True), _WRONG) == _WRONG
    assert "并列谱带强度的变化方向" in changes(src, _WRONG)


def test_separate_experimental_increase_and_already_correct_modifier_are_untouched():
    src = _OBSERVATIONS + _CONCLUSION
    other = src.replace("and enhanced PL", "and increase in PL")
    assert paper_text.polish(dict(src=other, journal=True), _WRONG) == _WRONG
    good = "UV 与增强型 PL 峰强度均随温度升高而下降。"
    assert paper_text.polish(dict(src=src, journal=True), good) == good
    assert "并列谱带强度的变化方向" not in changes(src, good)


def test_retry_only_retains_an_unambiguous_whole_sentence():
    b = dict(
        src="Quartz and garnet were studied using Raman spectroscopy (RS). Pressure was 2 MPa.",
        terms=[("Quartz", "石英"), ("garnet", "石榴石"), ("Raman spectroscopy", "拉曼光谱")],
    )
    old = "使用拉曼光谱（RS）研究了石英和石榴石。压力为4 MPa。"
    new = "采用拉曼光谱研究了所选石英样品的性质。压力为2 MPa。"
    choose = paper_text.retain_sentence_evidence
    assert choose(b, old, new) == "使用拉曼光谱（RS）研究了石英和石榴石。压力为2 MPa。"
    assert choose(b, old.replace("石英", "3 mg石英"), new) == new
    assert choose(b, old.replace("石英", "石英<unk>"), new) == new
    assert choose(b, old.replace("石英", "矿物"), new) == new
    assert choose(b, old.replace("。压", "，压"), new) == new
    assert choose(dict(b, confirmed=True), old, new) == new
    assert choose(dict(b, conflicts=[["Quartz", ["石英", "石英晶体"]]]), old, new) == new
