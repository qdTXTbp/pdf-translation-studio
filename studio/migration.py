"""Read-only v1 import. Consent is collected separately for each data category."""

from __future__ import annotations

import uuid
from pathlib import Path

from . import credentials, settings, store, vocabulary
from .engines import validate_endpoint
from .paths import APP, HOME, read, save, taskdir
from .quality import TARGETS
from .termio import read_table


def inspect(root):
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError("请选择旧版程序所在的文件夹。")
    pdf = [p for p in (root / "out").rglob("*.pdf") if p.is_file() and p.resolve().is_relative_to(root)]
    terms = [p for p in (root / "glossary").glob("*.csv") if p.is_file() and p.resolve().is_relative_to(root)]
    cfg = root / "config.json"
    return cfg if cfg.is_file() and cfg.resolve().parent == root else None, terms, pdf


def suggest():
    for path in (APP, APP.parent, APP.parent.parent):
        if (path / "config.json").is_file() and (path / "glossary").is_dir():
            return path
    return None


def migrate(data, emit, stop):
    root = Path(data["root"]).resolve()
    config, terms, pdf = inspect(root)
    old = settings.preferences()
    backup = HOME / "backups" / ("v1-" + uuid.uuid4().hex)
    save(backup / "settings.json", old)
    save(backup / "vocabulary.json", read(vocabulary.PATH, {"libraries": {}}))
    created = []
    imported = {}
    incoming = {}
    url = key = ""
    added = False
    saved = False
    counts = dict(files=0, terms=0, skipped=0, key=False)
    try:
        if data.get("settings") or data.get("secret"):
            if not config:
                raise ValueError("所选目录中缺少旧配置。")
            cfg = read(config, {})
            params = cfg.get("params", {})
            url = validate_endpoint(params.get("base_url") or "https://api.deepseek.com/v1")
            from urllib.parse import urlsplit

            engine = "deepseek" if urlsplit(url).hostname == "api.deepseek.com" else "openai"
            if data.get("settings"):
                new = settings.preferences()
                new["providers"][engine] = {"endpoint": url, "model": params.get("model") or ""}
                new.update(engine=engine, qps=max(1, min(12, int(params.get("qps", 3)))))
                if params.get("lang_in") in TARGETS:
                    new["source"] = params["lang_in"]
                if params.get("lang_out") in TARGETS:
                    new["target"] = params["lang_out"]
                incoming = new
            if data.get("secret") and cfg.get("api_key") and not credentials.get(url):
                key = cfg["api_key"]
        if data.get("terms"):
            current = vocabulary.libraries()

            def pairs(entries):
                return {(e["source"], e["target"], e["tgt_lng"]) for e in entries}

            for i, path in enumerate(terms):
                if stop():
                    raise InterruptedError()
                emit(i, len(terms), "检查旧术语表")
                rows, bad = read_table(path).entries(origin=path.name)
                if bad:
                    raise ValueError(f"{path.name} 有不能识别的词条，请单独使用导入向导。")
                if any(pairs(v["terms"]) == pairs(rows) for v in current.values()):
                    counts["skipped"] += 1
                    continue
                imported["custom-" + uuid.uuid4().hex] = dict(
                    name="旧版 · " + path.stem, terms=rows, builtin=False
                )
        if data.get("history"):
            hashes = {j["sha"] for j in store.all_jobs() if j["readonly"]}
            import pymupdf as fitz

            from .paths import digest

            for i, path in enumerate(pdf):
                if stop():
                    raise InterruptedError()
                emit(i, len(pdf), "登记旧版成品")
                if digest(path) in hashes:
                    counts["skipped"] += 1
                    continue
                with fitz.open(path) as doc:
                    if doc.needs_pass or not len(doc):
                        raise ValueError("遇到加密或损坏的旧成品。")
                    pages = len(doc)
                uid = store.create(path, {}, readonly=True)
                created.append(uid)
                out = store.ensure_original(uid, stop)
                hashes.add(digest(out))
                with store.db(True) as c:
                    c.execute("UPDATE jobs SET page_count=? WHERE id=?", (pages, uid))
                store.set_state(uid, "历史成品", "旧版只读 PDF")
        if stop():
            raise InterruptedError()
        if imported:
            vocabulary.update(imported, "导入旧版词表")
            saved = True
        if key:
            credentials.put(url, key)
            added = True
        if incoming:
            settings.remember(incoming)
        counts.update(files=len(created), terms=len(imported), key=added)
        save(backup / "report.json", counts)
        return counts
    except BaseException:
        if added:
            credentials.put(url, "")
        if saved:
            save(vocabulary.PATH, read(backup / "vocabulary.json"))
        if incoming:
            settings.remember(old)
        with store.db(True) as c:
            c.executemany("DELETE FROM jobs WHERE id=? AND readonly=1", [(k,) for k in created])
        import shutil

        for k in created:
            d = taskdir(k)
            if d.resolve().parent == HOME / "jobs":
                shutil.rmtree(d, ignore_errors=True)
        raise
