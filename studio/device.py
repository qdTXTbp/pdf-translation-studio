"""Probe the selected, integrity-checked llama.cpp backend before allocating a model."""

import os
import re
import subprocess


class DeviceError(ValueError):
    """A hardware availability problem. Failed verification must never trigger fallback."""


def devices(output, runtime):
    prefix = {"llama-cuda": "CUDA", "llama-vulkan": "Vulkan"}[runtime]
    result = []
    for line in output.splitlines():
        m = re.fullmatch(r"\s*(" + prefix + r"(\d+)):\s*(.*?)\s+\((\d+) MiB,\s*(\d+) MiB free\)\s*", line)
        if m:
            result.append(dict(id=m[1], index=int(m[2]), name=m[3], total=int(m[4]), free=int(m[5])))
    return result


def layer_count(model):
    """Read only the bounded GGUF summary. Unknown architectures keep the full-weight estimate."""
    with model.open("rb") as f:
        data = f.read(65536)
    if data[:4] != b"GGUF":
        return None
    m = re.search(rb"\.block_count\x04\x00\x00\x00(.{4})", data, re.S)
    if m:
        n = int.from_bytes(m[1], "little")
        if 1 <= n <= 256:
            return n
    return None


def choose(rows, index, model_mib, layers, context, parallel, kv, blocks=None):
    eligible = [r for r in rows if index == -1 or r["index"] == index]
    if not eligible:
        raise DeviceError("没有找到所选设备，请检查驱动、设备编号或改用 CPU。")
    # Keep an explicit safety margin. Estimate the KV budget, never shorten the context.
    reserve = 1024 + int(context * parallel * (0.125 if kv == "f16" else 0.063))
    # Partial offload still allocates weights. Allow headroom for embeddings and scratch buffers.
    fraction = min(1.0, (layers + 4) / blocks) if blocks and layers < 99 else 1.0
    weights = int(model_mib * fraction + 0.999)

    def required(r):
        # A full 7B Q8 on a 12 GiB laptop approached the driver limit even at a single slot.
        runtime_extra = 1536 if r["id"].startswith("CUDA") and weights >= 8000 else 0
        return reserve + weights + runtime_extra

    viable = [r for r in eligible if r["free"] >= required(r)]
    if not viable:
        raise DeviceError(
            f"当前显存不足，含权重、上下文和余量预计需 {min(map(required, eligible))} MiB。请减少卸载层数或手动切换至 CPU。"
        )
    return max(viable, key=lambda r: ("nvidia" in r["name"].lower(), -r["index"]))


def plan(exe, env, runtime, settings, model, layers, context, parallel, kv):
    if runtime == "llama-cpu" or not layers:
        return ["--device", "none"], "CPU", "CPU"
    try:
        response = subprocess.run(
            [str(exe), "--list-devices"],
            cwd=exe.parent,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf8",
            errors="replace",
            timeout=15,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeviceError("无法探测本地设备，请检查驱动和组件。") from exc
    rows = devices(response.stdout, runtime) if not response.returncode else []
    gpu = choose(
        rows,
        int(settings.get("gpu_index", -1)),
        (model.stat().st_size + 2**20 - 1) // 2**20,
        layers,
        context,
        parallel,
        kv,
        layer_count(model) if layers < 99 else None,
    )
    name = f"{gpu['id']} · {gpu['name']}"
    layers_label = "全部" if layers == 99 else str(layers)
    label = f"{name} · 加载前可用 {gpu['free']} MiB · 请求卸载 {layers_label} 层"
    args = ["--device", gpu["id"], "--split-mode", "none", "--fit", "off"]
    if kv == "q8_0":
        args += ["--flash-attn", "on"]
    return args, name, label
