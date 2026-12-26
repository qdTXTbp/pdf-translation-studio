import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QUrl

from studio import library, pipeline, reading, store, theme, worker
from tests.test_desktop import window
from tests.test_tasks import Fake, create, run


def test_private_cleanup_keeps_regular_workspace(tmp_path):
    (tmp_path / "settings.json").write_bytes(b"regular profile")
    env = dict(os.environ, PTS_HOME=str(tmp_path), QT_QPA_PLATFORM="offscreen")
    env.pop("PTS_PRIVATE_BASE", None)
    code = """
import os
from pathlib import Path
from studio.private import session
base=Path(os.environ["PTS_HOME"])
with session() as p:
    from studio import credentials,settings,resources,worker,store
    from studio.paths import HOME,RESOURCE_HOME
    assert HOME==p and RESOURCE_HOME==base
    assert settings.preferences()["strict_offline"] and not settings.preferences()["auto_check"]
    assert credentials.get("https://example.com")==""
    store.initialize()
    settings.remember(dict(settings.defaults(),strict_offline=False))
    assert settings.preferences()["strict_offline"]
    assert (p/"library.sqlite3").is_file()
    (p/"jobs"/"private-marker").write_bytes(b"private")
    for f in [lambda:credentials.put("https://example.com",""),lambda:resources.remove("hy-18"),
              lambda:worker.execute(dict(op="software"),lambda *_:None,lambda:False)]:
        try:f()
        except ValueError:pass
        else:raise RuntimeError("privacy gate failed")
assert not p.exists() and Path(os.environ["PTS_HOME"])==base
"""
    subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        env=env,
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=60,
    )
    assert (tmp_path / "settings.json").read_bytes() == b"regular profile"


def test_safe_reading_pairs_and_difference():
    b = dict(
        id="p-22",
        src="First sentence. Second sentence.",
        text="只有一句。",
        pending="<img src='http://example.org'>",
    )
    html = reading.sheet([b], "p-22", "sentences", theme.LIGHT)
    assert "整段对照" in html and "block:p-22" in html
    html = reading.sheet([b], "p-22", "changes", theme.LIGHT)
    assert "<img" not in html and "候选" in html
    assert "<s" in html and "<u" in html


