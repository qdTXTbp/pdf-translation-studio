import os
import subprocess
import sys
from pathlib import Path

import pytest

from studio import credentials, engines, maintenance, migration, pipeline, settings, store, vocabulary
from studio.paths import HOME, digest, save

from .samples import short
from .test_tasks import Fake, create, run


def test_backup_restores_distinct_revisions(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    prefs = settings.defaults()
    prefs.update(theme="dark", secret="TEST_SECRET_IGNORE")
    settings.remember(prefs)
    key = create(tmp_path)
    job = run(key)
    second = store.record(key)["blocks"][1]
    store.edit(key, second["id"], "人工修订", "第二段定稿")
    job.export()
    vocabulary.commit("用户词表", [dict(source="typography", target="排版")])
    info = maintenance.snapshot(tmp_path)
    root = Path(info["path"])
    assert info["tasks"] == 1 and info["editions"] == 2
    assert not any((root / name).exists() for name in ["models", "engines", "cache", "logs"])
    assert "TEST_SECRET_IGNORE" not in (root / "settings.json").read_text("utf8")
    assert digest(root / "jobs" / key / "original.pdf") == store.job(key)["sha"]
    # Start in a separate profile and re-export without a model.
    code = """from studio import store,settings,vocabulary,pipeline
store.initialize(True)
j=store.all_jobs()[0]
k=j['id']
assert settings.preferences()['theme']=='dark'
assert any(v['name']=='用户词表' for v in vocabulary.libraries().values())
assert len(store.editions(k))==2
assert store.record(k)['blocks'][1]['text']=='第二段定稿'
pipeline.JobRun(k,store.start(k,'试排')).export('reading','paragraph')
assert len(store.editions(k))==3 and store.job(k)['calls']==j['calls']
"""
    subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        env={**os.environ, "PTS_HOME": str(root)},
        check=True,
        timeout=35,
    )
    assert len(store.editions(key)) == 2
    with pytest.raises(ValueError):
        maintenance.snapshot(HOME)
    with pytest.raises(InterruptedError):
        maintenance.snapshot(tmp_path, stop=lambda: True)
    assert len(list(tmp_path.glob("译稿备份-*"))) == 1


def test_backup_does_not_publish_broken_edition(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    key = create(tmp_path)
    run(key)
    path, manifest = store.products(key)
    (path / "dual.pdf").write_bytes(b"broken")
    with pytest.raises(ValueError, match="核验"):
        maintenance.snapshot(tmp_path)
    assert not list(tmp_path.glob("译稿备份-*"))


def test_preview_trim_and_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setattr(maintenance, "HOME", tmp_path)
    folder = tmp_path / "cache"
    folder.mkdir()
    p = folder / ("p-" + "3" * 64 + ".png")
    for name in [p.name, "p-arbitrary.png", "model.partial", "x.request"]:
        (folder / name).write_bytes(b"test")
    assert maintenance.trim_previews(0, p) == 0
    assert maintenance.trim_previews(0) == 4
    assert len(list(folder.iterdir())) == 3
    save(tmp_path / "logs" / "a.json", dict(type="OSError", extra="do not include a snippet"))
    save(tmp_path / "logs" / "b.json", dict(type="never log this text"))
    value = maintenance.diagnostics()
    assert value["errors"] == {"Other": 1, "OSError": 1}
    assert "do not include" not in str(value) and "never log" not in str(value)


def test_local_only_precedes_any_auth_or_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Network and credentials must not be used")

    settings.remember(dict(settings.defaults(), local_only=True))
    monkeypatch.setattr(credentials, "get", forbidden)
    monkeypatch.setattr(engines.httpx, "Client", forbidden)
    with pytest.raises(ValueError, match="本机"):
        with engines.Engine(
            dict(engine="openai", endpoint="https://example.org/v1", model="test", target="zh")
        ):
            pass


def test_legacy_readonly_import_and_deduplication(tmp_path, monkeypatch):
    legacy = tmp_path / "v1"
    original = short(legacy / "out" / "example.pdf")
    sha = digest(original)
    save(
        legacy / "config.json",
        {
            "params": {"model": "demo", "lang_out": "en", "base_url": "https://example.org/v1", "qps": 4},
            "api_key": "dummy-test-only",
        },
    )
    (legacy / "glossary").mkdir()
    (legacy / "glossary" / "example.csv").write_text("source,target\nstarter,启用项\n", encoding="utf8")
    saved = {}
    monkeypatch.setattr(credentials, "get", lambda url: saved.get(url))
    monkeypatch.setattr(credentials, "put", lambda url, k: saved.update({url: k}))
    data = dict(root=str(legacy), secret=True, settings=True, terms=True, history=True)
    a = migration.migrate(data, lambda *a: None, lambda: False)
    assert a == dict(files=1, terms=1, skipped=0, key=True)
    assert settings.preferences()["target"] == "en"
    assert saved["https://example.org/v1"] == "dummy-test-only"
    assert "dummy-test-only" not in settings.FILE.read_text("utf8")
    b = migration.migrate(data, lambda *a: None, lambda: False)
    assert b["skipped"] == 2 and not b["key"]
    task = store.all_jobs()[0]
    assert task["readonly"] and task["page_count"] == 1
    assert digest(original) == sha == digest(store.original(task["id"]))
    with pytest.raises(ValueError, match="只读"):
        store.edit(task["id"], "any", "人工修订", "不能修改")


def test_failed_migration_rolls_back(tmp_path, monkeypatch):
    legacy = tmp_path / "v1"
    original = short(legacy / "out" / "example.pdf")
    sha = digest(original)
    save(legacy / "config.json", {"params": {"model": "test", "lang_out": "en"}, "api_key": "test-no-store"})
    (legacy / "glossary").mkdir()
    (legacy / "glossary" / "mine.csv").write_text("source,target\ntest,测试\n", encoding="utf8")
    monkeypatch.setattr(credentials, "get", lambda url: "")

    def denied(*a):
        raise ValueError("simulated credential failure")

    monkeypatch.setattr(credentials, "put", denied)
    with pytest.raises(ValueError, match="simulated"):
        migration.migrate(
            dict(root=legacy, secret=True, settings=True, terms=True, history=True),
            lambda *a: None,
            lambda: False,
        )
    assert not store.all_jobs() and settings.preferences()["target"] == "zh"
    assert len(vocabulary.libraries()) == 38
    assert digest(original) == sha
