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


def test_managed_slots_count_template_and_preserve_order():
    import json
    from types import SimpleNamespace

    requests = []
    src = "Salt NaCl. Salt NaCl."

    def reply(req):
        obj = json.loads(req.content)
        if req.url.path == "/apply-template":
            return httpx.Response(200, json={"prompt": "BEGIN" + obj["messages"][0]["content"]})
        if req.url.path == "/tokenize":
            assert obj["content"].startswith("BEGIN") and obj["add_special"]
            return httpx.Response(200, json={"tokens": [8] * (110 if src in obj["content"] else 51)})
        assert req.url.path == "/v1/chat/completions"
        requests.append(obj["messages"][0]["content"])
        return httpx.Response(200, json={"choices": [{"message": {"content": f"盐{len(requests)} NaCl。"}}]})

    engine = engines.Engine(dict(engine="hy-3-18", target="zh"))
    engine.server = SimpleNamespace(endpoint="http://127.0.0.1:1/v1", capacity=265)
    engine.url = engine.server.endpoint
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        engine.client = client
        assert engine.translate(src) == "盐1 NaCl。盐2 NaCl。"
        assert engine.calls == 2 and all(s.endswith("Salt NaCl.") for s in requests)
        engine.server.capacity = 20
        with pytest.raises(ValueError, match="长度限制"):
            engine.translate("NaCl")
        assert engine.calls == 2


@pytest.mark.parametrize("reason,truncated", [("length", False), ("stop", True), ("content_filter", False)])
def test_no_acceptance_of_partial_generations(reason, truncated, monkeypatch):
    def reply(req):
        assert req.url.path == "/v1/chat/completions"
        return httpx.Response(
            200,
            json={
                "truncated": truncated,
                "choices": [{"finish_reason": reason, "message": {"content": "部分"}}],
            },
        )

    engine = engines.Engine(dict(engine="openai", target="zh"))
    engine.url = "http://localhost/v1"
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        engine.client = client
        with pytest.raises(ValueError, match="长度限制|未完成"):
            engine.translate("The measurements were compared.")
        assert engine.calls == 1


def test_profile_does_not_leak_into_local_benchmarks(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from studio import trial

    opts = dict(
        engine="hy-3-7",
        runtime="llama-vulkan",
        gpu_layers=99,
        source="auto",
        target="de",
        cpu_fallback=True,
        performance="full",
    )
    seen = []

    class Local:
        tokens = calls = 0

        def __init__(self, prefs, emit, stop):
            assert (
                prefs["strict_offline"]
                and prefs["source"] == "en"
                and prefs["target"] == "zh"
                and not prefs["cpu_fallback"]
            )
            self.server = SimpleNamespace(label=prefs["runtime"])
            seen.append(self.server.label)
            if self.server.label == "llama-cuda":
                raise ValueError("不可用")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def translate(self, src, terms, context=""):
            self.calls += 1
            if self.server.label == "llama-cpu":
                return "数据 999"
            return (
                "比较了两种晶体的光学性质。结果与早先的观察相符。",
                "结果显示 Fe²⁺ 在 25 °C 时未发生变化。",
                "堇青石晶体透明。",
                "压力",
            )[self.calls - 1]

    monkeypatch.setattr(trial, "Engine", Local)
    monkeypatch.setattr(trial, "HOME", tmp_path)
    monkeypatch.setattr(trial, "status", lambda key: "已安装")
    result = trial.compare(opts, lambda *a: None, lambda: False)
    assert seen == list(trial.RUNTIMES)
    assert result["best"] == "llama-vulkan" and result["rows"][2]["flags"] == 4
    assert opts["target"] == "de" and opts["cpu_fallback"]
    assert trial.history(opts) == result and trial.history(dict(opts, gpu_layers=8)) == {}
    with pytest.raises(InterruptedError):
        trial.compare(opts, lambda *a: None, lambda: True)
    with pytest.raises(ValueError):
        trial.compare(dict(opts, engine="openai"), lambda *a: None, lambda: False)


def test_reported_cost_is_not_guessed_and_counts_only_external_requests(tmp_path, monkeypatch):
    from studio import usage

    options = dict(
        engine="openai", endpoint="https://example.org", model="example", target="zh", call_limit=2
    )
    key = store.create(short(tmp_path / "cost.pdf"), options)
    replies = iter(
        [
            httpx.Response(429),
            httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "设计原则"}}],
                    "usage": {"cost": "0.0025", "currency": "CNY", "total_tokens": 16, "secret": "not saved"},
                },
            ),
        ]
    )
    http = httpx.Client
    monkeypatch.setattr(
        engines.httpx,
        "Client",
        lambda **kw: http(transport=httpx.MockTransport(lambda req: next(replies)), **kw),
    )
    monkeypatch.setattr(engines.credentials, "get", lambda *a: "")
    monkeypatch.setattr(engines.Engine, "_wait", lambda *_: None)
    attempt = store.start(key, "准备")
    pipeline.JobRun(key, attempt).run()
    assert store.job(key)["tokens"] == 16
    info = usage.summary(key)
    assert "0.0025 CNY" in info["price"] and info["missing"] == 1 and info["token_unknown"] == 1
    usage.record(key, attempt, 2, dict(total_tokens=900))
    assert store.job(key)["tokens"] == 16
    with store.db(True) as db:
        db.execute("UPDATE jobs SET calls=calls+5 WHERE id=?", (key,))
        assert "not saved" not in str([tuple(i) for i in db.execute("SELECT * FROM provider_requests")])
    assert usage.reserve(key, attempt, 3) == 3
    with pytest.raises(engines.BudgetExhausted):
        usage.reserve(key, attempt, 3)
    assert usage.summary(key)["missing"] == 2
    usage.record(key, attempt, 3, dict(total_tokens=11, cost=0, cost_currency="USD"))
    assert "0 USD" in usage.summary(key)["price"]
    assert store.job(key)["tokens"] == 27


@pytest.mark.parametrize(
    "value",
    [
        {},
        {"cost": 0},
        {"currency": "CNY", "cost": "NaN"},
        {"cost": -1, "currency": "CNY"},
        {"currency": "CNY", "cost": "1e10000000"},
    ],
)
def test_unknown_charges_stay_unknown(value):
    from studio import usage

    assert usage.charge(value) == (None, None)
    assert usage.tokens({"total_tokens": False}) is None
    assert "余额" in engines._failure(402)


def test_partial_offload_has_weight_budget_and_cuda_margin(tmp_path):
    from studio import device

    gguf = tmp_path / "fixture.gguf"
    gguf.write_bytes(b"GGUF" + b"\0" * 80 + b"model.block_count\x04\0\0\0\x20\0\0\0")
    assert device.layer_count(gguf) == 32
    gpu = [dict(id="CUDA0", name="NVIDIA", index=0, total=12199, free=11042)]
    with pytest.raises(device.DeviceError):
        device.choose(gpu, -1, 8326, 99, 4096, 1, "f16")
    with pytest.raises(device.DeviceError):
        device.choose(gpu, -1, 8326, 32, 4096, 2, "f16", 32)
    assert device.choose(gpu, -1, 8326, 16, 4096, 1, "f16", 32)["id"] == "CUDA0"
    gpu[0]["free"] = 3000
    with pytest.raises(device.DeviceError):
        device.choose(gpu, -1, 8326, 8, 4096, 1, "f16", 32)
    with pytest.raises(device.DeviceError):
        device.choose(gpu, -1, 8326, 8, 4096, 1, "f16", None)
