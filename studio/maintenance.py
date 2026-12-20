"""Private local snapshots, bounded previews and an allow-listed diagnostic report."""

from __future__ import annotations

import datetime as dt
import os
import platform
import re
import sqlite3
import sys
import tempfile
import uuid
from collections import Counter
from pathlib import Path

from . import VERSION, resources, settings, store, vocabulary
from .paths import HOME, digest, read, save, taskdir

PREVIEW = re.compile(r"p-[a-f0-9]{64}\.png")


def trim_previews(mebibytes, keep=None):
    files = []
    for path in (HOME / "cache").glob("p-*.png"):
        if PREVIEW.fullmatch(path.name) and not path.is_symlink():
            try:
                meta = path.stat()
                files.append((meta.st_mtime_ns, meta.st_size, path))
            except OSError:
                continue
    limit = max(0, mebibytes) * 1024**2
    used = sum(n for stamp, n, p in files)
    freed = 0
    for stamp, n, p in sorted(files):
        if used <= limit:
            break
        if p == keep:
            continue
        try:
            p.unlink()
            used -= n
            freed += n
        except OSError:
            continue
    return freed


def diagnostics():
    import pymupdf
    import PySide6

    known = {
        "RuntimeError",
        "ValueError",
        "TypeError",
        "OSError",
        "TimeoutError",
        "PermissionError",
        "FileNotFoundError",
        "MemoryError",
        "IndexError",
        "AttributeError",
    }
    problems = Counter()
    for path in (HOME / "logs").glob("*.json"):
        try:
            report = read(path, {})
            tag = report.get("type", report.get("error"))
            problems[tag if tag in known else "Other"] += 1
        except (ValueError, OSError, TypeError, AttributeError):
            problems["Other"] += 1
    return {
        "app": VERSION,
        "platform": platform.system(),
        "architecture": platform.machine(),
        "python": platform.python_version(),
        "qt": PySide6.__version__,
        "pymupdf": pymupdf.VersionBind,
        "packaged": bool(getattr(sys, "frozen", False)),
        "components": {k: resources.status(k) for k in resources.CATALOG},
        "errors": dict(problems),
    }


def _copy_item(src, root, dest, stop, expected=""):
    relative = src.relative_to(root)
    if src.resolve() != src or not src.is_file():
        raise ValueError("备份源文件缺失或指向外部位置。")
    path = dest / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as reader, path.open("xb") as writer:
        while chunk := reader.read(1024**2):
            if stop():
                raise InterruptedError()
            writer.write(chunk)
    if digest(path) != (expected or digest(src)):
        raise ValueError("文件核验未通过，请重新备份。")


def snapshot(destination, emit=lambda *args: None, stop=lambda: False):
    """Back up only user content and committed editions, with a stable SQLite snapshot."""
    root = Path(destination).resolve()
    if not root.is_dir() or root.is_relative_to(HOME):
        raise ValueError("请在工作目录以外选择现有的备份位置。")
    name = "译稿备份-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:5]
    target = root / name
    with tempfile.TemporaryDirectory(dir=root, prefix=".pts-backup-") as temp:
        data = Path(temp) / "v2"
        data.mkdir()
        emit(0, 1, "保存任务与修订记录")
        conn = sqlite3.connect(data / "library.sqlite3")
        try:
            with store.db() as source:
                source.backup(conn)
            # A backup represents the active library, excluding discarded documents.
            conn.execute("PRAGMA foreign_keys=ON")
            with conn:
                conn.execute("DELETE FROM jobs WHERE id IN (SELECT job FROM trash)")
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("任务数据库校验未通过。")
            conn.execute("PRAGMA journal_mode=DELETE")
            jobs = conn.execute("SELECT id,sha,revision FROM jobs").fetchall()
            editions = conn.execute("SELECT job,name FROM exports").fetchall()
        finally:
            conn.close()
        if settings.FILE.exists():
            _copy_item(settings.FILE, settings.FILE.parent, data, stop)
        for source in vocabulary.PATH.parent.glob("**/*.json"):
            if (
                source == vocabulary.PATH
                or source.parent.name == "history"
                and re.fullmatch(r"[a-f0-9]{32}\.json", source.name)
            ):
                _copy_item(source, vocabulary.PATH.parent.parent, data, stop)
        total = len(jobs) + len(editions)
        for i, (key, sha, rev) in enumerate(jobs):
            if stop():
                raise InterruptedError()
            emit(i, total, "核对原件与版面")
            if sha:
                _copy_item(store.original(key), HOME, data, stop, sha)
            if rev:
                _copy_item(taskdir(key) / "document.json", HOME, data, stop)
        for i, (key, edition) in enumerate(editions):
            if stop():
                raise InterruptedError()
            emit(i + len(jobs), total, "核对已发布的单语与双语版本")
            folder, manifest = store.products(key, edition)
            if not manifest:
                raise ValueError("已登记的导出清单缺失。")
            _copy_item(folder / "manifest.json", HOME, data, stop)
            for kind in ("mono", "dual"):
                _copy_item(folder / (kind + ".pdf"), HOME, data, stop, manifest["outputs"][kind]["sha256"])
        components = {
            k: {"version": v.version, "sha256": v.sha}
            for k, v in resources.CATALOG.items()
            if resources.status(k) == "已安装"
        }
        save(
            data / "backup.json",
            dict(version=VERSION, tasks=len(jobs), editions=len(editions), components=components),
        )
        if stop():
            raise InterruptedError()
        os.rename(data, target)
    return {"path": str(target), "tasks": len(jobs), "editions": len(editions)}
