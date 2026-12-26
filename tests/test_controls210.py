import httpx
import pytest

from studio import downloads, engines, pipeline, settings, store

from .samples import short


def test_strict_offline_denies_external_and_download(monkeypatch):
    opts = settings.defaults()
    opts["strict_offline"] = True
    settings.remember(opts)
    monkeypatch.setattr(engines.httpx, "Client", lambda *a, **kw: pytest.fail("unexpected client"))
    monkeypatch.setattr(engines.credentials, "get", lambda *a: pytest.fail("unexpected credential"))
    for key in engines.PROVIDERS:
        with pytest.raises(ValueError, match="严格离线"):
            with engines.Engine(dict(engine=key, target="zh", **opts["providers"][key])):
                pass
    with pytest.raises(ValueError, match="严格离线"):
        engines.model_list("http://localhost:5678")
    with pytest.raises(ValueError, match="严格离线"):
        downloads.download("hy-3-18")


def test_limit_is_durable_even_on_retry(tmp_path, monkeypatch):
    options = dict(engine="openai", endpoint="https://example.org", model="model", target="zh", call_limit=1)
    key = store.create(short(tmp_path / "budget.pdf"), options)
    seen = []

    def reply(req):
        seen.append(req.url)
        if len(seen) == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={"choices": [{"message": {"content": "设计原则"}}]})

    client = httpx.Client
    monkeypatch.setattr(
        engines.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(reply), **kw)
    )
    monkeypatch.setattr(engines.credentials, "get", lambda *a: "")
    monkeypatch.setattr(engines.Engine, "_wait", lambda *_: None)
    for _ in range(2):
        with pytest.raises(engines.BudgetExhausted):
            pipeline.JobRun(key, store.start(key, "准备")).run()
        store.set_state(key, "已暂停")
    assert len(seen) == store.job(key)["calls"] == 1
    store.set_limit(key, 4)
    pipeline.JobRun(key, store.start(key, "准备")).run()
    assert len(seen) == store.job(key)["calls"] == 2
    assert store.job(key)["done"] == store.job(key)["total"]


def test_parallel_order_and_cache():
    class Local:
        calls = tokens = 0

        def translate(self, src, terms, context=""):
            self.calls += 1
            return "示例" + src

    blocks = [dict(src=s, kind="text", terms=[], text="") for s in ("first", "second", "first", "third")]
    result = list(
        pipeline._parallel(Local(), blocks, dict(parallel=3, target="zh", auto_fix=False), {}, lambda: False)
    )
    assert [b["text"] for b, _, _ in result] == ["示例first", "示例second", "示例first", "示例third"]
    assert sum(calls for _, calls, _ in result) == 3


def test_protected_chunks():
    src = "Data reported here. See NaCl and Fe₂O₃ for the results."
    assert all(not ("Na" in t and "NaCl" not in t) for t in engines._chunks(src, 25))
    with pytest.raises(ValueError, match="长度限制"):
        list(engines._chunks("A" * 66, 25))
