"""Desktop responsiveness without loading any real translation model."""

import os
import subprocess
import sys
import uuid
from threading import Event
from types import SimpleNamespace

import pytest

from studio import inference, paths, pipeline, settings, store, tasks, trial, worker
from studio import performance as perf

from .samples import short
from .test_desktop import window


def test_legacy_profile_and_global_worker_override(monkeypatch):
    paths.save(settings.FILE, dict(runtime="llama-vulkan", parallel=4, gpu_layers=99))
    prefs = settings.preferences()
    assert prefs["performance"] == "quiet"
    assert prefs["runtime"] == "llama-vulkan"
    opts = dict(settings.snapshot(prefs), performance="full", context_size=8192)
    monkeypatch.setattr(perf, "_active", perf.policy("quiet", 4))
    run = perf.effective(opts)
    assert (run["parallel"], run["gpu_layers"], run["context_size"]) == (1, 0, 8192)
    assert (opts["parallel"], opts["gpu_layers"], opts["performance"]) == (4, 99, "full")
    assert perf.current(opts).threads == 1
    assert perf.policy("quiet", 32).threads == 2
    assert perf.policy("other", 16) == perf.policy("quiet", 16)
    monkeypatch.setattr(perf, "_active", perf.policy("balanced", 16))
    assert perf.effective(opts)["gpu_layers"] == 16
    assert perf.effective(opts)["parallel"] == 1
    assert perf.current(opts).threads == 4
    assert perf.thread_env(perf.policy("full")) == {}
    monkeypatch.setattr(perf, "_active", perf.policy("full", 16))
    assert perf.effective(opts) == opts


def test_resource_pause_before_loading_and_between_segments(monkeypatch):
    monkeypatch.setattr(perf, "memory", lambda: (4096, 1050))
    monkeypatch.setattr(inference, "verify", lambda *_: pytest.fail("unnecessary disk read"))
    with pytest.raises(perf.ResourcePause, match="内存保护"):
        inference.LocalServer("hy-3-7", "llama-vulkan", lambda *_: None, lambda: False)
    now = [100.0]
    monkeypatch.setattr(perf, "time", SimpleNamespace(monotonic=lambda: now[0]))
    stop = perf.guard(lambda: False)
    assert not stop()
    monkeypatch.setattr(perf, "memory", lambda: (4096, 450))
    assert not stop()
    now[0] += 2.05
    with pytest.raises(perf.ResourcePause, match="450 MiB"):
        stop()
    assert perf.guard(lambda: True)()


def test_pressure_persists_clear_worker_message(tmp_path, monkeypatch):
    ticket = uuid.uuid4().hex
    monkeypatch.setattr(worker, "HOME", tmp_path)
    monkeypatch.setattr(perf, "constrain", lambda p: True)
    monkeypatch.setattr(perf, "memory", lambda: (8192, 140))
    monkeypatch.setattr(worker, "execute", lambda *_: pytest.fail("must pause before work"))
    old = dict(settings.snapshot(settings.defaults()), performance="full", parallel=4)
    key = store.create(short(tmp_path / "job.pdf"), old)
    paths.save(
        worker.request_path(ticket, "request"),
        dict(job=key, attempt=store.start(key, "准备"), op="translate"),
    )
    assert worker.main(ticket) == 1
    reply = paths.read(worker.request_path(ticket, "result"))
    assert reply["pressure"] and reply["canceled"] and "内存" in reply["message"]
    saved = store.job(key)
    assert saved["state"] == "已暂停" and saved["settings"]["parallel"] == 4 and saved["calls"] == 0


def test_quiet_uses_single_slot_cpu_server_and_low_priority(tmp_path, monkeypatch):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"mock")
    monkeypatch.setattr(inference, "verify", lambda *a: tmp_path)
    monkeypatch.setattr(inference, "check_gguf", lambda *a: None)
    monkeypatch.setattr(perf, "memory", lambda: (16384, 13333))
    monkeypatch.setattr(perf, "_active", perf.policy("quiet", 4))
    observed = {}

    def start(args, **kwargs):
        observed.update(kwargs, args=args)
        raise RuntimeError("stubbed")

    monkeypatch.setattr(inference.subprocess, "Popen", start)
    with pytest.raises(RuntimeError, match="stubbed"):
        inference.LocalServer(
            "hy-3-18",
            "llama-vulkan",
            lambda *_: None,
            lambda: False,
            dict(performance="full", parallel=4, gpu_layers=99, context_size=8192),
        )
    argv = observed["args"]
    for key, val in {
        "-np": "1",
        "-t": "1",
        "-tb": "1",
        "-ngl": "0",
        "--device": "none",
        "--poll": "0",
        "-c": "8192",
    }.items():
        assert argv[argv.index(key) + 1] == val
    if os.name == "nt":
        assert observed["creationflags"] & subprocess.BELOW_NORMAL_PRIORITY_CLASS
    assert observed["env"]["OMP_NUM_THREADS"] == "1"
    assert observed["env"]["OMP_WAIT_POLICY"] == "PASSIVE"