def test_native_reading_and_library(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    key = create(tmp_path)
    run(key)
    library.describe(key, "Optical properties", "10.001/test", "")
    w = window(qtbot)
    w.go("history")
    history = w.pages["history"]
    for query, n in [("properties", 1), ("10.001", 1), (store.job(key)["sha"][:20], 1), ("other", 0)]:
        history.query.setText(query)
        assert len(history.jobs) == n
    record = worker.inspect_files([store.job(key)["source"]])[0]
    assert record["thumb"]
    w.home.records = [record]
    w.home._display()
    assert not w.home.files.item(0).icon().isNull()
    w.review_job(key)
    r = w.pages["review"]
    for mode in ("sentences", "changes"):
        r.view.choose(mode)
        r.sync_view()
        assert r.text_sheet.isVisible() and r.panes.isHidden()
        assert "设计原则" in r.text_sheet.toPlainText()
        bid = next(iter(r.blocks))
        r.text_sheet.anchorClicked.emit(QUrl("block:" + bid))
        assert r.current == bid
    r.view.choose("both")
    r.sync_view()
    assert not r.panes.isHidden() and r.text_sheet.isHidden()


def test_correction_not_lost_in_split(monkeypatch, tmp_path):
    from studio import structure

    monkeypatch.setattr(pipeline, "Engine", Fake)
    key = create(tmp_path)
    run(key)
    rev = store.job(key)["revision"]
    bid = store.record(key)["blocks"][0]["id"]
    merged = structure.revise(key, 0, rev, "合并下段", bid)
    edited = structure.revise(
        key, 0, rev + 1, "更正原文", merged, src="Corrected text for the merged paragraph."
    )
    with pytest.raises(ValueError, match="原文更正"):
        structure.revise(key, 0, rev + 2, "拆分", edited, src="1")
    assert store.record(key)["blocks"][0]["src"].startswith("Corrected")


def test_term_unification_is_preview_only_and_reversible(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    key = create(tmp_path)
    run(key)
    rev = store.job(key)["revision"]
    rows = store.record(key)["blocks"]
    preview = library.term_preview(rows, "design", "设计", "构造")
    assert len(preview) == 2 and not any(r["skip"] for r in preview)
    assert library.propose_terms(key, rev, "design", "设计", "构造", [r["id"] for r in preview]) == 2
    updated = store.record(key)["blocks"]
    assert all(b["text"] == "设计原则" and b["pending"] == "构造原则" for b in updated[:2])
    assert all(r["skip"] for r in library.term_preview(updated, "design", "设计", "构造"))
    store.undo(key)
    assert store.record(key)["blocks"] == rows
    store.edit(key, rows[0]["id"], "人工修订", "设计原则")
    current = store.job(key)["revision"]
    with pytest.raises(ValueError):
        library.propose_terms(key, current, "design", "设计", "构造", [r["id"] for r in preview])
    assert not store.record(key)["blocks"][1].get("pending")
    assert library.term_preview(rows, "design", "设计", "增加 3 mg")[0]["skip"]
    assert library.term_preview(rows, "des", "设计", "构造") == []


def test_device_selection_and_cpu_fallback(monkeypatch):
    from studio import device, engines

    rows = device.devices(
        "Available devices:\n Vulkan0: AMD Radeon (12000 MiB, 9100 MiB free)\n Vulkan1: NVIDIA GPU (12288 MiB, 10240 MiB free)",
        "llama-vulkan",
    )
    assert device.choose(rows, -1, 7000, 99, 4096, 2, "f16")["id"] == "Vulkan1"
    assert device.choose(rows, 0, 1300, 8, 4096, 1, "q8_0")["id"] == "Vulkan0"
    with pytest.raises(device.DeviceError):
        device.choose(rows, 2, 1300, 8, 4096, 1, "f16")
    with pytest.raises(device.DeviceError):
        device.choose(rows, -1, 8100, 99, 8192, 4, "f16")
    attempts = []

    class TestServer:
        def __init__(self, model, runtime, *_):
            attempts.append(runtime)
            if runtime != "llama-cpu":
                raise device.DeviceError("显存不足")
            self.label = self.device = "CPU"
            self.endpoint = "http://127.0.0.1:1234/v1"
            self.auth = ""

        def close(self):
            pass

    monkeypatch.setattr(engines, "LocalServer", TestServer)
    opts = dict(engine="hy-18", runtime="llama-vulkan", target="zh")
    with pytest.raises(device.DeviceError), engines.Engine(opts):
        pass
    with engines.Engine(dict(opts, cpu_fallback=True)) as e:
        assert "显存不足" in e.server.label and e.settings["active_device"] == "CPU"
    assert attempts == ["llama-vulkan", "llama-vulkan", "llama-cpu"]


def test_memory_conflicts_are_not_strict_matches(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    key = create(tmp_path)
    run(key)
    row = store.record(key)["blocks"][0]
    prefs = store.job(key)["settings"]
    for name in ("设计方案", "设计原则"):
        library.add(
            [(key, library.pair(prefs), prefs["genre"], library.context(row), row["src"], name, "人工确认")]
        )
    hits = library.candidates(key, prefs, row)
    assert len(hits) == 2 and all(r["conflict"] and not r["exact"] for r in hits)


def test_documented_memory_exchange_example(tmp_path):
    import xml.etree.ElementTree as ET
    from pathlib import Path

    from studio import library

    sample = Path(__file__).resolve().parents[1] / "docs" / "templates" / "example.tmx"
    assert library.import_tmx(sample, "示例")[0] == 2
    assert library.import_tmx(sample, "示例")[0] == 0
    target = tmp_path / "memory.tmx"
    library.export_tmx(
        target, [dict(domain="地球科学", context="", pair="en|zh", src="cordierite", tgt="堇青石")]
    )
    xml = ET.parse(target)
    assert xml.find("header").get("o-tmf") == "PTS"
    assert xml.find("body/tu/tuv/seg").text == "cordierite"
    assert library.import_tmx(target, "示例")[0] == 1
