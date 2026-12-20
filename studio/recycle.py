"""Reversible per-job removal. Permanent cleanup only touches known studio files."""

from __future__ import annotations

import re
import time
from pathlib import Path

from . import store
from .paths import HOME, taskdir

_EDITION = re.compile(
    r"(?:r\d{5,}-(?:smart|strict|reading)-(?:repeat|paragraph|fixed)-[a-f0-9]{8}|\.writing-[a-f0-9]{32})"
)
_FILES = {"original.pdf", "document.json", "original.copying"}
_OUTPUTS = {"mono.pdf", "dual.pdf", "manifest.json"}


def count():
    with store.db() as c:
        return c.execute("SELECT count(*) FROM trash").fetchone()[0]


def _idle(c, key):
    row = c.execute("SELECT state FROM jobs WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("找不到任务，请刷新列表。")
    if row[0] in store.BUSY | {"排队"}:
        raise ValueError("请先暂停此任务，待后台处理结束后再删除。")


def move(key):
    taskdir(key)  # validate id even when a failed job has no files
    with store.db(True) as c:
        _idle(c, key)
        if c.execute("SELECT 1 FROM trash WHERE job=?", (key,)).fetchone():
            raise ValueError("此任务已在回收站中。")
        c.execute("INSERT INTO trash(job,stamp) VALUES(?,?)", (key, time.time()))


def restore(key):
    with store.db(True) as c:
        if not c.execute("DELETE FROM trash WHERE job=? AND purging=0", (key,)).rowcount:
            raise ValueError("任务已还原或已开始永久删除，无法再次还原。")


def _owned_paths(root):
    """Fail closed on junctions, symlinks, or unrelated files in an internal folder."""
    if root.is_symlink() or root.is_junction() or root.resolve() != root:
        raise ValueError("任务目录指向其他位置，已停止清理。")
    if not root.exists():
        return []
    if not root.is_dir():
        raise ValueError("任务目录异常，已停止清理。")
    items = []

    def visit(folder, level):
        for p in folder.iterdir():
            if p.is_symlink() or p.is_junction() or p.resolve() != p:
                raise ValueError("任务目录含链接，已停止清理。")
            if p.is_file() and ((level == 0 and p.name in _FILES) or (level == 2 and p.name in _OUTPUTS)):
                items.append(p)
            elif p.is_dir() and (
                (level == 0 and p.name == "exports") or (level == 1 and _EDITION.fullmatch(p.name))
            ):
                visit(p, level + 1)
            else:
                raise ValueError("任务目录中有额外文件。请先将这些文件移出，再永久删除。")
        items.append(folder)

    visit(root, 0)
    return items


def purge(key):
    """After explicit confirmation, remove only a previously recycled, idle job."""
    root = taskdir(key)
    if root.parent != HOME / "jobs" or root.name != key:
        raise ValueError("任务目录不正确。")
    with store.db(True) as c:
        _idle(c, key)
        if not c.execute("SELECT 1 FROM trash WHERE job=?", (key,)).fetchone():
            raise ValueError("只能永久删除回收站中的任务。")
        paths = _owned_paths(root)
        # A new job can use an earlier task's copy as input before it has its own copy.
        for row in c.execute("SELECT source FROM jobs WHERE sha='' OR id=?", (key,)):
            if Path(row[0]).resolve().is_relative_to(root):
                raise ValueError("任务目录中有仍在使用的源文件，请先保留源文件并完成相关任务。")
        c.execute("UPDATE trash SET purging=1 WHERE job=?", (key,))
    # Leave the row in the bin if interrupted. A partially emptied task can only
    # be retried, never restored with silently missing revisions.
    for p in paths:
        if p.resolve() != p or p.is_symlink() or p.is_junction():
            raise ValueError("任务目录已变化，请检查文件后重试。")
        if p.is_dir():
            p.rmdir()
        else:
            p.unlink()
    with store.db(True) as c:
        c.execute("DELETE FROM jobs WHERE id=? AND id IN (SELECT job FROM trash WHERE purging=1)", (key,))