def test_pause_all_from_visible_bar_keeps_non_compute_work(qtbot, tmp_path, monkeypatch):
    w = window(qtbot)
    q = w.queue
    pdf = short(tmp_path / "resume.pdf")
    keys = [store.create(pdf, settings.snapshot(w.prefs)) for _ in range(3)]
    monkeypatch.setattr(tasks.Process, "launch", lambda self: None)
    stopped = []
    monkeypatch.setattr(tasks.Process, "cancel", lambda self: stopped.append(self.data["job"]))
    for key in keys:
        q.append(dict(job=key, op="translate"))
    q.append(dict(op="backup"))
    assert w.compute_bar.isVisible()
    w.pause_compute.click()
    assert stopped == [keys[0]]
    assert store.job(keys[0])["state"] == "正在停止"
    assert all(store.job(k)["state"] == "已暂停" for k in keys[1:])
    assert [v["op"] for v in q.waiting] == ["backup"]
    q.waiting.clear()
    q.finish(dict(ok=False, canceled=True))
    assert not w.compute_bar.isVisible() and not q.computing()


def test_resource_settings_and_trial_gate(qtbot):
    w = window(qtbot)
    prefs = w.get_page("settings")
    ui = prefs.options
    assert ui["performance"].value() == "quiet" and not ui["gpu_layers"].isEnabled()
    with pytest.raises(ValueError, match="性能优先"):
        trial.compare(dict(engine="hy-3-7"), lambda *_: None, lambda: False)
    ui["performance"].choose("balanced")
    assert ui["gpu_layers"].isEnabled() and not ui["parallel"].isEnabled()
    ui["performance"].choose("full")
    assert ui["parallel"].isEnabled() and settings.preferences()["performance"] == "full"


def test_only_explicit_full_prefetch_closes_after_failed_parse(monkeypatch):
    calls = []

    class Fake:
        def __init__(self, *args):
            pass

        def __enter__(self):
            calls.append("enter")
            return self

        def __exit__(self, *exc):
            calls.append("exit")

    monkeypatch.setattr(pipeline, "Engine", Fake)
    job = dict(
        settings=dict(engine="hy-3-18", runtime="llama-vulkan", parallel=2), revision=0, readonly=False
    )
    with pipeline._warmup(job, lambda: False) as obj:
        assert obj is None
    assert not calls
    job["settings"]["performance"] = "full"
    with pytest.raises(ValueError, match="parse"):
        with pipeline._warmup(job, lambda: False) as future:
            assert future.result(timeout=5)
            raise ValueError("parse")
    assert calls == ["enter", "exit"]


def test_refill_released_slot_without_reordering_checkpoints():
    third = Event()

    class Local:
        calls = tokens = 0

        def translate(self, src, terms, context=""):
            if src == "first":
                assert third.wait(3)
            if src == "third":
                third.set()
            self.calls += 1
            return "译文" + src

    blocks = [dict(src=s, kind="text", terms=[], text="") for s in ("first", "second", "third", "fourth")]
    results = list(
        pipeline._parallel(Local(), blocks, dict(target="zh", parallel=2, auto_fix=False), {}, lambda: False)
    )
    assert [r["src"] for r, _, _ in results] == ["first", "second", "third", "fourth"]
    assert sum(n for _, n, _ in results) == 4


@pytest.mark.skipif(os.name != "nt", reason="Windows job objects")
def test_capped_worker_can_still_bind_and_close_a_child():
    code = """
import subprocess, sys
from studio import performance, inference
performance.constrain(performance.policy("quiet", 2))
child=subprocess.Popen([sys._base_executable,'-c','import sys;sys.stdin.buffer.read()'],stdin=subprocess.PIPE)
try:
    handle=inference._bind(child)
    assert child.poll() is None
    assert inference.ctypes.windll.kernel32.CloseHandle(handle)
    # Closing the last job handle can terminate with exit code zero on Windows.
    child.wait(6)
    assert child.returncode is not None
finally:
    child.stdin.close()
    if child.poll() is None:
        child.kill()
        child.wait(4)
"""
    subprocess.run([sys.executable, "-c", code], check=True, timeout=15)


def test_model_verify_stream_can_stop_and_keeps_digest(tmp_path, monkeypatch):
    source = tmp_path / "file.bin"
    source.write_bytes(b"paper" * (1024**2 // 2))
    assert paths.digest(source) == paths.digest(source, lambda: False)
    checks = iter([False, True])
    with pytest.raises(InterruptedError):
        paths.digest(source, lambda: next(checks))
    monkeypatch.setattr(perf, "_active", perf.policy("quiet", 2))
    assert perf.io_limit() == 96 * perf.MIB


def test_release_only_recreatable_ocr_memory(monkeypatch):
    from studio import documents

    monkeypatch.setitem(vars(documents), "_rapid", object())
    shrink = []
    fake = SimpleNamespace(TOOLS=SimpleNamespace(store_shrink=shrink.append, store_size=90 * perf.MIB))
    monkeypatch.setattr(documents, "fitz", fake)
    perf.trim_pdf(fake, 0)
    assert not shrink
    perf.trim_pdf(fake, 3)
    documents.release_ocr()
    assert not hasattr(documents, "_rapid") and shrink == [100, 100]
    monkeypatch.setattr(perf, "_active", perf.policy("full"))
    perf.trim_pdf(fake, release=True)
    assert len(shrink) == 2
