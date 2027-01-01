import base64
import hashlib
import zipfile

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio import VERSION, settings, updater, updates
from studio.paths import read, save

MAJOR, MINOR, PATCH = updates.version(VERSION)[:3]
NEXT = f"{MAJOR}.{MINOR}.{PATCH + 1}"


@pytest.fixture()
def signing(monkeypatch, tmp_path):
    k = Ed25519PrivateKey.generate()
    monkeypatch.setattr(updates.trust, "KEYS", {"isolated": k.public_key().public_bytes_raw().hex()})
    monkeypatch.setattr(updates, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(updates, "STATE", tmp_path / "cache" / "state.json")
    monkeypatch.setattr(updater, "RECEIPT", tmp_path / "txn.json")

    def sign(v=NEXT, payload=b"verified", **extra):
        data = dict(
            version=v,
            product="PDFTranslationStudio",
            channel="preview" if "-" in v else "stable",
            platform="windows-x64",
            schema=2,
            artifacts={
                kind: dict(
                    url=updates.artifact(v, kind)[1],
                    size=len(payload),
                    sha256=hashlib.sha256(payload).hexdigest(),
                )
                for kind in ("portable", "setup")
            },
        )
        data.update(extra)
        return dict(
            signed=data,
            key="isolated",
            signature=base64.b64encode(k.sign(updates.canonical(data))).decode("ascii"),
        )

    return sign


def test_channels(signing):
    updates.verify_manifest(signing())
    with pytest.raises(ValueError):
        updates.verify_manifest(signing(VERSION))
    preview = signing("2.2.0-beta.2")
    updates.verify_manifest(preview, "preview")
    with pytest.raises(ValueError):
        updates.verify_manifest(preview, "stable")
    assert (
        updates.version("2.10.0")
        > updates.version("2.9.0")
        > updates.version("2.9.0-rc.11")
        > updates.version("2.9.0-rc.2")
    )
    with pytest.raises(ValueError):
        updates.verify_manifest(signing("2.0.3"))
    with pytest.raises(ValueError):
        updates.verify_manifest(signing(platform="windows-arm64"))
    with pytest.raises(ValueError):
        updates.verify_manifest(signing(schema=3))
    with pytest.raises(ValueError):
        updates.verify_manifest(signing(artifacts={}))
    with pytest.raises(ValueError):
        updates.verify_manifest(signing(channel="preview"))


def test_tampering_and_revocation(signing, monkeypatch):
    doc = signing()
    doc["signed"]["artifacts"]["setup"]["url"] = "https://example.org/test"
    with pytest.raises(ValueError):
        updates.verify_manifest(doc)
    with pytest.raises(ValueError):
        updates.verify_manifest(signing(artifacts=doc["signed"]["artifacts"]))
    with pytest.raises(ValueError):
        updates.verify_manifest(dict(signing(), signature="broken"))
    monkeypatch.setattr(updates.trust, "REVOKED", {"isolated"})
    with pytest.raises(ValueError):
        updates.verify_manifest(signing())


def test_discover(signing):
    data = [
        dict(tag_name="v2.0.3"),
        dict(tag_name="v2.1.1"),
        dict(tag_name="v2.3.0-rc.2", prerelease=True),
        dict(tag_name="v4.0.0", draft=True),
    ]

    def fetch(req):
        if str(req.url).startswith(updates.API):
            return httpx.Response(200, json=data)
        return httpx.Response(200, json=signing("2.3.0-rc.2" if "rc" in req.url.path else "2.1.1"))

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        assert updates.discover(client, "stable", "2.1.0")["signed"]["version"] == "2.1.1"
        assert updates.discover(client, "stable", "2.1.1") is None
        assert updates.discover(client, "preview")["signed"]["version"] == "2.3.0-rc.2"
        assert updates.discover(client, "preview", "5.0.0") is None


def test_offline(signing, monkeypatch, tmp_path):
    opts = settings.defaults()
    opts["strict_offline"] = True
    settings.remember(opts)
    monkeypatch.setattr(updates, "client", lambda: pytest.fail("network access"))
    with pytest.raises(ValueError):
        updates.operation({}, lambda *_: None, lambda: False)
    path = tmp_path / "offline.zip"
    path.write_bytes(b"verified")
    dest = updates.obtain(signing(), "stable", "portable", lambda *_: None, lambda: False, path)
    assert dest.read_bytes() == b"verified"
    dest.write_bytes(b"tampered")
    with pytest.raises(ValueError):
        updates.obtain(signing(), "stable", "portable", lambda *_: None, lambda: False, path)


def test_interrupted_and_resume(tmp_path, monkeypatch, signing):
    data = b"x" * 300000
    doc = signing(payload=data)
    spec = doc["signed"]["artifacts"]["portable"]
    updates.CACHE.mkdir()
    dest = updates.CACHE / updates.artifact(doc["signed"]["version"], "portable")[0]
    dest.with_suffix(".partial").write_bytes(data[:6000])
    save(
        dest.with_suffix(".resume"),
        dict(sha=spec["sha256"], size=len(data), validator="v1", origin=spec["url"]),
    )

    def respond(req):
        assert req.headers["Range"] == "bytes=6000-" and req.headers["If-Range"] == "v1"
        return httpx.Response(
            206, headers={"content-range": "bytes 6000-299999/300000", "etag": "v1"}, content=data[6000:]
        )

    monkeypatch.setattr(updates, "client", lambda: httpx.Client(transport=httpx.MockTransport(respond)))
    assert updates.obtain(doc, "stable", "portable", lambda *_: None, lambda: False).read_bytes() == data
    with pytest.raises(ValueError):
        updates.check_url(httpx.Request("GET", "https://github.com.example.org/redirect"))


def sample_tree(path, text):
    (path / "_internal").mkdir(parents=True)
    (path / "_internal" / "app.dll").write_bytes(text)
    (path / updater.EXE).write_bytes(text)
    (path / "release-proof.json").write_bytes(text)


@pytest.mark.parametrize("outcome", ["pass", "fail", "io"])
def test_rollback_on_failed_first_start(signing, tmp_path, outcome):
    app, stage, root = tmp_path / "app", tmp_path / "stage", tmp_path / "transaction"
    root.mkdir()
    sample_tree(app, b"old")
    sample_tree(stage, b"new")
    (app / "研究笔记.txt").write_text("safe")

    def probe(path):
        if outcome == "io":
            raise PermissionError()
        return outcome == "pass"

    if outcome == "pass":
        updater.switch(app, stage, root, {}, probe)
        assert (app / updater.EXE).read_bytes() == b"new"
        assert (root / "previous" / updater.EXE).read_bytes() == b"old"
    else:
        with pytest.raises((ValueError, OSError)):
            updater.switch(app, stage, root, {}, probe)
        assert (app / updater.EXE).read_bytes() == b"old"
        assert read(updater.RECEIPT)["phase"] == "restored"
    assert (app / "研究笔记.txt").read_text() == "safe"


def test_untrusted_zip(tmp_path):
    p = tmp_path / "file.zip"
    with zipfile.ZipFile(p, "w") as archive:
        archive.writestr("PDFTranslationStudio/_internal/../../outside", "bad")
    with pytest.raises(ValueError):
        updater.unpack(p, tmp_path / "stage")
    assert not (tmp_path / "outside").exists()


def test_partial_switch_recoverable(signing, tmp_path):
    app, stage, root = (
        tmp_path / "app",
        tmp_path / "stage",
        tmp_path / ".pts-update-00000000000000000000000000000001",
    )
    root.mkdir()
    sample_tree(app, b"old")
    sample_tree(stage, b"new")
    log = dict(phase="switching", previous=updater.tree(app), next=updater.tree(stage))
    save(updater.RECEIPT, log)
    previous = root / "previous"
    previous.mkdir()
    (app / "_internal").rename(previous / "_internal")
    (stage / "_internal").rename(app / "_internal")
    (app / updater.EXE).rename(previous / updater.EXE)
    updater.restore(app, root, read(updater.RECEIPT))
    assert updater.tree(app) == log["previous"]
    assert read(updater.RECEIPT)["phase"] == "restored"


def test_profile_backup_and_busy_block(signing, tmp_path, monkeypatch):
    import sqlite3

    from studio import store

    monkeypatch.setattr(updater, "HOME", tmp_path)
    settings.remember(settings.defaults())
    save(tmp_path / "vocab" / "current.json", dict(active="岩石学"))
    source = tmp_path / "光学.pdf"
    source.write_bytes(b"%PDF")
    key = store.create(source, settings.snapshot(settings.defaults()))
    with pytest.raises(ValueError, match="任务未停止"):
        updater.snapshot(tmp_path / "busy")
    store.set_state(key, "已暂停")
    updater.snapshot(tmp_path / "private")
    conn = sqlite3.connect(tmp_path / "private" / "library.sqlite3")
    assert conn.execute("SELECT state FROM jobs").fetchone()[0] == "已暂停"
    conn.close()
    assert read(tmp_path / "private" / "vocab" / "current.json") == {"active": "岩石学"}
    assert not (tmp_path / "private" / "光学.pdf").exists()


def test_future_schema_protected():
    from studio import store

    with store.db(True) as c:
        c.execute("PRAGMA user_version=3")
    with pytest.raises(ValueError, match="兼容版本"):
        store.initialize(recover=True)
    with store.db() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 3


def test_no_space_and_network_timeout(monkeypatch, signing):
    from types import SimpleNamespace

    monkeypatch.setattr(updates.shutil, "disk_usage", lambda p: SimpleNamespace(free=2))
    with pytest.raises(ValueError, match="空间不足"):
        updates.obtain(signing(), "stable", "portable", lambda *_: None, lambda: False)

    def timeout(request):
        raise httpx.ConnectTimeout("simulate timeout")

    monkeypatch.setattr(updates, "client", lambda: httpx.Client(transport=httpx.MockTransport(timeout)))
    with pytest.raises(ValueError, match="暂时不可用"):
        updates.operation({}, lambda *_: None, lambda: False)
    assert "暂时不可用" in updates.saved_state()["status"]


def test_resume_malformed_range(monkeypatch, signing):
    def respond(req):
        return httpx.Response(206, headers={"Content-Range": "bytes 0-2/8"}, content=b"verified")

    monkeypatch.setattr(updates, "client", lambda: httpx.Client(transport=httpx.MockTransport(respond)))
    with pytest.raises(ValueError, match="不匹配"):
        updates.obtain(signing(), "stable", "portable", lambda *_: None, lambda: False)
    assert not list(updates.CACHE.glob("*.zip"))


def test_strict_mode_rejects_queued_download(signing, monkeypatch):
    settings.remember(dict(settings.defaults(), strict_offline=True))
    monkeypatch.setattr(updates, "client", lambda: pytest.fail("no network"))
    save(updates.STATE, dict(bundle=signing()))
    with pytest.raises(ValueError):
        updates.operation(dict(download=True), lambda *_: None, lambda: False)
    with pytest.raises(ValueError):
        updates.obtain(signing(), "stable", "portable", lambda *_: None, lambda: False)
    updates.STATE.write_bytes(b"[")
    assert "重新检查" in updates.saved_state()["status"]
