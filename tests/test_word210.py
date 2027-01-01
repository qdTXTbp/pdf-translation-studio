import json
import uuid
import zipfile
from pathlib import Path

import pymupdf as fitz
import pytest
from defusedxml.ElementTree import fromstring

from studio import library, pipeline, scientific_fonts, store, tasks, worker
from studio import word_reading as word

from .samples import document


def reading_sample(path):
    key = store.create(
        document(path), dict(ocr="off", source="en", target="zh", engine="hy-18", mode="smart")
    )
    attempt = store.start(key, "准备")
    blocks = pipeline.JobRun(key, attempt).prepare()["blocks"]
    store.set_state(key, "待校对", "", attempt)
    b = next(x for x in blocks if not x["preserve"])
    cell = next(x for x in blocks if x.get("cell"))
    store.edit(key, b["id"], "人工修订", "光学性质  2d sin θ = nλ，Fe³⁺ 与 SiO₂，∑𝑥ᵢ²。")
    store.edit(key, cell["id"], "人工修订", "核对表头，保留原值。")
    library.describe(key, "光学材料与矿物结构  /  Optical materials", "10.1234/fixture", "")
    library.annotate(key, b["page"], b["id"], "数据来自原页 <1> & 表格。\n测量条件一致。")
    return key


def test_worker_reading_copy(tmp_path, monkeypatch):
    key = reading_sample(tmp_path / "实验.pdf")
    monkeypatch.setattr(pipeline, "Engine", lambda *a: pytest.fail("must not run model"))
    before = store.job(key)
    result = worker.execute(
        dict(op="docx", source_job=key, revision=before["revision"], destination=str(tmp_path)),
        lambda *a: None,
        lambda: False,
    )
    path = Path(result["saved_docx"])
    assert store.job(key) == before
    assert path.suffix == ".docx" and not list(tmp_path.glob("*.part"))
    with zipfile.ZipFile(path) as z, fitz.open(store.original(key)) as doc:
        assert not z.testzip()
        body = z.read("word/document.xml")
        tree = fromstring(body)
        text = "".join(n.text or "" for n in tree.iter("{" + word.W + "}t"))
        for part in (
            "核对表头",
            "已确认",
            "<1> & 表格。",
            "∑𝑥ᵢ²",
            "Fe³⁺",
            "SiO₂",
            before["sha"],
            "10.1234/fixture",
        ):
            assert part in text
        assert "图表批注" not in text
        assert str(tmp_path) not in text and "STIX Two Math" in body.decode()
        assert all(x["id"] in text for x in store.record(key)["blocks"])
        assert len(list(tree.iter("{" + word.DRAW + "/main}blip"))) == len(doc)
        for i, p in enumerate(doc, 1):
            k = min(3, 2020 / max(p.rect.width, p.rect.height))
            assert p.get_pixmap(matrix=fitz.Matrix(k, k)).tobytes("png") == z.read(f"word/media/p{i}.png")
        table = fromstring(z.read("word/fontTable.xml"))
        for i, e in enumerate(table):
            u = uuid.UUID(e[0].get("{" + word.W + "}fontKey"))
            header = z.read(f"word/fonts/font{i}.odttf")
            original = scientific_fonts.verified(scientific_fonts.FILES[i])
            assert header[:32] == bytes(a ^ b for a, b in zip(original[:32], u.bytes[::-1] * 2))
            assert header[32:] == original[32:]
        assert not any(b"External" in z.read(x) for x in z.namelist() if x.endswith(".rels"))
    result = [json.loads(s) for s in library.exchange(key, tmp_path, "jsonl").read_text("utf8").splitlines()]
    assert any(row["status"] == "已确认" and "核对表头" in row["translation"] for row in result)


def test_word_no_partial_copy_on_cancel_stale_or_oversize(tmp_path, monkeypatch):
    key = reading_sample(tmp_path / "read.pdf")
    rev = store.job(key)["revision"]
    stopped = []
    with pytest.raises(InterruptedError):
        word.export(key, tmp_path, rev, lambda *args: stopped.append(True), lambda: bool(stopped))
    with pytest.raises(ValueError, match="变更"):
        word.export(key, tmp_path, rev - 1)
    monkeypatch.setattr(word, "MAX_OUTPUT", 30)
    with pytest.raises(ValueError, match="过大"):
        word.export(key, tmp_path, rev)
    assert not list(tmp_path.glob("*.part")) and not list(tmp_path.glob("*.docx"))
    assert rev == store.job(key)["revision"]


def test_pure_export_cancel_keeps_job_and_prevents_double_start(tmp_path, qtbot, monkeypatch):
    key = reading_sample(tmp_path / "read.pdf")
    before = store.job(key)
    q = tasks.Queue()
    monkeypatch.setattr(q, "advance", lambda: None)
    q.append(dict(op="docx", source_job=key))
    assert q.busy(key) and q.computing()
    with pytest.raises(ValueError):
        q.append(dict(op="translate", job=key))
    q.cancel(key)
    assert not q.busy(key) and not q.waiting and store.job(key) == before
    xml = fromstring(f'<root xmlns:w="{word.W}">' + word._p("\x01") + "</root>")
    assert "".join(xml.itertext()) == "⟦U+0001⟧"
    assert "<w:bidi/>" in word._p("أهلا")
