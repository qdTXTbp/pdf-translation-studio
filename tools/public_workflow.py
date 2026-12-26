"""Local-only PDF regression runner. Keep documents and translations out of the published results."""

import argparse
import ipaddress
import os
import re
import sys
import threading
import time
from collections import Counter
from pathlib import Path

import psutil
import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import VERSION, artwork, pipeline, resources, settings, store
from studio.paths import HOME, digest, save


def instrument():
    attempts = []

    def observe(name, args):
        if name == "socket.connect" or name == "socket.getaddrinfo":
            addr = args[1][0] if name == "socket.connect" else args[0]
            try:
                if addr == "localhost" or ipaddress.ip_address(addr).is_loopback:
                    return
            except (TypeError, ValueError):
                pass
            attempts.append(name)
            raise ValueError("No external requests in this test")

    sys.addaudithook(observe)
    return attempts


def summary(blocks, manifest):
    from studio.quality import changes

    stats = {}
    for k, pdf in manifest["outputs"].items():
        stats[k] = dict(
            pages=len(pdf["origins"]),
            sha=pdf["sha256"],
            methods=dict(Counter(s["method"] for spans in pdf["locations"].values() for s in spans)),
            coverage={n: pdf["coverage"][n] for n in ("expected", "visible", "notes", "low", "gaps")},
            audit_flags=dict(Counter(i["reason"] for a in pdf["audit"] for i in a["issues"])),
            protected_regions=sum(a.get("protected_checked", 0) for a in pdf["audit"]),
        )
        assert set(pdf["locations"]) == {b["id"] for b in blocks}
    warnings = Counter(str(r["reason"]) for r in manifest["warnings"])
    return dict(
        blocks=len(blocks),
        translated=sum(not b["preserve"] and b["text"] != b["src"] for b in blocks),
        held=sum(bool(b.get("pending")) for b in blocks),
        preserved=sum(bool(b["preserve"]) for b in blocks),
        scientific_diffs_not_flagged=sum(
            bool(changes(b["src"], b["text"])) and not b.get("issues") and not b.get("confirmed")
            for b in blocks
            if not b["preserve"] and b["text"]
        ),
        draft=manifest["draft"],
        warnings=len(manifest["warnings"]),
        copy_warnings=sum(v for k, v in warnings.items() if "回读" in k or "复制" in k),
        pdf=stats,
    )


