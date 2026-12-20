from __future__ import annotations

import hashlib
import struct

import httpx
import pytest

from studio import downloads, resources
from studio.engines import remote, validate_endpoint
from studio.paths import save


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    payload = b"GGUF" + struct.pack("<IQQ", 3, 8, 12) + b"\x01" * 265000
    key = "fixture"
    item = resources.Resource(
        "Test data",
        "model",
        "1",
        len(payload),
        hashlib.sha256(payload).hexdigest(),
        ("https://local.invalid/model",),
        "",
        "",
    )
    monkeypatch.setattr(resources, "HOME", tmp_path)
    monkeypatch.setattr(downloads, "HOME", tmp_path)
    monkeypatch.setitem(resources.CATALOG, key, item)
    (tmp_path / "cache").mkdir()
    return key, item, payload


def partial(folder, key, item, payload):
    (folder / "cache" / (key + ".partial")).write_bytes(payload[:170000])
    save(
        folder / "cache" / (key + ".resume"),
        dict(sha=item.sha, size=item.size, validator="v1", origin=item.urls[0]),
    )


@pytest.mark.parametrize("resume", [True, False])
def test_resume_and_server_ignoring_range(catalog, tmp_path, resume):
    key, item, payload = catalog
    partial(tmp_path, key, item, payload)

    def reply(req):
        assert req.headers.get("range") == "bytes=170000-"
        if resume:
            headers = {"Content-Range": f"bytes 170000-{len(payload) - 1}/{len(payload)}", "etag": "v1"}
            return httpx.Response(206, headers=headers, content=payload[170000:])
        return httpx.Response(200, content=payload)

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        folder = downloads.download(key, client=client)
    assert (folder / "model.gguf").read_bytes() == payload
    assert resources.verify(key) == folder
    assert resources.status(key) == "已安装"
    (folder / "model.gguf").write_bytes(b"X" * len(payload))
    with pytest.raises(ValueError, match="校验"):
        resources.verify(key)


def test_integrity_failure_leaves_current(catalog, tmp_path):
    key, item, payload = catalog
    path = tmp_path / "model.gguf"
    path.write_bytes(payload)
    old = resources.install(key, path)
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=b"X" * len(payload)))
    ) as client:
        with pytest.raises(ValueError, match="校验"):
            downloads.download(key, client=client)
    assert resources.verify(key) == old


def test_cancellation_resume(catalog, tmp_path):
    key, item, payload = catalog
    flag = []

    def emit(done, total, text):
        if done >= 131072:
            flag.append(True)

    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=payload))
    ) as client:
        with pytest.raises(InterruptedError):
            downloads.download(key, client=client, stop=lambda: bool(flag), emit=emit)
    assert (tmp_path / "cache" / (key + ".partial")).is_file()
    assert resources.status(key) == "未安装"


def test_remove_external_only_unregisters(catalog, tmp_path):
    key, item, payload = catalog
    path = tmp_path / "outside.gguf"
    path.write_bytes(payload)
    registered = resources.register(path)
    assert registered in resources.external_models()
    resources.unregister(registered)
    assert registered not in resources.external_models()
    assert path.read_bytes() == payload
    path.write_bytes(b"not a model")
    with pytest.raises(ValueError):
        resources.register(path)


def test_nonportable_provider_addresses():
    for bad in (
        "http://example.org/v1",
        "https://key@example.org/v1",
        "https://example.org/v1?key=abc",
        "file:///tmp/foo",
    ):
        with pytest.raises(ValueError):
            validate_endpoint(bad)
    assert validate_endpoint("http://localhost:11434/v1/") == "http://localhost:11434/v1"
    assert remote(dict(engine="openai", endpoint="https://example.org/v1"))
    assert not remote(dict(engine="hy-7"))
