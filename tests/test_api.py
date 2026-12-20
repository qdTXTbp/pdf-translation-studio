from __future__ import annotations

import json

import httpx
import pytest

from studio import engines


@pytest.mark.parametrize("provider", ["openai", "ollama", "lmstudio", "deepseek"])
def test_profiles_use_own_endpoint(provider, monkeypatch):
    seen = []
    real_client = httpx.Client
    base = engines.PROVIDERS[provider][1]

    def respond(request):
        seen.append(request.url)
        assert str(request.url).startswith(base + "/")
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "test-local"}]})
        data = json.loads(request.content)
        assert data["model"] == "test-local"
        assert ("thinking" in data) == (provider == "deepseek")
        assert "⟦F1⟧" in data["messages"][-1]["content"]
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "示例 ⟦F1⟧。"}}], "usage": {"total_tokens": 16}}
        )

    monkeypatch.setattr(engines.credentials, "get", lambda url: "temporary-test-value")
    monkeypatch.setattr(
        engines.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs),
    )
    assert engines.model_list(base) == ["test-local"]
    with engines.Engine(dict(engine=provider, endpoint=base, target="zh", model="test-local")) as e:
        assert e.translate("Sample NaCl.") == "示例 NaCl。"
        assert e.tokens == 16 and e.calls == 1
    assert len(seen) == 2


def test_offline_failure_no_fallback(monkeypatch):
    req = []

    def no_network(*args, **kwargs):
        req.append(1)
        raise AssertionError("A managed engine must not connect to any alternative service.")

    monkeypatch.setattr(engines.httpx, "Client", no_network)
    with pytest.raises(ValueError, match="安装"):
        with engines.Engine(dict(engine="hy-7", target="zh")):
            pass
    assert not req
