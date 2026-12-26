"""Versioned, immutable catalogue. Downloaded files become active only after verification."""

from __future__ import annotations

import os
import platform
import shutil
import struct
import subprocess
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .paths import HOME, PRIVATE, RESOURCE_HOME, digest, read, save


@dataclass(frozen=True)
class Resource:
    name: str
    kind: str
    version: str
    size: int
    sha: str
    urls: tuple
    detail: str
    license: str
    ram: float = 0


RELEASE = "https://github.com/ggml-org/llama.cpp/releases/download/b13526/llama-b13526-bin-win-"


def hy(num):
    return tuple(
        "https://" + host + f"/tencent/HY-MT1.5-{num}B-GGUF/resolve/main/HY-MT1.5-{num}B-Q4_K_M.gguf"
        for host in ("huggingface.co", "hf-mirror.com")
    )


CATALOG = {
    "argos-en-zh": Resource(
        "英语 → 简体中文",
        "pair",
        "1.9",
        70743021,
        "433e7c4f034d87fbe2353161e05f18646d7999452f801a4e1f0378522b9850ab",
        ("https://argos-net.com/v1/translate-en_zh-1_9.argosmodel",),
        "Argos · 传统翻译，CPU 即可",
        "Argos / OPUS-MT · 见语言包 README",
        1,
    ),
    "argos-zh-en": Resource(
        "中文 → 英语",
        "pair",
        "1.9",
        74481402,
        "62e7af5a3a48b530e47b7b3e5c78c2de79073ecd815750d2bf3ab35b4a67da2d",
        ("https://argos-net.com/v1/translate-zh_en-1_9.argosmodel",),
        "Argos · 传统翻译，CPU 即可",
        "Argos / OPUS-MT · 见语言包 README",
        1,
    ),
    "llama-cpu": Resource(
        "llama.cpp  ·  CPU",
        "runtime",
        "b13526",
        27726376,
        "143ba3c139075cff930f65b2a8a042e4fdfbb1494df7d594e785d2d8a5477be2",
        (RELEASE + "cpu-x64.zip",),
        "通用 x64 运行程序",
        "llama.cpp · MIT",
    ),
    "llama-vulkan": Resource(
        "llama.cpp  ·  Vulkan",
        "runtime",
        "b13526",
        31107162,
        "c33bd0cfc352f926aed876feee6648c48e95ca96c06e4bf4a2d8024ff1ceeb61",
        (RELEASE + "vulkan-x64.zip",),
        "使用兼容 Vulkan 的显卡",
        "llama.cpp · MIT",
    ),
    "hy-18": Resource(
        "HY-MT 1.5  ·  1.8B",
        "model",
        "Q4_K_M",
        1133080512,
        "4383ac0c3c8e476de98ff979c2a3f069f8c4fb385e7860cf2d28da896cc477c7",
        hy("1.8"),
        "轻量多语翻译 · 需 llama.cpp",
        "Tencent HY Community License · 请阅读模型条款",
        4,
    ),
    "hy-7": Resource(
        "HY-MT 1.5  ·  7B",
        "model",
        "Q4_K_M",
        4624649312,
        "fc87637e4dd29547811a28170770c2ac17725fb7690b7c4aafa4f463c3e77568",
        hy("7"),
        "多语翻译 · 建议 8 GB 以上显存或使用 CPU",
        "Tencent HY Community License · 请阅读模型条款",
        9,
    ),
    "hy-3-18": Resource(
        "Hy-MT3 · 1.8B Q4_K_M",
        "model",
        "Q4_K_M",
        1348432160,
        "bae6e591103654ff43ef0de7d1492f6e6df1f955505f6bb2cc52e86fc399a942",
        (
            "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/resolve/02969629feae5b30a9c084179517a5de188f8862/Hy-MT3-1.8B-Q4_K_M.gguf",
            "https://hf-mirror.com/tencent/Hy-MT3-1.8B-GGUF/resolve/02969629feae5b30a9c084179517a5de188f8862/Hy-MT3-1.8B-Q4_K_M.gguf",
        ),
        "实验版 · 需 llama.cpp",
        "Tencent · apache-2.0",
        4,
    ),
    "hy-3-7": Resource(
        "Hy-MT3 · 7B Q4_K_M",
        "model",
        "Q4_K_M",
        5145531232,
        "e08a5098918c6615e1a84fbe714637237bfdc832e17761bdde4bb65878eb17c9",
        (
            "https://huggingface.co/tencent/Hy-MT3-7B-GGUF/resolve/4447cb3fa166b0a9b7219fe942a7fa979ac46423/Hy-MT3-7B-Q4_K_M.gguf",
            "https://hf-mirror.com/tencent/Hy-MT3-7B-GGUF/resolve/4447cb3fa166b0a9b7219fe942a7fa979ac46423/Hy-MT3-7B-Q4_K_M.gguf",
        ),
        "实验版 · 需 llama.cpp",
        "Tencent · apache-2.0",
        9,
    ),
    "hy-3-18-q8": Resource(
        "Hy-MT3 · 1.8B Q8_0",
        "model",
        "Q8_0",
        1908528448,
        "03e246991a57d31fe01ac203331e032eabd327ffd0098e570411b811f6119af8",
        (
            "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/resolve/02969629feae5b30a9c084179517a5de188f8862/Hy-MT3-1.8B-Q8_0.gguf",
            "https://hf-mirror.com/tencent/Hy-MT3-1.8B-GGUF/resolve/02969629feae5b30a9c084179517a5de188f8862/Hy-MT3-1.8B-Q8_0.gguf",
        ),
        "实验版 · 需 llama.cpp",
        "Tencent · apache-2.0",
        5,
    ),
    "hy-3-7-q8": Resource(
        "Hy-MT3 · 7B Q8_0",
        "model",
        "Q8_0",
        8725748608,
        "f116ef733c802630375183ba5f6c8f92506f2d354ed708f5b2b9efb7cf621849",
        (
            "https://huggingface.co/tencent/Hy-MT3-7B-GGUF/resolve/4447cb3fa166b0a9b7219fe942a7fa979ac46423/Hy-MT3-7B-Q8_0.gguf",
            "https://hf-mirror.com/tencent/Hy-MT3-7B-GGUF/resolve/4447cb3fa166b0a9b7219fe942a7fa979ac46423/Hy-MT3-7B-Q8_0.gguf",
        ),
        "实验版 · 需 llama.cpp",
        "Tencent · apache-2.0",
        12,
    ),
    "hy-3-30": Resource(
        "Hy-MT3 · 30B-A3B Q4_K_M",
        "model",
        "Q4_K_M",
        19502694048,
        "6e301af0e6d374ff16953dd61665c53e2993ef0b439e2d5ee28f1b6f6570bfea",
        (
            "https://huggingface.co/tencent/Hy-MT3-30B-A3B-GGUF/resolve/f42e8581c94e4d1b2259d6171fa199a7fae56edd/Hy-MT3-30B-A3B-Q4_K_M.gguf",
            "https://hf-mirror.com/tencent/Hy-MT3-30B-A3B-GGUF/resolve/f42e8581c94e4d1b2259d6171fa199a7fae56edd/Hy-MT3-30B-A3B-Q4_K_M.gguf",
        ),
        "大内存实验版 · 需 llama.cpp",
        "Tencent · apache-2.0",
        26,
    ),
    "cuda-libs": Resource(
        "CUDA 13.5 依赖库",
        "library",
        "b13526",
        426314199,
        "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba",
        (
            "https://github.com/ggml-org/llama.cpp/releases/download/b13526/cudart-llama-bin-win-cuda-13.5-x64.zip",
        ),
        "NVIDIA · 需同时安装 CUDA 依赖库及运行程序",
        "NVIDIA CUDA",
    ),
    "llama-cuda": Resource(
        "llama.cpp · CUDA 13.5",
        "runtime",
        "b13526",
        240449213,
        "f17f1a78b7d9599442726ccdaccf19397043a444fafa2c4236dd0e8117fe6ea3",
        (
            "https://github.com/ggml-org/llama.cpp/releases/download/b13526/llama-b13526-bin-win-cuda-13.5-x64.zip",
        ),
        "NVIDIA · 需同时安装 CUDA 依赖库及运行程序",
        "llama.cpp · MIT",
    ),
}