def measure(src, opts, attempts, output=None):
    first = None
    start = time.monotonic()
    marks = {}

    def emit(i, n, label):
        if "翻译及校对" in label or "本机并行" in label:
            label = "翻译"
        if label in {
            "核对原件",
            "选择专业术语",
            "检查翻译引擎",
            "翻译",
            "回读检查",
            "写出单语 PDF",
            "写出双语 PDF",
        }:
            marks.setdefault(label, round(time.monotonic() - start, 3))

    before = digest(src)
    uid = store.create(src, opts)
    if output:
        save(output, dict(uid=uid))
    peak = {}
    done = threading.Event()

    def track():
        nonlocal first
        p = psutil.Process()
        while not done.wait(0.2):
            try:
                mem = sum(o.memory_info().rss for o in [p, *p.children(recursive=True)])
                peak["rss_mib"] = max(peak.get("rss_mib", 0), round(mem / 1024**2, 2))
                if first is None and store.job(uid)["calls"]:
                    first = round(time.monotonic() - start, 2)
            except psutil.Error:
                pass

    task = threading.Thread(target=track, daemon=True)
    task.start()
    try:
        run = pipeline.JobRun(uid, store.start(uid, "准备"), emit)
        run.run()
    finally:
        done.set()
        task.join(5)
    seconds = round(time.monotonic() - start, 3)
    job = store.job(uid)
    record = store.record(uid)
    folder, manifest = store.products(uid)
    assert digest(src) == digest(store.original(uid)) == before
    for k, pdf in manifest["outputs"].items():
        assert digest(folder / pdf["file"]) == pdf["sha256"]
        with fitz.open(folder / pdf["file"]) as doc:
            assert len(doc) == len(pdf["origins"])
    return dict(
        source=src.stem,
        sha=before,
        source_unchanged=True,
        protected_art=manifest["protected_art"],
        art_modified=sum(
            bool(b["src"] != b.get("text") or b.get("pending"))
            for b in record["blocks"]
            if artwork.protected(b)
        ),
        missing_reasons=dict(Counter(v["reason"] for v in manifest["coverage"]["details"])),
        warnings_by_reason=dict(Counter(v["reason"] for v in manifest["warnings"])),
        failed=sum(bool(b.get("error")) for b in record["blocks"]),
        resource_mode=opts["performance"],
        version=VERSION,
        engine=opts["engine"],
        runtime=opts["runtime"],
        parallel=opts["parallel"],
        seconds=seconds,
        first_checkpoint_s=first,
        stage_start_s=marks,
        **peak,
        attempts_outside_python_loopback=len(attempts),
        pages=job["page_count"],
        calls=job["calls"],
        cells=sum(bool(b.get("cell")) for b in record["blocks"]),
        warnings_source=sum(bool(p.get("warnings")) for p in record["pages"]),
        ocr_pages=sum(bool(p["ocr"]) for p in record["pages"]),
        **summary(record["blocks"], manifest),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    parser.add_argument("documents", nargs="+", type=Path)
    parser.add_argument(
        "--engine", choices=["argos-en-zh", "hy-18", "hy-7", "hy-3-18", "hy-3-7"], default="argos-en-zh"
    )
    parser.add_argument(
        "--runtime", choices=["llama-cpu", "llama-vulkan", "llama-cuda"], default="llama-vulkan"
    )
    parser.add_argument("--parallel", choices=(1, 2), type=int, default=1)
    parser.add_argument("--resource-mode", choices=("quiet", "balanced", "full"), default="quiet")
    parser.add_argument(
        "--allow-load",
        action="store_true",
        help="Permit a sustained local model benchmark on a dedicated machine",
    )
    args = parser.parse_args()
    if not args.allow_load:
        parser.error("This run loads translation models. Use --allow-load only on an idle test computer.")
    if not os.environ.get("PTS_HOME") or not os.environ.get("PTS_PRIVATE_BASE") or not __debug__:
        raise SystemExit("Provide PTS_HOME (test only) and PTS_PRIVATE_BASE (read-only local resources)")
    if not HOME.is_relative_to(Path(__file__).resolve().parents[1] / ".scratch"):
        raise SystemExit("Use a disposable profile under .scratch")
    for src in args.documents:
        if (
            not re.fullmatch(r"word|openoffice|table|nist|ejm-\d+-\d+-\d{4}", src.stem)
            or src.suffix != ".pdf"
        ):
            raise SystemExit("Only the public fixture set is accepted")
    attempts = instrument()
    store.initialize()
    assert settings.preferences()["strict_offline"] and resources.status(args.engine) == "已安装"
    results = []
    for src in args.documents:
        options = dict(
            engine=args.engine,
            runtime=args.runtime,
            source="en",
            target="zh",
            mode="smart",
            dual="repeat",
            genre="学术论文",
            parallel=args.parallel,
            strict_offline=True,
            performance=args.resource_mode,
            vocabulary="auto",
        )
        try:
            row = measure(src, options, attempts, HOME / (src.stem + ".json"))
            print(src.stem, row["seconds"], row["pdf"]["mono"]["coverage"], flush=True)
        except Exception as exc:
            row = dict(source=src.stem, error=type(exc).__name__)
            print(row, flush=True)
            import traceback

            traceback.print_exc()
        results.append(row)
        save(args.destination, results)
    if attempts or any(
        "error" in r or r["art_modified"] or r["scientific_diffs_not_flagged"] for r in results
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
