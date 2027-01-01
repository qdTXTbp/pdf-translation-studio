"""Desktop preferences. Provider credentials are never part of these dictionaries."""

from copy import deepcopy

from .engines import PROVIDERS
from .paths import HOME, PRIVATE, read, save

FILE = HOME / "settings.json"


def defaults():
    return dict(
        theme="system",
        motion=True,
        scale=100,
        output="",
        mirror=False,
        engine="argos-en-zh",
        mode="complete",
        layout_version=213,
        dual="repeat",
        continuation=True,
        journal=True,
        genre="自动识别",
        ocr="auto",
        source="auto",
        target="zh",
        vocabulary="assist",
        selected=[],
        excluded=[],
        manual=[],
        qps=3,
        auto_fix=True,
        always_use_machine=False,
        cache_mb=512,
        resource_cache="",
        local_only=False,
        strict_offline=False,
        auto_check=True,
        channel="stable",
        auto_download=False,
        skipped_version="",
        remind_after=0,
        call_limit=0,
        tm_scope="document",
        performance="quiet",
        gpu_layers=99,
        gpu_index=-1,
        cpu_fallback=False,
        context_size=4096,
        kv_type="f16",
        parallel=1,
        profile="custom",
        review_engine="",
        runtime="llama-cpu",
        providers={k: dict(endpoint=v[1], model=v[2]) for k, v in PROVIDERS.items()},
    )


def preferences():
    value = defaults()
    obj = read(FILE, {})
    for k in value:
        if k in obj and k != "providers":
            value[k] = obj[k]
    # Old smart preferences predate the explicit no-extra-pages choice.
    if obj.get("layout_version") != 213 and value["mode"] == "smart":
        value["mode"] = "complete"
    value["layout_version"] = 213
    value["continuation"] = value["mode"] == "complete"
    for k in PROVIDERS:
        if k in obj.get("providers", {}):
            value["providers"][k].update(
                {v: obj["providers"][k][v] for v in ("endpoint", "model") if v in obj["providers"][k]}
            )
    from .performance import policy

    value["performance"] = policy(value["performance"]).name
    value["always_use_machine"] = value["always_use_machine"] is True
    if PRIVATE:
        value.update(strict_offline=True, local_only=True, auto_check=False, auto_download=False)
    return value


def remember(value):
    data = {k: value[k] for k in defaults() if k in value}
    data["providers"] = {
        k: {field: v.get(field, "") for field in ("endpoint", "model")}
        for k, v in data.get("providers", {}).items()
    }
    save(FILE, data)


def snapshot(prefs):
    data = deepcopy(
        {
            k: prefs[k]
            for k in (
                "engine",
                "mode",
                "dual",
                "genre",
                "ocr",
                "source",
                "target",
                "vocabulary",
                "selected",
                "excluded",
                "qps",
                "auto_fix",
                "runtime",
                "strict_offline",
                "call_limit",
                "tm_scope",
                "performance",
                "gpu_layers",
                "gpu_index",
                "cpu_fallback",
                "context_size",
                "kv_type",
                "parallel",
                "profile",
                "review_engine",
            )
        }
    )
    # Every newly built edition is one sheet per source page.
    data.update(
        continuation=data["mode"] == "complete",
        dual="repeat",
        mode=data["mode"] if data["mode"] in ("strict", "complete") else "smart",
    )
    data["journal"] = prefs.get("journal", True) is True
    direct = prefs.get("always_use_machine") is True
    data.update(skip_review=direct, use_candidates=True, prefer_complete=True)
    if data["vocabulary"] == "manual":
        data["selected"] = list(prefs.get("manual", []))
    elif data["vocabulary"] == "auto":
        # Preserve the assisted profile but do not leak its exclusions into
        # automatic figure labels or scientific disambiguation.
        data.update(selected=[], excluded=[])
    if prefs["engine"] in PROVIDERS:
        data.update(prefs["providers"][prefs["engine"]])
    return data
