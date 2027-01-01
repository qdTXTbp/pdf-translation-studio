import pytest

from studio import termio as io
from studio import vocabulary as v
from studio.settings import preferences, remember, snapshot

ENTRY = dict(
    zip(io.FIELDS, ["source,\nterm", "翻訳", "ja", "en", "出版", "name | alias", "多行\n备注", "自建词表"])
)


@pytest.mark.parametrize("ext", io.FORMATS)
def test_term_roundtrip(ext, tmp_path):
    path = tmp_path / ("多语种." + ext)
    io.export(path, [ENTRY])
    assert io.read_table(path).entries() == ([ENTRY], [])


@pytest.mark.parametrize("ext", io.FORMATS)
def test_malformed(ext, tmp_path):
    path = tmp_path / ("malformed." + ext)
    path.write_bytes(b'"\x00\x91')
    try:
        table = io.read_table(path)
        good, bad = table.entries()
        assert not good
    except Exception as exc:
        assert type(exc).__name__ in {
            "ValueError",
            "UnicodeDecodeError",
            "BadZipFile",
            "ParseError",
            "Error",
            "JSONDecodeError",
        }


def test_bilingual_field_selection_and_bad_rows(tmp_path):
    path = tmp_path / "mapping.txt"
    path.write_text("中文词,foreign,source language\n泥沙,sediment,en\n,missing,en\n", encoding="gb18030")
    table = io.read_table(path, header=True, encoding="gb18030", sep=",")
    rows, bad = table.entries(mapping={"source": 1, "target": 0, "src_lng": 2}, target="zh", domain="地学")
    assert len(rows) == 1 and rows[0]["source"] == "sediment" and rows[0]["target"] == "泥沙"
    assert bad[0][0] == 3


def test_xlsx_sheets_and_leading_zero(tmp_path):
    from openpyxl import Workbook

    book = Workbook()
    ws = book.create_sheet("术语")
    ws.append(["标题"])
    ws.append(["原文", "译文", "目标语言"])
    ws.append([7, "编号", "zh"])
    ws["A3"].number_format = "0000"
    path = tmp_path / "numbers.xlsx"
    book.save(path)
    assert io.read_table(path, sheet=1, start=2).entries()[0][0]["source"] == "0007"


def test_tbx_multiple_languages(tmp_path):
    path = tmp_path / "多语.tbx"
    path.write_text(
        """<tbx xmlns="urn:iso:std:iso:30042:ed-2"><text><body>
    <conceptEntry id="abc"><langSec xml:lang="en"><termSec><term>sample</term></termSec></langSec>
    <langSec xml:lang="zh-Hans"><termSec><term>样本</term></termSec></langSec>
    <langSec xml:lang="fr"><termSec><term>échantillon</term></termSec></langSec>
    </conceptEntry></body></text></tbx>""",
        encoding="utf8",
    )
    assert len(io.read_table(path).entries()[0]) == 2
    assert io.read_table(path, source="fr", target="zh").entries()[0][0]["source"] == "échantillon"


def test_merge_and_undo():
    key, stat = v.commit("自建一", [ENTRY, ENTRY])
    assert stat["duplicates"] == 1 and stat["added"] == 1
    another = {**ENTRY, "target": "和訳"}
    _, s = v.commit("自建一", [another], key, "skip")
    assert len(s["conflicts"]) == 1 and s["added"] == 0
    v.commit("自建一", [another], key, "both")
    assert len(v.libraries()[key]["terms"]) == 2
    v.undo()
    assert v.libraries()[key]["terms"] == [ENTRY]
    v.commit("自建一", [another], key, "incoming")
    assert v.libraries()[key]["terms"] == [another]


def test_modes_and_conflicts():
    libs = v.builtins()
    assert len(libs) == 38 and sum(len(v["terms"]) for v in libs.values()) == 2745
    minerals = [{"src": "Coexisting amphiboles, biotites and olivines."}]
    v.Matcher(libs, "zh").assign(minerals, "auto")
    for english, chinese in (("amphiboles", "角闪石"), ("biotites", "黑云母"), ("olivines", "橄榄石")):
        assert [english, chinese] in minerals[0]["terms"]
    terms_211 = [t for t in libs["earth"]["terms"] if t["origin"] == "内置 · v2.1.1"]
    names = {t["source"].casefold(): t["target"] for t in terms_211}
    assert len(names) == len(terms_211) == 19
    assert names["pyrrhotite"] == "磁黄铁矿" and names["integrated intensity"] == "积分强度"
    assert names["peak intensity"] == "峰值强度" and names["fluid inclusions"] == "流体包裹体"
    additions = [t for t in libs["earth"]["terms"] if t["origin"] == "内置 · v2.1.0"]
    assert len(additions) == 25 and len({t["source"] for t in additions}) == 25
    assert dict((t["source"], t["target"]) for t in additions)["liguowuite"] == "李氏钨矿"
    matcher = v.Matcher(libs, "zh")
    data = [
        dict(src=t)
        for t in [
            "Annual precipitation in the rain storm.",
            "Precipitation in the alloy after aging.",
            "Precipitation",
        ]
    ]
    matcher.assign(data, "auto")
    assert ["precipitation", "降水"] in data[0]["terms"]
    assert ["Precipitation", "沉淀"] in data[1]["terms"]
    assert data[2]["conflicts"]
    matcher.assign(data, "assist", ["materials"])
    assert ["precipitation", "沉淀"] in data[0]["terms"]
    matcher.assign(data, "manual", ["earth", "materials"])
    assert ["Precipitation", "降水"] in data[1]["terms"]
    matcher.assign(data, "manual", [])
    assert not any(b["terms"] or b["conflicts"] for b in data)
    matcher = v.Matcher(libs, "en")
    matcher.assign(data, "auto")
    assert not any(b["terms"] for b in data)


def test_empty_manually_stays_empty():
    pref = preferences()
    pref.update(vocabulary="manual", manual=[], selected=["earth"])
    remember(pref)
    assert snapshot(preferences())["selected"] == []
    pref.update(vocabulary="auto")
    remember(pref)
    p = preferences()
    p["vocabulary"] = "manual"
    assert snapshot(p)["selected"] == []


def test_cell_context_disambiguates_without_copying_other_measurements(tmp_path):
    from studio.documents import parse
    from studio.pipeline import configure
    from studio.quality import review_result

    from .samples import document

    doc = parse(document(tmp_path / "sheet.pdf"))
    configure(doc, dict(engine="argos-en-zh", target="zh", vocabulary="auto"))
    b = next(v for v in doc["blocks"] if v["src"] == "Uniform")
    assert "0.25" not in b["context"] and "Observation" in b["context"]
    assert b["exact_term"] == "均匀"
    review_result(b, "制服")
    assert b["text"] == "均匀" and b["auto"][-1][0] == "制服"
    review_result(b, "制服 25")
    assert b["pending"] == "制服 25" and b["text"] == "均匀"
    casual = dict(src="A new uniform was provided.")
    v.Matcher(v.builtins(), "zh").assign([casual], "auto")
    assert not casual.get("exact_term") and all(a.lower() != "uniform" for a, _ in casual["terms"])
