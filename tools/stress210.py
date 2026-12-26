"""Real worker checkpoints, cancellation, resume and output verification for long synthetic documents."""

import argparse
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psutil
import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import VERSION, settings, store
from studio.paths import HOME, digest, read, save
from studio.worker import request_path

ROOT = Path(__file__).resolve().parents[1]


def fixture(folder, n):
    path = folder / f"长文档 · {n} 页.pdf"
    with fitz.open() as doc:
        for index in range(n):
            page = doc.new_page()
            page.insert_text((50, 75), "Optical properties of crystals", fontsize=17)
            page.insert_text((50, 140), "A thin sample was placed under the microscope.")
            page.insert_text((50, 190), "We examined the crystal at room temperature.")
            page.insert_text((50, 245), "The properties of this material were measured.")
            page.insert_text((50, 300), f"Specimen {index + 1}", fontsize=10)
            if index == n - 1:
                page.insert_text((50, 370), "The final sample is shown on this page.")
        doc.save(path, no_new_id=True)
    return path


def run(uid, exe, pause=False):
    ticket = uuid.uuid4().hex
    attempt = store.start(uid, "准备")
    save(request_path(ticket, "request"), dict(op="translate", job=uid, attempt=attempt))
    command = [exe] if exe else [sys.executable, str(ROOT / "desktop.py")]
    started = time.monotonic()
    proc = subprocess.Popen(
        [*command, "--worker", ticket],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    peak = 0
    host = psutil.Process(proc.pid)
    stop = first = None
    phases = {}
    try:
        while proc.poll() is None:
            now = time.monotonic()
            current = store.job(uid)
            phases.setdefault(current["state"], round(now - started, 3))
            if first is None and current["calls"] > 0:
                first = round(now - started, 3)
            if pause and stop is None and current["calls"] >= 4:
                assert store.request_stop(uid, attempt)
                request_path(ticket, "cancel").touch()
                stop = now
            try:
                peak = max(peak, sum(p.memory_info().rss for p in [host, *host.children(recursive=True)]))
            except psutil.Error:
                pass
            if now - started > 2400:
                raise TimeoutError("Test exceeded 40 minutes")
            time.sleep(0.05 if pause else 0.2)
    finally:
        if proc.poll() is None:
            request_path(ticket, "cancel").touch()
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(30)
    result = read(request_path(ticket, "result"))
    current = store.job(uid)
    assert result and (bool(result.get("canceled")) if pause else result.get("ok")), result
    return dict(
        stages=phases,
        first_checkpoint_s=first if pause else None,
        seconds=round(time.monotonic() - started, 3),
        stop_s=round(time.monotonic() - stop, 3) if stop else None,
        worker_rss_mib=round(peak / 1024**2, 2),
        total=current["total"],
        saved=current["done"],
        calls=current["calls"],
        state=current["state"],
    )


def test_size(n, exe):
    src = fixture(HOME, n)
    before = digest(src)
    opts = dict(
        engine="argos-en-zh",
        source="en",
        target="zh",
        mode="smart",
        dual="repeat",
        genre="学术论文",
        vocabulary="manual",
        selected=[],
        strict_offline=True,
        performance=settings.preferences()["performance"],
    )
    uid = store.create(src, opts)
    paused = run(uid, exe, True)
    assert paused["state"] == "已暂停" and 0 < paused["saved"] < paused["total"]
    original = {
        b["id"]: b["text"] for b in store.record(uid)["blocks"] if b.get("text") and not b.get("preserve")
    }
    assert original
    print(n, "checkpoint", paused, flush=True)
    resumed = run(uid, exe)
    assert resumed["saved"] == resumed["total"]
    blocks = {b["id"]: b for b in store.record(uid)["blocks"]}
    assert all(blocks[k]["text"] == t for k, t in original.items())
    folder, manifest = store.products(uid)
    assert digest(store.original(uid)) == before == digest(src) == manifest["source"]
    last = next(b for b in blocks.values() if b["src"].startswith("The final sample"))
    assert last["text"] and last["src"] != last["text"] and not last.get("pending")
    checks = {}
    for name, data in manifest["outputs"].items():
        assert data["origins"] == list(range(n))
        assert set(data["locations"]) == set(blocks)
        assert all(
            spans and all(s["page"] == blocks[k]["page"] for s in spans)
            for k, spans in data["locations"].items()
        )
        path = folder / data["file"]
        assert digest(path) == data["sha256"]
        with fitz.open(path) as doc:
            assert len(doc) == n and "".join(last["text"].split()) in "".join(doc[-1].get_text().split())
        checks[name] = dict(
            output_sha=data["sha256"],
            pages=n,
            all_mapped=True,
            tail_copy=True,
            audit_flags=sum(len(a["issues"]) for a in data["audit"]),
            **{k: data["coverage"][k] for k in ["expected", "visible", "notes", "gaps", "low"]},
        )
    reused = sum(bool(b.get("reused")) for b in blocks.values())
    assert reused > n
    return dict(
        version=VERSION,
        entry="frozen" if exe else "source",
        resource_mode=opts["performance"],
        strict_offline=True,
        engine=opts["engine"],
        pages=n,
        input_sha=before,
        original_unchanged=True,
        paused=paused,
        resumed=resumed,
        checkpoints_preserved=len(original),
        reused=reused,
        outputs=checks,
    )


if __name__ == "__main__":
    from studio.paths import PRIVATE

    parser = argparse.ArgumentParser()
    parser.add_argument("result", type=Path)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--pages", nargs="+", type=int, default=[100, 300])
    parser.add_argument(
        "--allow-load",
        action="store_true",
        help="Permit a sustained local model benchmark on a dedicated machine",
    )
    args = parser.parse_args()
    if not args.allow_load:
        parser.error("This run loads translation models. Use --allow-load only on an idle test computer.")
    if (
        not PRIVATE
        or not __debug__
        or not HOME.is_relative_to(ROOT / ".scratch")
        or not settings.preferences()["strict_offline"]
    ):
        raise SystemExit("Use a disposable strict offline PTS_HOME and PTS_PRIVATE_BASE.")
    store.initialize()
    results = []
    for n in args.pages:
        row = test_size(n, args.exe)
        results.append(row)
        save(args.result, results)
        print(n, row["resumed"], row["reused"], flush=True)
