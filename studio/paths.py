"""Filesystem boundaries shared by the desktop process and workers."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
ROOT = Path(sys._MEIPASS) if FROZEN else Path(__file__).resolve().parent.parent
APP = Path(sys.executable).parent if FROZEN else ROOT
HOME = Path(
    os.environ.get("PTS_HOME")
    or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PDFTranslationStudio" / "v2")
)
HOME = HOME.resolve()
PRIVATE = bool(os.environ.get("PTS_PRIVATE_BASE"))
RESOURCE_HOME = Path(os.environ["PTS_PRIVATE_BASE"]).resolve() if PRIVATE else HOME


def init_dirs():
    for name in ("jobs", "engines", "models", "cache", "logs", "vocab"):
        (HOME / name).mkdir(parents=True, exist_ok=True)


def atomic(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False, suffix=".tmp") as f:
        tmp = Path(f.name)
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save(path, data):
    atomic(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf8"))


def read(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return default


def digest(path, stop=None):
    with open(path, "rb") as f:
        if stop is None:
            return hashlib.file_digest(f, "sha256").hexdigest()
        import time

        from .performance import io_limit

        limit = io_limit()
        h = hashlib.sha256()
        buf = memoryview(bytearray(2 * 1024**2))
        while True:
            if stop():
                raise InterruptedError()
            started = time.monotonic()
            size = f.readinto(buf)
            if not size:
                return h.hexdigest()
            h.update(buf[:size])
            if limit and (delay := size / limit - (time.monotonic() - started)) > 0:
                time.sleep(delay)


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf8")).hexdigest()


def taskdir(job):
    import re

    if not re.fullmatch("[0-9a-f]{32}", job):
        raise ValueError("任务编号不正确")
    return HOME / "jobs" / job


def worker_cmd(*args):
    return ([sys.executable] if FROZEN else [sys.executable, str(ROOT / "desktop.py")]) + [
        "--worker",
        *map(str, args),
    ]