def pretty(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} PB"


def hardware():
    from .performance import current

    ram = free = 0
    gpu = ""
    vram = 0
    if os.name == "nt":
        import ctypes

        memory = (ctypes.c_uint32 * 16)()
        memory[0] = 64
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
            ram = memory[2] + (memory[3] << 32)
            free = memory[4] + (memory[5] << 32)
        if current().name == "quiet":
            return dict(
                ram=ram,
                free=free,
                gpu="",
                vram=0,
                disk=shutil.disk_usage(HOME).free,
                cpu=platform.machine(),
                recommend="argos-en-zh",
            )
        try:
            cmd = ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"]
            line = subprocess.check_output(
                cmd, encoding="utf8", errors="ignore", timeout=4, creationflags=0x08000000
            ).splitlines()[0]
            gpu, vr = line.rsplit(",", 1)
            vram = int(vr) * 1024**2
        except (OSError, ValueError, subprocess.SubprocessError, IndexError):
            try:
                import winreg

                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Video"
                ) as k:
                    for i in range(winreg.QueryInfoKey(k)[0]):
                        try:
                            with winreg.OpenKey(k, winreg.EnumKey(k, i) + r"\0000") as sub:
                                val = winreg.QueryValueEx(sub, "DriverDesc")[0]
                                if val:
                                    gpu = val
                                    break
                        except OSError:
                            continue
            except OSError:
                pass
    disk = shutil.disk_usage(HOME).free
    recommend = (
        "hy-7"
        if vram >= 8 * 1024**3 and ram >= 12 * 1024**3
        else "hy-18"
        if ram >= 6 * 1024**3
        else "argos-en-zh"
    )
    return dict(
        ram=ram, free=free, gpu=gpu, vram=vram, disk=disk, cpu=platform.machine(), recommend=recommend
    )


