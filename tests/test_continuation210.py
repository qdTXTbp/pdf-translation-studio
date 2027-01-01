from copy import deepcopy

import pymupdf as fitz
import pytest

from studio import layout
from studio.documents import parse
from studio.paths import digest
from studio.quality import accept

from .samples import document


@pytest.mark.parametrize(
    "mode,policy,enabled",
    [
        ("smart", "inherit", True),
        ("smart", "strict", True),
        ("smart", "inherit", False),
        ("strict", "inherit", True),
    ],
)
def test_every_layout_gets_visible_supplements(tmp_path, mode, policy, enabled):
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
    accept(table, "保留原表并另列译文")
    before = deepcopy(record)
    folder, m = layout.render(src, record, tmp_path, 7, mode, continuation=enabled)
    assert record == before and sha == digest(src)
    assert {first["id"], table["id"]} <= set(m["overflow_blocks"])
    for spec in m["outputs"].values():
        orig = spec["origins"]
        assert orig[-1] == 1 and orig.count(1) == 1
        parts = spec["locations"][first["id"]]
        assert spec["locations"][table["id"]][0]["method"] == "legend"
        with fitz.open(folder / spec["file"]) as doc:
            assert doc.get_toc()[-1][2] == len(doc)
            assert any(link.get("page") == len(doc) - 1 for link in doc[0].get_links())
            assert len(doc) > 3 and set(orig[:-1]) == {0}
            assert parts[-1]["method"] == "anchor" and parts[-1]["page"] == 0
            assert all(
                x["method"] == "continuation" and x["origin_rect"] == first["rect"] for x in parts[:-1]
            )
            assert any(link.get("page") == 0 for link in doc[parts[0]["page"]].get_links())
            assert sum(p.get_text().count("唯一的译段结尾") for p in doc) == 1
            assert spec["coverage"]["expected"] == spec["coverage"]["visible"]
            assert not m["warnings"] and not m["draft"]
            assert not any(list(p.annots()) for p in doc)
            assert any("保留原表并另列译文" in p.get_text() for p in doc)
