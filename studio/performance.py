"""Resource policy for worker processes only. Never reconfigure the desktop."""

from __future__ import annotations

import ctypes
import os
import time
from dataclasses import dataclass

MODES = {"quiet": "低占用（默认）", "balanced": "均衡", "full": "性能优先"}
NOTES = {
    "quiet": "低占用 · 单路 CPU，后台低优先级，最多 2 个推理线程。大模型较慢，内存紧张时暂停。建议选轻量语言包或 1.8B。",
    "balanced": "均衡 · 后台低优先级，单路、最多 4 个推理线程，最多使用 16 层 GPU。",
    "full": "性能优先 · 按下方设置运行。并发、后台预加载和测速可能影响其他应用。",
}
MIB = 1024**2
_POOLS = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "OPENCV_FOR_THREADS_NUM",
    "RAYON_NUM_THREADS",
    "BLIS_NUM_THREADS",
)
_active = None
_handles = []


class ResourcePause(InterruptedError):
    """Stop at the current checkpoint without silently changing engines."""


@dataclass(frozen=True)
class Policy:
    name: str
    threads: int
    percent: int


def policy(mode="quiet", cpus=None):
    n = max(1, cpus or os.cpu_count() or 1)
    if mode == "full":
        return Policy("full", 0, 0)
    if mode == "balanced":
        return Policy("balanced", max(1, min(4, n // 2)), 40)
    return Policy("quiet", 1 if n < 8 else 2, 18)


def current(settings=None):
    return _active or policy((settings or {}).get("performance"))


def effective(settings):
    """Returned values are transient. A saved task keeps the user's choices."""
    p = current(settings)
    data = dict(settings, performance=p.name)
    if p.name != "full":
        data["parallel"] = 1
        data["gpu_layers"] = 0 if p.name == "quiet" else min(16, int(data.get("gpu_layers", 99)))
    return data


def thread_env(p):
    if not p.threads:
        return {}
    return {**dict.fromkeys(_POOLS, str(p.threads)), "OMP_WAIT_POLICY": "PASSIVE", "KMP_BLOCKTIME": "0"}


def constrain(p):
    """Call once on a new worker, before importing numerical libraries.

    The worker's job is inherited by descendants. The managed server also
    joins its existing kill-on-close job so a forced pause cannot orphan it.
    """
    global _active
    _active = p
    if not p.percent:
        return True
    os.environ.update(thread_env(p))
    if os.name != "nt":
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = ctypes.c_void_p
    kernel.GetCurrentProcess.restype = handle
    process = handle(kernel.GetCurrentProcess())
    kernel.SetPriorityClass(process, 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
    allowed = ctypes.c_size_t()
    system = ctypes.c_size_t()
    if kernel.GetProcessAffinityMask(process, ctypes.byref(allowed), ctypes.byref(system)):
        mask = allowed.value
        # Keep only the last allowed processors. Do not expand inherited affinity.
        while mask.bit_count() > p.threads:
            mask &= mask - 1
        if mask:
            kernel.SetProcessAffinityMask(process, ctypes.c_size_t(mask))
    kernel.CreateJobObjectW.restype = handle
    job = handle(kernel.CreateJobObjectW(None, None))
    if not job.value:
        return False
    # JobObjectCpuRateControlInformation, ENABLE | HARD_CAP, 1/100 percent.
    limit = (ctypes.c_uint32 * 2)(0x1 | 0x4, p.percent * 100)
    if not kernel.SetInformationJobObject(
        job, 15, limit, ctypes.sizeof(limit)
    ) or not kernel.AssignProcessToJobObject(job, process):
        kernel.CloseHandle(job)
        return False
    _handles.append(job)
    return True


def memory():
    """Physical total and free memory (MiB), without GPU enumeration."""
    if os.name == "nt":
        buf = (ctypes.c_uint64 * 8)()
        buf[0] = ctypes.sizeof(buf)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(buf)):
            return buf[1] // MIB, buf[2] // MIB
    return None


def require_memory(extra=0, settings=None):
    """Conservative preflight and low-water mark, no allocation or paging."""
    mode = current(settings).name
    if mode == "full":
        return
    info = memory()
    if not info:
        return
    total, free = info
    reserve = min(1536, max(512, total // 6)) if mode == "quiet" else 512
    needed = reserve + extra
    if free < needed:
        raise ResourcePause(
            f"内存保护已暂停。当前可用 {free} MiB，估计需要至少 {needed} MiB（含系统预留）。"
            "请释放内存后继续，或新建任务选择轻量语言包。已保存的进度保留。"
        )


def guard(stop):
    """Check pressure at most every two seconds, at cancellable boundaries."""
    due = 0.0

    def check():
        nonlocal due
        if stop():
            return True
        now = time.monotonic()
        if now >= due:
            due = now + 2.0
            require_memory()
        return False

    return check


def trim_pdf(fitz, page=0, *, release=False):
    """Drop recreatable resources between pages, never the user OCR cache."""
    if current().name == "quiet":
        # PyMuPDF 1.28.2 does not expose a numeric store_size on all builds.
        # Use deterministic page boundaries rather than a guessed byte count.
        if release or (page + 1) % 4 == 0:
            fitz.TOOLS.store_shrink(100)


def io_limit():
    # Limit large sequential model reads only in an actual quiet worker.
    return 96 * MIB if _active and _active.name == "quiet" else 0