def base(key):
    item = CATALOG[key]
    return HOME / ("models" if item.kind == "model" else "engines") / key


def active(key):
    root = (RESOURCE_HOME / base(key).relative_to(HOME)) if PRIVATE else base(key)
    meta = read(root / "active.json", {}) or {}
    ident = meta.get("id", "")
    if len(ident) != 32 or set(ident) - set("abcdef0123456789"):
        return None
    return root / ident


def main_file(key, path):
    return (
        path
        / {
            "pair": "model/model.bin",
            "model": "model.gguf",
            "runtime": "llama-server.exe",
            "library": "cudart64_13.dll",
        }[CATALOG[key].kind]
    )


def status(key):
    item = CATALOG[key]
    directory = active(key)
    if not directory:
        return "未安装"
    meta = read(directory / "contents.json", {}) or {}
    if not main_file(key, directory).is_file():
        return "需修复"
    if meta.get("archive") != item.sha:
        return "有更新"
    for name, info in meta.get("files", {}).items():
        p = directory / name
        if not p.is_file() or p.stat().st_size != info[0]:
            return "需修复"
    return "已安装"


def verify(key, emit=lambda *a: None, stop=lambda: False):
    item = CATALOG[key]
    path = active(key)
    if not path or not path.is_dir():
        raise ValueError(f"请在引擎中心安装 {item.name}")
    meta = read(path / "contents.json", {})
    files = meta.get("files", {})
    if not files or meta.get("archive") != item.sha:
        raise ValueError("当前资源版本不匹配，请更新。")
    for i, (name, info) in enumerate(files.items()):
        if stop():
            raise InterruptedError()
        emit(i, len(files), "验证 " + item.name)
        p = path / name
        if not p.resolve().is_relative_to(path.resolve()) or not p.is_file() or digest(p, stop) != info[1]:
            raise ValueError(item.name + " 校验失败，请在引擎中心修复。")
    if main_file(key, path).relative_to(path).as_posix() not in files:
        raise ValueError("资源清单不完整。")
    return path


