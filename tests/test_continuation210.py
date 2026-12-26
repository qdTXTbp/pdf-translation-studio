from copy import deepcopy

import pymupdf as fitz
import pytest

from studio import layout
from studio.documents import parse
from studio.paths import digest
from studio.quality import accept

from .samples import document


@pytest.mark.parametrize(
    "mode,policy,enabled,expected",
    [
        ("smart", "inherit", True, True),
        ("smart", "strict", True, False),
        ("smart", "inherit", False, False),
        ("strict", "inherit", True, False),
    ],
)
def test_only_eligible_prose_gets_supplements(tmp_path, mode, policy, enabled, expected):
    src = document(tmp_path / "article.pdf")
    sha = digest(src)
    record = parse(src, "off")
    record["pages"][0]["policy"] = policy
    for b in record["blocks"]:
        if not b.get("preserve"):
            accept(b, "科研译文")
    first = next(b for b in record["blocks"] if not b["preserve"])
    table = next(b for b in record["blocks"] if b.get("cell"))
    accept(first, "晶体光学与成分对比 𝛼 + 𝑦 = 3 Å。" * 224 + "唯一的译段结尾")
    accept(table, "表格批注，禁止在原表中替换")
    before = deepcopy(record)
    folder, m = layout.render(src, record, tmp_path, 7, mode, continuation=enabled)
    assert record == before and sha == digest(src)
    assert bool(m["overflow_blocks"]) == expected
    for spec in m["outputs"].values():
        orig = spec["origins"]
        assert orig[-1] == 1 and orig.count(1) == 1
        parts = spec["locations"][first["id"]]
        assert spec["locations"][table["id"]][0]["method"] == "note"
        with fitz.open(folder / spec["file"]) as doc:
            assert doc.get_toc()[-1][2] == len(doc)
            assert any(link.get("page") == len(doc) - 1 for link in doc[0].get_links())
            if expected:
                assert len(doc) > 3 and set(orig[:-1]) == {0}
                assert parts[-1]["method"] == "anchor" and parts[-1]["page"] == 0
                assert all(
                    x["method"] == "continuation" and x["origin_rect"] == first["rect"] for x in parts[:-1]
                )
                assert any(link.get("page") == 0 for link in doc[parts[0]["page"]].get_links())
                assert sum(p.get_text().count("唯一的译段结尾") for p in doc) == 1
                assert spec["coverage"]["expected"] == spec["coverage"]["visible"]
                assert not m["warnings"] and not m["draft"]
            else:
                assert len(doc) == 2 and parts[0]["method"] == "note"
                assert spec["coverage"]["visible"] < spec["coverage"]["expected"]
                assert any(first["text"] == a.info["content"] for a in doc[0].annots())
