"""SQLite task and revision store. All mutations are transactional."""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from .paths import HOME, digest, init_dirs, read, save, taskdir
from .quality import accept, diagnose, needs_review, review_result
from .visibility import summary

DB = HOME / "library.sqlite3"
BUSY = {"准备", "分析", "翻译", "重译", "试排", "导出", "正在停止"}


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


@contextmanager
def db(write=False):
    conn = sqlite3.connect(DB, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize(recover=False):
    init_dirs()
    with db() as conn:
        if conn.execute("PRAGMA user_version").fetchone()[0] > 2:
            raise ValueError("此工作库由新版程序创建。请使用兼容版本，或在独立目录中恢复备份。")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(
          id TEXT PRIMARY KEY, name TEXT NOT NULL,source TEXT NOT NULL, sha TEXT NOT NULL DEFAULT '',
          settings TEXT NOT NULL, state TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
          revision INTEGER NOT NULL DEFAULT 0, latest TEXT NOT NULL DEFAULT '', pending INTEGER NOT NULL DEFAULT 0,
          page_count INTEGER NOT NULL DEFAULT 0,done INTEGER NOT NULL DEFAULT 0,total INTEGER NOT NULL DEFAULT 0,
          calls INTEGER NOT NULL DEFAULT 0,tokens INTEGER NOT NULL DEFAULT 0,attempt INTEGER NOT NULL DEFAULT 0,
          created REAL NOT NULL,updated REAL NOT NULL,readonly INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS blocks(
          job TEXT REFERENCES jobs(id) ON DELETE CASCADE, bid TEXT NOT NULL, pos INTEGER NOT NULL,
          data TEXT NOT NULL,translated INTEGER NOT NULL, flag INTEGER NOT NULL,
          PRIMARY KEY(job,bid));
        CREATE INDEX IF NOT EXISTS block_order ON blocks(job,pos);
        CREATE TABLE IF NOT EXISTS edits(
          number INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT REFERENCES jobs(id) ON DELETE CASCADE,
          rev INTEGER NOT NULL, bid TEXT NOT NULL, action TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL,
          stamp REAL NOT NULL, undone INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS exports(
          job TEXT REFERENCES jobs(id) ON DELETE CASCADE, rev INTEGER NOT NULL, name TEXT NOT NULL,
          mode TEXT NOT NULL, dual TEXT NOT NULL, draft INTEGER NOT NULL, stamp REAL NOT NULL,
          PRIMARY KEY(job,name));
        CREATE TABLE IF NOT EXISTS events(
          job TEXT REFERENCES jobs(id) ON DELETE CASCADE, stamp REAL NOT NULL,state TEXT NOT NULL,message TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS trash(
          job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
          stamp REAL NOT NULL, purging INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS page_versions(
        job TEXT REFERENCES jobs(id) ON DELETE CASCADE,page INTEGER,meta TEXT,PRIMARY KEY(job,page));
        PRAGMA user_version=2;
        """)
        from . import library, usage

        conn.executescript(library.SCHEMA + usage.SCHEMA)
        if recover:
            states = tuple(BUSY | {"排队"})
            placeholders = ",".join("?" for _ in states)
            interrupted = conn.execute(
                f"""UPDATE jobs SET state='已中断',message=CASE
                     WHEN revision=0 AND sha='' THEN '上次未能启动。点击「继续」即可，无需重新导入。'
                     ELSE '上次运行未结束，可继续已保存进度。' END
                   WHERE state IN ({placeholders}) AND id NOT IN (SELECT job FROM trash) RETURNING id,created""",
                states,
            ).fetchall()
            if interrupted:
                return max(interrupted, key=lambda row: row["created"])["id"]


def _object(row):
    if not row:
        raise ValueError("找不到此任务。")
    o = dict(row)
    o["settings"] = json.loads(o["settings"])
    return o


def job(key):
    with db() as c:
        _active(c, key)
        return _object(c.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone())


def _active(c, key):
    if c.execute("SELECT 1 FROM trash WHERE job=?", (key,)).fetchone():
        raise ValueError("任务已移到回收站，请先还原。")


def all_jobs(trashed=False):
    with db() as c:
        query = (
            "SELECT j.*,t.stamp AS removed,t.purging FROM trash t JOIN jobs j ON j.id=t.job ORDER BY t.stamp DESC"
            if trashed
            else "SELECT * FROM jobs WHERE id NOT IN (SELECT job FROM trash) ORDER BY created DESC"
        )
        return [_object(v) for v in c.execute(query)]


def _safe(settings):
    # Keep only public configuration fields in snapshots. Credentials live in the OS.
    keys = {
        "target",
        "source",
        "engine",
        "endpoint",
        "model",
        "runtime",
        "genre",
        "mode",
        "dual",
        "continuation",
        "journal",
        "ocr",
        "pages",
        "qps",
        "vocabulary",
        "selected",
        "excluded",
        "auto_fix",
        "skip_review",
        "use_candidates",
        "prefer_complete",
        "context",
        "quality",
        "engine_version",
        "runtime_version",
        "glossary_hash",
        "estimated_cost",
        "source_language",
        "strict_offline",
        "call_limit",
        "tm_scope",
        "performance",
        "gpu_layers",
        "gpu_index",
        "cpu_fallback",
        "backend_label",
        "context_size",
        "kv_type",
        "parallel",
        "profile",
        "review_engine",
    }
    return {k: v for k, v in settings.items() if k in keys}


@lru_cache(2048)
def legacy_scan(key, revision):
    """Flag earlier scan jobs without changing their records, files or billed work."""
    if not revision:
        return False
    try:
        meta = read(taskdir(key) / "document.json", {})
    except (OSError, ValueError):
        return False
    if not isinstance(meta, dict) or not any(
        p.get("scan") and "backdrop" not in p for p in meta.get("pages", [])
    ):
        return False
    from .scans import prose

    with db() as c:
        rows = c.execute(
            """SELECT json_extract(data,'$.src') FROM blocks
               WHERE job=? AND json_extract(data,'$.kind')='figure'
               AND json_extract(data,'$.preserve')=1 AND length(json_extract(data,'$.src'))>=35
               LIMIT 30""",
            (key,),
        )
        return sum(prose(row[0]) for row in rows) >= 3


def create(source, settings, readonly=False):
    src = Path(source).resolve()
    if not src.is_file() or src.suffix.lower() != ".pdf":
        raise ValueError("请选择已有的 PDF 文件。")
    uid = uuid.uuid4().hex
    now = time.time()
    folder = taskdir(uid)
    folder.mkdir(parents=True)
    with db(True) as c:
        name = src.name
        if name == "original.pdf" and src.parent.parent == HOME / "jobs":
            prior = c.execute("SELECT name FROM jobs WHERE id=?", (src.parent.name,)).fetchone()
            if prior and Path(prior[0]).name == prior[0]:
                name = prior[0]
        c.execute(
            "INSERT INTO jobs(id,name,source,settings,state,created,updated,readonly) VALUES(?,?,?,?,?,?,?,?)",
            (uid, name, str(src), encode(_safe(settings)), "排队", now, now, int(readonly)),
        )
    return uid


def start(key, state):
    with db(True) as c:
        _active(c, key)
        c.execute(
            "UPDATE jobs SET attempt=attempt+1,state=?,message='',updated=? WHERE id=?",
            (state, time.time(), key),
        )
        att = c.execute("SELECT attempt FROM jobs WHERE id=?", (key,)).fetchone()[0]
        return att


def check_attempt(c, key, att):
    _active(c, key)
    if att is not None:
        row = c.execute("SELECT attempt FROM jobs WHERE id=?", (key,)).fetchone()
        if not row or row[0] != att:
            raise InterruptedError()


def set_state(key, state, message="", attempt=None):
    now = time.time()
    with db(True) as c:
        check_attempt(c, key, attempt)
        c.execute("UPDATE jobs SET state=?,message=?,updated=? WHERE id=?", (state, message, now, key))
        c.execute("INSERT INTO events VALUES(?,?,?,?)", (key, now, state, message))


def request_stop(key, attempt):
    # A click just after publication must not replace a terminal state.
    with db(True) as c:
        row = c.execute("SELECT state, attempt FROM jobs WHERE id=?", (key,)).fetchone()
        if row and row["attempt"] == attempt and row["state"] in BUSY:
            c.execute("UPDATE jobs SET state='正在停止',updated=? WHERE id=?", (time.time(), key))
            return True
    return False


def original(key):
    return taskdir(key) / "original.pdf"


def ensure_original(key, stop=lambda: False):
    value = job(key)
    path = original(key)
    if value["sha"]:
        if not path.is_file() or digest(path) != value["sha"]:
            raise ValueError("任务原件缺失或变化，已停止以防止修订错位。")
        return path
    src = Path(value["source"])
    if not src.is_file():
        raise ValueError("原文件已移动，无法创建任务副本。")
    temp = path.with_suffix(".copying")
    try:
        with src.open("rb") as f, temp.open("wb") as out:
            while buf := f.read(1024**2):
                if stop():
                    raise InterruptedError()
                out.write(buf)
        sha = digest(temp)
        if sha != digest(src):
            raise ValueError("拷贝时源文件改变，请重试。")
        os.replace(temp, path)
        with db(True) as c:
            c.execute("UPDATE jobs SET sha=? WHERE id=?", (sha, key))
    finally:
        temp.unlink(missing_ok=True)
    return path


def _flags(b):
    done = int(bool(b.get("preserve") or b.get("confirmed") or (b.get("text") and not b.get("error"))))
    return done, int(needs_review(b))


def missing_pages(key):
    from collections import Counter

    from .export_policy import needs_translation

    job, doc = checkpoint_view(key)
    return dict(
        sorted(
            Counter(
                b["page"]
                for b in doc["blocks"]
                if not doc["pages"][b["page"]].get("skip")
                and needs_translation(b, job["settings"].get("target"))
            ).items()
        )
    )


def failed_pages(key):
    """Page -> number of retryable failures. Never treat an untouched block as a retry."""
    with db() as c:
        return dict(
            c.execute(
                """SELECT json_extract(data,'$.page'), count(*) FROM blocks
             WHERE job=? AND translated=0 AND flag=1
             AND length(json_extract(data,'$.error'))>0
             AND (coalesce(json_extract(data,'$.art_label'),0)=1
                  OR (json_extract(data,'$.kind') NOT IN ('cell','figure')
             AND json_extract(data,'$.cell') IS NULL
             AND coalesce(json_extract(data,'$.inside_art'),0)=0))
             AND coalesce(json_extract(data,'$.locked'),0)=0
             AND coalesce(json_extract(data,'$.confirmed'),0)=0
             AND coalesce(json_extract(data,'$.preserve'),0)=0
             GROUP BY 1 ORDER BY 1""",
                (key,),
            )
        )


def seed(key, record, settings, attempt):
    seq = record["blocks"]
    save(taskdir(key) / "document.json", {k: v for k, v in record.items() if k != "blocks"})
    done = sum(_flags(b)[0] for b in seq)
    flagged = sum(_flags(b)[1] for b in seq)
    with db(True) as c:
        check_attempt(c, key, attempt)
        if c.execute("SELECT revision FROM jobs WHERE id=?", (key,)).fetchone()[0]:
            raise ValueError("此任务已有修订，不能覆盖。")
        if record.get("title") or record.get("doi"):
            c.execute(
                "INSERT OR IGNORE INTO bookshelf VALUES(?,?,?,?)",
                (key, record.get("title", ""), record.get("doi", ""), ""),
            )
        c.executemany(
            "INSERT INTO blocks VALUES(?,?,?,?,?,?)",
            [(key, b["id"], i, encode(b), *_flags(b)) for i, b in enumerate(seq)],
        )
        c.execute(
            "UPDATE jobs SET settings=?,page_count=?,revision=1,done=?,total=?,pending=?,updated=? WHERE id=?",
            (encode(_safe(settings)), len(record["pages"]), done, len(seq), flagged, time.time(), key),
        )


def record(key):
    return checkpoint_view(key)[1]


def checkpoint_view(key, *, allow_empty=False):
    """Read committed job metadata, page revisions and blocks from one SQLite snapshot."""
    with db() as c:
        c.execute("BEGIN")
        _active(c, key)
        meta = _object(c.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone())
        if not meta["revision"] and allow_empty:
            return meta, None
        return meta, _record_in(c, key)


def _record_in(c, key):
    obj = read(taskdir(key) / "document.json")
    if not obj:
        raise ValueError("任务尚未解析。")
    for p, data in c.execute("SELECT page,meta FROM page_versions WHERE job=?", (key,)):
        obj["pages"][p] = json.loads(data)
    obj["blocks"] = [
        json.loads(b[0]) for b in c.execute("SELECT data FROM blocks WHERE job=? ORDER BY pos", (key,))
    ]
    return obj


def _load(c, key, bid):
    row = c.execute("SELECT data FROM blocks WHERE job=? AND bid=?", (key, bid)).fetchone()
    if row is None:
        raise ValueError("段落不属于当前文档。")
    return json.loads(row[0])


def _store(c, key, old, new, rev=None, action="", calls=0, tokens=0):
    if old["id"] != new["id"] or old["src"] != new["src"]:
        raise ValueError("原文映射发生变化。")
    flags = _flags(new)
    prev = _flags(old)
    bid = new["id"]
    body = encode(new)
    c.execute("UPDATE blocks SET data=?,translated=?,flag=? WHERE job=? AND bid=?", (body, *flags, key, bid))
    if action:
        c.execute(
            "INSERT INTO edits(job,rev,bid,action,before,after,stamp) VALUES(?,?,?,?,?,?,?)",
            (key, rev, bid, action, encode(old), body, time.time()),
        )
    c.execute(
        """UPDATE jobs SET done=done+?,pending=pending+?,revision=coalesce(?,revision),
          calls=calls+?,tokens=tokens+?,updated=? WHERE id=?""",
        (flags[0] - prev[0], flags[1] - prev[1], rev, calls, tokens, time.time(), key),
    )


def set_limit(key, limit):
    with db(True) as c:
        _active(c, key)
        job = _object(c.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone())
        if job["state"] in BUSY | {"排队"} or not 0 <= limit <= 1000000:
            raise ValueError("请在任务空闲时设置请求上限。")
        c.execute(
            "UPDATE jobs SET settings=? WHERE id=?", (encode({**job["settings"], "call_limit": limit}), key)
        )


def backend_label(key, attempt, label):
    with db(True) as c:
        check_attempt(c, key, attempt)
        data = json.loads(c.execute("SELECT settings FROM jobs WHERE id=?", (key,)).fetchone()[0])
        data["backend_label"] = label[:210]
        c.execute("UPDATE jobs SET settings=? WHERE id=?", (encode(data), key))


def next_pass(key, attempt):
    with db(True) as c:
        check_attempt(c, key, attempt)
        c.execute("UPDATE jobs SET revision=revision+1 WHERE id=?", (key,))
        return c.execute("SELECT revision FROM jobs WHERE id=?", (key,)).fetchone()[0]


def checkpoint(key, block, rev, attempt, calls, tokens):
    with db(True) as c:
        check_attempt(c, key, attempt)
        current = c.execute("SELECT revision FROM jobs WHERE id=?", (key,)).fetchone()[0]
        if current != rev:
            raise ValueError("译稿已变化，未覆盖较新修订。")
        old = _load(c, key, block["id"])
        if old.get("confirmed"):
            return
        _store(c, key, old, block, None, "", calls, tokens)


def edit(key, bid, action, text="", *, expected=None, calls=0, tokens=0, attempt=None):
    with db(True) as c:
        check_attempt(c, key, attempt)
        value = _object(c.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone())
        if value["readonly"]:
            raise ValueError("只读历史成品不能修订。")
        if expected is not None and expected != value["revision"] and action != "局部重译":
            raise ValueError("译稿已更新，请重新打开校对。")
        if value["state"] in BUSY and value["state"] != "重译":
            raise ValueError("当前任务正在运行，请等本次操作结束。")
        before = _load(c, key, bid)
        b = json.loads(encode(before))
        if action == "局部重译":
            if not text.strip():
                raise ValueError("重译结果为空。")
            b.pop("error", None)
            if expected is not None and expected != value["revision"]:
                b.update(pending=text, reason="保留更新的修订", issues=["保留更新的修订"])
            else:
                review_result(
                    b,
                    text,
                    value["settings"]["target"],
                    retry=True,
                    auto_fix=value["settings"].get("auto_fix", True),
                )
            b.pop("second_opinion", None)
            b["retranslated"] = text
        elif action == "接受候选":
            accept(b, b.get("pending", ""))
        elif action == "还原初译":
            text = b.get("initial") or b["src"]
            accept(b, text)
        elif action == "撤销自动修复":
            auto = b.get("auto", [])
            if not auto:
                raise ValueError("没有自动修复记录。")
            original, _, reason = auto.pop()
            b.pop("confirmed", None)
            if reason in ("本机保留数值与术语重译", "离线未知词修复") or reason.startswith("逐句修复"):
                b["text"] = ""
                review_result(b, original, value["settings"]["target"], auto_fix=False)
            else:
                b["text"] = original
                b["issues"] = diagnose(b, value["settings"]["target"])
        elif action == "保留原文":
            accept(b, b["src"])
            b["preserve"] = True
        elif action == "拒绝候选":
            b.pop("pending", None)
            b.pop("reason", None)
            b["issues"] = [] if b.get("confirmed") else diagnose(b, value["settings"]["target"])
        elif action == "标记误报":
            accept(b, b["text"] or b["src"])
        elif action in ("人工修订", "确认译文", "恢复版本"):
            accept(b, text)
        else:
            raise ValueError("不支持的修订动作。")
        rev = value["revision"] + 1
        _store(c, key, before, b, rev, action, calls, tokens)
        c.execute("UPDATE jobs SET state='已修订',message='需要重新试排' WHERE id=?", (key,))
    return rev


def undo(key):
    with db(True) as c:
        _active(c, key)
        value = _object(c.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone())
        if value["state"] in BUSY:
            raise ValueError("请等待当前操作结束。")
        row = c.execute(
            "SELECT * FROM edits WHERE job=? AND undone=0 AND action!='撤销' ORDER BY number DESC LIMIT 1",
            (key,),
        ).fetchone()
        if not row:
            raise ValueError("暂无可撤销的修订。")
        if row["action"] == "术语统一建议":
            group = c.execute(
                "SELECT * FROM edits WHERE job=? AND rev=? AND action=? AND undone=0",
                (key, row["rev"], row["action"]),
            ).fetchall()
            for e in group:
                before = _load(c, key, e["bid"])
                store_old = json.loads(e["before"])
                _store(c, key, before, store_old, value["revision"] + 1, "撤销")
                c.execute("UPDATE edits SET undone=1 WHERE number=?", (e["number"],))
            c.execute("UPDATE jobs SET state='已修订',message='已撤销一批术语建议' WHERE id=?", (key,))
            return row["bid"]
        if row["bid"].startswith("@page:"):
            from .structure import write_page

            snap = json.loads(row["before"])
            write_page(c, key, snap, value["revision"] + 1)
            c.execute("UPDATE edits SET undone=1 WHERE number=?", (row["number"],))
            return snap["blocks"][0]["id"] if snap["blocks"] else None
        before = _load(c, key, row["bid"])
        previous = json.loads(row["before"])
        _store(c, key, before, previous, value["revision"] + 1, "撤销")
        c.execute("UPDATE edits SET undone=1 WHERE number=?", (row["number"],))
        c.execute("UPDATE jobs SET state='已修订',message='已撤销，需要重新试排' WHERE id=?", (key,))
        return row["bid"]


def history(key, bid):
    with db() as c:
        return [
            dict(r)
            for r in c.execute("SELECT * FROM edits WHERE job=? AND bid=? ORDER BY number DESC", (key, bid))
        ]


def publish(key, folder, manifest, attempt, *, remember_review=False):
    version = manifest["revision"]
    settings = job(key)["settings"]
    settings.update(
        mode=manifest["mode"], dual=manifest["dual_mode"], continuation=manifest["mode"] == "complete"
    )
    if remember_review and manifest.get("review_skipped"):
        settings.update(skip_review=True, use_candidates=True)
    count = len(manifest["unresolved"])
    warnings = len(manifest["warnings"])
    state = "待校对" if manifest["draft"] else "已完成"
    msg = f"{count} 段待核查 · {warnings} 项版面提示" if manifest["draft"] else "单语与双语 PDF 均通过回读"
    if manifest.get("review_skipped"):
        msg = f"已跳过人工校对 · {count} 段待核查 · {warnings} 项版面提示"
    if manifest.get("missing"):
        msg = f"{manifest.get('status', '部分已译')} · {len(manifest['missing'])} 段未译 · " + msg
    if uncertain := (manifest.get("inventory") or {}).get("unclassified"):
        msg += f" · {len(uncertain)} 处来源待核实"
    if check := manifest.get("coverage"):
        msg = summary(check) + " · " + msg
        if manifest.get("coverage_alert") and not (check["gaps"] or check["low"]):
            msg += " · 请检查双语版译文"
    with db(True) as c:
        check_attempt(c, key, attempt)
        if version != c.execute("SELECT revision FROM jobs WHERE id=?", (key,)).fetchone()[0]:
            raise ValueError("已保存较新的修订，旧试排结果未启用。")
        c.execute(
            "INSERT INTO exports VALUES(?,?,?,?,?,?,?)",
            (
                key,
                version,
                folder.name,
                manifest["mode"],
                manifest["dual_mode"],
                int(manifest["draft"]),
                time.time(),
            ),
        )
        c.execute(
            "UPDATE jobs SET latest=?,state=?,message=?,settings=?,updated=? WHERE id=?",
            (folder.name, state, msg, encode(_safe(settings)), time.time(), key),
        )
        c.execute("INSERT INTO events VALUES(?,?,?,?)", (key, time.time(), state, msg))


def products(key, name=None):
    name = name or job(key)["latest"]
    if not name:
        return None, None
    folder = taskdir(key) / "exports" / name
    if folder.resolve().parent != (taskdir(key) / "exports").resolve():
        raise ValueError("成品目录不正确。")
    return folder, read(folder / "manifest.json")


def editions(key):
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM exports WHERE job=? ORDER BY stamp DESC", (key,))]