def _unpack(item, archive, folder):
    with zipfile.ZipFile(archive) as z:
        if sum(m.file_size for m in z.infolist()) > item.size * 10:
            raise ValueError("解压大小异常。")
        for entry in z.infolist():
            if entry.is_dir():
                continue
            name = PurePosixPath(entry.filename)
            if name.is_absolute() or ".." in name.parts or "\\" in entry.filename or ":" in entry.filename:
                raise ValueError("资源包路径无效。")
            if item.kind == "pair":
                name = PurePosixPath(*name.parts[1:])
                if name.parts[0] not in (
                    "metadata.json",
                    "README.md",
                    "model",
                    "sentencepiece.model",
                    "LICENSE",
                ):
                    continue
            else:
                name = PurePosixPath(name.name)
                if (
                    name.suffix.lower() != ".dll"
                    and name.name != "llama-server.exe"
                    and not name.name.startswith("LICENSE")
                ):
                    continue
            output = folder / name
            output.parent.mkdir(parents=True, exist_ok=True)
            with z.open(entry) as s, output.open("xb") as f:
                shutil.copyfileobj(s, f)


def install(key, archive, emit=lambda *a: None, stop=lambda: False):
    if PRIVATE:
        raise ValueError("临时窗口只读取已安装的本地组件。")
    item = CATALOG[key]
    archive = Path(archive)
    emit(0, 1, "检查文件大小和 SHA-256")
    if archive.stat().st_size != item.size or digest(archive, stop) != item.sha:
        raise ValueError("文件长度或 SHA-256 不匹配，未启用此文件。请重新下载官方版本。")
    if stop():
        raise InterruptedError()
    root = base(key)
    root.mkdir(parents=True, exist_ok=True)
    uid = uuid.uuid4().hex
    folder = root / uid
    folder.mkdir()
    try:
        if item.kind == "model":
            check_gguf(archive)
            shutil.copyfile(archive, folder / "model.gguf")
        else:
            _unpack(item, archive, folder)
        if not main_file(key, folder).is_file():
            raise ValueError("组件缺少主文件。")
        if item.kind == "pair":
            data = read(folder / "metadata.json")
            if "argos-" + data["from_code"] + "-" + data["to_code"] != key:
                raise ValueError("语言包与语种不一致。")
        entries = {
            p.relative_to(folder).as_posix(): [p.stat().st_size, digest(p, stop)]
            for p in folder.rglob("*")
            if p.is_file()
        }
        if item.kind == "model" and entries["model.gguf"][1] != item.sha:
            raise ValueError("模型副本校验失败。")
        save(folder / "contents.json", {"archive": item.sha, "files": entries, "version": item.version})
        if stop():
            raise InterruptedError()
        previous = active(key)
        save(root / "active.json", dict(id=uid, previous=previous.name if previous else None))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    emit(1, 1, "安装完成")
    return folder


def remove(key):
    if PRIVATE:
        raise ValueError("临时工作区不允许移除组件。")
    # Registered third-party model files never live in this owned resource tree.
    root = base(key)
    if root.is_dir() and root.resolve() == root and root.parent.parent == HOME:
        shutil.rmtree(root)
    for suffix in (".partial", ".resume"):
        (HOME / "cache" / (key + suffix)).unlink(missing_ok=True)


def check_gguf(path):
    with open(path, "rb") as f:
        header = f.read(24)
    if len(header) != 24:
        raise ValueError("GGUF 文件过短。")
    magic, version, tensors, fields = struct.unpack("<4sIQQ", header)
    if magic != b"GGUF" or version not in (2, 3) or not tensors or not fields:
        raise ValueError("需要完整的 GGUF v2 或 v3 模型。")
    return version


def external_models():
    return read(HOME / "models" / "external.json", {})


def register(path, stop=None):
    if PRIVATE:
        raise ValueError("请前往普通窗口管理模型。")
    path = Path(path).resolve()
    if path.suffix.lower() != ".gguf":
        raise ValueError("请选择 .gguf 模型文件。")
    check_gguf(path)
    sha = digest(path, stop)
    key = "external-" + sha
    models = external_models()
    models[key] = dict(name=path.stem, path=str(path), size=path.stat().st_size, sha=sha)
    save(HOME / "models" / "external.json", models)
    return key


def unregister(key):
    models = external_models()
    models.pop(key, None)
    save(HOME / "models" / "external.json", models)
