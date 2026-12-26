"""Opt-in benchmark of fixed, non-document text on already installed local backends."""

import time

from . import VERSION, performance
from .engines import TEMPLATE_VERSION, Engine
from .paths import HOME, fingerprint, read, save
from .quality import diagnose
from .resources import CATALOG, status

RUNTIMES = {"llama-cuda": "CUDA", "llama-vulkan": "Vulkan", "llama-cpu": "CPU"}
SAMPLES = (
    (
        "摘要",
        "We examined the optical properties of two crystals. The spectra agree with earlier observations.",
        [],
        "",
    ),
    ("数值与化学式", "The results show no change in Fe²⁺ at 25 °C.", [], ""),
    ("术语", "Cordierite crystals are transparent.", [("Cordierite", "堇青石")], ""),
    ("表格", "Pressure", [], "Specimen A | kPa"),
)


def identity(prefs):
    key = prefs.get("engine", "")
    if not key.startswith("hy-") or key not in CATALOG:
        return None
    return fingerprint(
        [
            VERSION,
            TEMPLATE_VERSION,
            SAMPLES,
            CATALOG[key].sha,
            [(name, CATALOG[name].sha) for name in (*RUNTIMES, "cuda-libs")],
            [
                prefs.get(k)
                for k in ("gpu_index", "gpu_layers", "context_size", "kv_type", "parallel", "performance")
            ],
        ]
    )


def history(prefs):
    name = identity(prefs)
    if name:
        try:
            r = read(HOME / "cache" / ("trial-" + name + ".json"), {})
            if isinstance(r, dict) and r.get("identity") == name and isinstance(r.get("rows"), list):
                return r
        except (ValueError, OSError):
            pass
    return {}


def brief(prefs):
    previous = history(prefs)
    for row in previous.get("rows", []):
        if row.get("runtime") == prefs.get("runtime") and row.get("seconds"):
            return f"上次英译中四项 {row['seconds']:.1f} 秒 · {row['flags']} 项提示"
    return ""


def measure(engine, emit, stop):
    answers = []
    start = time.monotonic()
    for i, (title, source, terms, context) in enumerate(SAMPLES):
        if stop():
            raise InterruptedError()
        emit(i, len(SAMPLES), "本机试译 · " + title)
        answer = engine.translate(source, terms, context=context)
        flags = diagnose(dict(src=source, terms=terms, text=answer), "zh")
        answers.append(dict(task=title, source=source, answer=answer[:500], flags=flags))
    return dict(
        seconds=round(time.monotonic() - start, 3),
        calls=engine.calls,
        tokens=engine.tokens,
        items=answers,
        flags=sum(bool(item["flags"]) for item in answers),
        device=engine.server.label if engine.server else "CPU",
    )


def compare(prefs, emit, stop):
    if performance.current(prefs).name != "full":
        raise ValueError("跨设备测速会连续加载模型，请在资源占用设置中选择性能优先后再手动测速。")
    token = identity(prefs)
    if not token or status(prefs["engine"]) != "已安装":
        raise ValueError("请选择已安装的托管 HY-MT 模型。")
    rows = []
    for key, label in RUNTIMES.items():
        if stop():
            raise InterruptedError()
        row = dict(runtime=key, label=label)
        rows.append(row)
        if status(key) != "已安装" or (key == "llama-cuda" and status("cuda-libs") != "已安装"):
            row.update(error="组件未装齐，已跳过")
            continue
        if key != "llama-cpu" and prefs.get("gpu_layers", 99) == 0:
            row.update(error="GPU 卸载为 0 层，已跳过")
            continue
        opts = dict(prefs, source="en", target="zh", runtime=key, strict_offline=True, cpu_fallback=False)
        try:
            emit(0, 1, "检查 " + label)
            start = time.monotonic()
            with Engine(opts, emit, stop) as engine:
                row.update(load=round(time.monotonic() - start, 3))
                row.update(measure(engine, emit, stop))
        except (ValueError, OSError) as exc:
            if stop() or isinstance(exc, InterruptedError):
                raise InterruptedError() from exc
            row.update(error=str(exc)[:180])
    valid = [r for r in rows if not r.get("error") and r["flags"] == 0]
    best = min(valid, key=lambda r: r["seconds"]) if valid else None
    note = (
        "固定例句实测建议 " + best["label"] + f" · 四项 {best['seconds']:.1f} 秒"
        if best
        else "未获得通过四项自动检查的运行方式"
    )
    result = dict(
        identity=token, rows=rows, summary=note, stamp=time.time(), best=best["runtime"] if best else ""
    )
    if stop():
        raise InterruptedError()
    save(HOME / "cache" / ("trial-" + token + ".json"), result)
    return result
