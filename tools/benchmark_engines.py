"""Measure on-device engines on the same self-authored mixed PDF.

Point PTS_HOME at a separate test profile with the corresponding resources.
All runs start fresh worker processes. No cloud or user-provided documents.
"""

from __future__ import annotations

import argparse
import datetime
import os
import shutil
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import artwork, store
from studio.paths import HOME, read, save, worker_cmd
from studio.resources import status
from studio.worker import request_path
from tests.samples import document

PROFILES = {
    "argos": ("argos-en-zh", "llama-cpu"),
    "small-cpu": ("hy-18", "llama-cpu"),
    "small": ("hy-18", "llama-vulkan"),
    "large": ("hy-7", "llama-vulkan"),
}


def vram():
    if not shutil.which("nvidia-smi"):
        return None
    try:
        raw = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            timeout=3,
            creationflags=0x08000000 if os.name == "nt" else 0,
            stderr=subprocess.DEVNULL,
        )
        return int(raw.splitlines()[0])
    except (ValueError, IndexError, OSError, subprocess.SubprocessError):
        return None


def measure(name, src, number):
    import psutil

    engine, runtime = PROFILES[name]
    required = [engine] if name == "argos" else [engine, runtime]
    if any(status(k) != "已安装" for k in required):
        raise RuntimeError("A selected local resource is not ready")
    job = store.create(
        src,
        dict(
            engine=engine,
            runtime=runtime,
            source="auto",
            target="zh",
            mode="smart",
            dual="repeat",
            genre="学术论文",
            vocabulary="auto",
        ),
    )
    ticket = uuid.uuid4().hex
    data = dict(op="translate", job=job, attempt=store.start(job, "准备"))
    save(request_path(ticket, "request"), data)
    before = vram()
    mem = delta = 0
    first = None
    start = last = time.monotonic()
    cmd = worker_cmd(ticket)
    p = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=0x08000000 if os.name == "nt" else 0,
    )
    tracked = psutil.Process(p.pid)
    try:
        while p.poll() is None:
            now = time.monotonic()
            if now - start > 900:
                raise TimeoutError("Model did not complete in 15 min")
            try:
                procs = [tracked] + tracked.children(recursive=True)
                mem = max(mem, sum(o.memory_info().rss for o in procs))
            except psutil.Error:
                pass
            if first is None and store.job(job)["calls"]:
                first = round(now - start, 2)
            if before is not None and now - last > 0.5:
                last = now
                delta = max(delta, (vram() or 0) - before)
            time.sleep(0.14)
        duration = round(time.monotonic() - start, 2)
        reply = read(request_path(ticket, "result"))
        if p.returncode or not reply or not reply["ok"]:
            raise RuntimeError("Worker failed, check the isolated test profile")
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(10)
        for suffix in ("request", "result", "progress", "cancel"):
            request_path(ticket, suffix).unlink(missing_ok=True)
    meta = store.job(job)
    folder, manifest = store.products(job)
    blocks = store.record(job)["blocks"]
    terms = [(t, b.get("pending") or b["text"]) for b in blocks for _, t in b.get("terms", [])]
    marker = next(b for b in blocks if b["src"] == "Uniform")
    result = dict(
        profile=name,
        model=engine,
        runtime="cpu" if name == "argos" else runtime,
        trial=number,
        seconds=duration,
        first_response_s=first,
        peak_working_set_MiB=round(mem / 1024**2),
        gpu_device_delta_MiB=delta if before is not None else None,
        output_KiB=sum(f.stat().st_size for f in folder.iterdir()) // 1024,
        blocks=len(blocks),
        calls=meta["calls"],
        tokens=meta["tokens"],
        review=meta["pending"],
        layout_warnings=len(manifest["warnings"]),
        pending_candidates=sum(bool(b.get("pending")) for b in blocks),
        exact_term_matches=sum(term in text for term, text in terms),
        term_occurrences=len(terms),
        uniform=marker.get("pending") or marker["text"],
        protected_art=sum(artwork.protected(b) for b in blocks),
        expected=manifest["coverage"]["expected"],
        visible=manifest["coverage"]["visible"],
        low=manifest["coverage"]["low"],
        gaps=manifest["coverage"]["gaps"],
        source_pages=meta["page_count"],
        pages=len(manifest["outputs"]["mono"]["origins"]),
        continuation_blocks=len(manifest.get("overflow_blocks", [])),
        auto_repairs=sum(len(b.get("auto", [])) for b in blocks),
        failed=sum(bool(b.get("error")) for b in blocks),
    )
    assert meta["page_count"] == 3
    for output in manifest["outputs"].values():
        assert sorted(set(output["origins"])) == [0, 1, 2]
    assert all(b["src"] == b["text"] and not b.get("pending") for b in blocks if artwork.protected(b))
    assert all(b["text"] == b["src"] for b in blocks if b.get("pending"))
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--profiles", nargs="+", choices=PROFILES, default=["argos", "small", "large"])
    p.add_argument("--trials", type=int, default=3)
    p.add_argument("--result", type=Path, default=Path(".scratch/local-engines.json"))
    p.add_argument("--allow-load", action="store_true", help="Allow running real local model benchmarks")
    args = p.parse_args()
    if not args.allow_load:
        p.error("This benchmark runs real models. Use --allow-load only on an idle test computer.")
    if not os.getenv("PTS_HOME") or not 1 <= args.trials <= 20:
        p.error("Use an isolated PTS_HOME and 1-20 trials")
    store.initialize()
    src = document(HOME / "bench" / "mixed.pdf", variant=1)
    report = dict(date=str(datetime.date.today()), samples=[], median_seconds={})
    for name in args.profiles:
        trials = []
        for n in range(1, args.trials + 1):
            data = measure(name, src, n)
            report["samples"].append(data)
            trials.append(data["seconds"])
            report["median_seconds"][name] = statistics.median(trials)
            save(args.result, report)
            print(name, n, data["seconds"], data["review"], data["layout_warnings"], flush=True)
    print(report["median_seconds"])


if __name__ == "__main__":
    main()
