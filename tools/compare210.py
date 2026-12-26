"""Isolated, repeatable synthetic PDF latency probe. No service, private input or automatic downloads."""

import argparse
import os
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil
import pymupdf as fitz

if not os.environ.get("PTS_HOME"):
    raise SystemExit("Set PTS_HOME to a test profile first")
sys.path.insert(0, os.getenv("PTS_CODE", str(Path(__file__).resolve().parents[1])))
from studio import VERSION, pipeline
from studio.engines import Engine
from studio.paths import digest, save
from studio.resources import CATALOG, status

SAMPLES = [
    "Cordierite and beryl were examined by optical microscopy.",
    "Sample A was 0.25 mm thick and sample B was 25 mm thick.",
    "No significant increase in pressure was detected at 25 °C.",
    "The Raman spectra of the two crystals were compared.",
    "Table 1. Refractive indices measured at room temperature.",
    "The diffraction peak (110) was observed in all samples.",
    "The refractive index was higher in the second specimen.",
    "The optical properties depend on the chemical composition.",
]


def benchmark(root, path, key, backend, n):
    options = dict(
        engine=key,
        runtime=backend,
        target="zh",
        source="en",
        mode="smart",
        genre="学术论文",
        strict_offline=True,
        performance="full",
        parallel=n,
        gpu_index=int(os.environ.get("PTS_BENCH_DEVICE", "-1")),
        gpu_layers=int(os.environ.get("PTS_BENCH_LAYERS", "99")),
        kv_type=os.environ.get("PTS_BENCH_KV", "f16"),
        vocabulary="manual",
        selected=[],
        auto_fix=True,
    )
    totals = []
    peak = {"rss_bytes": 0, "device_mib": 0}
    done = threading.Event()

    def sample():
        import subprocess

        process = psutil.Process()
        while not done.wait(0.45):
            try:
                rss = sum(p.memory_info().rss for p in [process, *process.children(recursive=True)])
                peak["rss_bytes"] = max(peak["rss_bytes"], rss)
                s = subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                    timeout=3,
                    creationflags=0x08000000 if os.name == "nt" else 0,
                )
                peak["device_mib"] = max(peak["device_mib"], int(s.splitlines()[0]))
            except (OSError, ValueError, subprocess.SubprocessError, psutil.Error):
                pass

    thread = threading.Thread(target=sample, daemon=True)
    thread.start()
    start = time.monotonic()
    try:
        with Engine(options) as engine:
            load = time.monotonic() - start
            device_name = getattr(engine.server, "label", "legacy automatic")
            for run in range(4):
                t = time.monotonic() if run else start
                rec = pipeline.configure(pipeline.parse(path), options)
                work = [b for b in rec["blocks"] if not b["preserve"]]
                assert len(work) == len(SAMPLES)
                calls = engine.calls
                timings = len(getattr(engine, "timings", []))
                first = 0
                if n == 1:
                    for block in work:
                        pipeline._translate(block, options, engine)
                        if not first:
                            first = time.monotonic() - t
                    count = engine.calls - calls
                else:
                    count = 0
                    for block, c, _ in pipeline._parallel(engine, work, options, {}, lambda: False):
                        count += c
                        if not first:
                            first = time.monotonic() - t
                _, m = pipeline.render(path, rec, root, run)
                duration = time.monotonic() - t
                raw = getattr(engine, "timings", [])[timings:]
                totals.append(
                    dict(
                        cold=not run,
                        seconds=round(duration, 3),
                        first_s=round(first, 3),
                        calls=count,
                        paragraphs_s=round(len(work) / duration, 3),
                        visible=m["coverage"]["visible"],
                        failed=sum(bool(b.get("error")) for b in work),
                        pending=sum(bool(b.get("pending")) for b in work),
                        prompt_tps=round(statistics.mean(x.get("prompt_per_second", 0) for x in raw), 2)
                        if raw
                        else None,
                        generation_tps=round(
                            statistics.mean(x.get("predicted_per_second", 0) for x in raw), 2
                        )
                        if raw
                        else None,
                        outputs=[b.get("pending") or b["text"] for b in work],
                    )
                )
    finally:
        done.set()
        thread.join(5)
    hot = [x["seconds"] for x in totals[1:]]
    return dict(
        version=VERSION,
        engine=key,
        runtime=backend,
        parallel=n,
        model=CATALOG[key].sha,
        source=digest(path),
        device=device_name,
        layers=options["gpu_layers"],
        kv_type=options["kv_type"],
        load_s=round(load, 3),
        hot_p50=statistics.median(hot),
        hot_p95=max(hot),
        runs=totals,
        peak=peak,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    parser.add_argument(
        "--models", nargs="+", default=["hy-18", "hy-7", "hy-3-18", "hy-3-7", "hy-3-18-q8", "hy-3-7-q8"]
    )
    parser.add_argument("--runtime", default="llama-vulkan")
    parser.add_argument("--slots", nargs="+", type=int, default=[1, 2])
    parser.add_argument(
        "--allow-load",
        action="store_true",
        help="Permit a sustained local model benchmark on a dedicated machine",
    )
    args = parser.parse_args()
    if not args.allow_load:
        parser.error("This run loads translation models. Use --allow-load only on an idle test computer.")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        src = root / "optics.pdf"
        with fitz.open() as pdf:
            p = pdf.new_page()
            for i, line in enumerate(SAMPLES):
                p.insert_text((50, 70 + i * 75), line, fontsize=11)
            pdf.save(src, no_new_id=True)
        results = []
        before = digest(src)
        for key in args.models:
            for n in args.slots:
                try:
                    if status(args.runtime) != "已安装" or status(key) != "已安装":
                        raise ValueError("缺少组件")
                    row = benchmark(root, src, key, args.runtime, n)
                    assert before == digest(src)
                    print(key, n, row["hot_p50"], row["runs"][0]["visible"], flush=True)
                except Exception as exc:
                    row = dict(error=type(exc).__name__, reason=str(exc)[:110], engine=key, parallel=n)
                    print(row, flush=True)
                results.append(row)
                save(args.destination, results)
