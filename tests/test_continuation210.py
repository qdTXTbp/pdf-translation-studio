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
def test_legacy_supplement_setting_cannot_add_pages(tmp_path, mode, policy, enabled):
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
    accept(table, "同页内的表头")
    before = deepcopy(record)
    folder, m = layout.render(src, record, tmp_path, 7, mode, continuation=enabled)
    assert record == before and sha == digest(src)
    assert m["page_locked"] and not m["continuation"] and m["partial"] and m["draft"]
    assert m["overflow_blocks"] == [first["id"]]
    item = next(t for t in m["inventory"]["items"] if t["block"] == first["id"])
    assert item["translation"] == first["text"]
    for spec in m["outputs"].values():
        assert spec["origins"] == [0, 1]
        assert spec["locations"][table["id"]][0]["method"] == "replace"
        assert spec["locations"][first["id"]][0]["method"] == "overflow"
        assert len(spec["coverage"]["details"]) == 1
        assert spec["coverage"]["details"][0]["block"] == first["id"]
        with fitz.open(folder / spec["file"]) as doc:
            assert len(doc) == 2
            assert doc.get_toc()[-1][2] == 2
            assert any(link.get("page") == 1 for link in doc[0].get_links())
            assert not any(list(p.annots()) for p in doc)
            assert "同页内的表头" in doc[0].get_text()
            assert "唯一的译段结尾" not in "".join(p.get_text() for p in doc)
            assert first["src"] in doc[0].get_text()
