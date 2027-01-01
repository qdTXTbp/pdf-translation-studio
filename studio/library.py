"""Local research metadata, explicit translation memories and safe text exchange."""

import csv
import html
import io
import re
import time
import uuid
from difflib import SequenceMatcher
from pathlib import Path
from xml.etree import ElementTree as ET

from defusedxml.ElementTree import parse

from . import artwork, store
from .paths import fingerprint
from .quality import changes, for_delivery, symbols
from .science import anchors

SCHEMA = """
CREATE TABLE IF NOT EXISTS bookshelf(
 job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,title TEXT,doi TEXT,link TEXT);
CREATE TABLE IF NOT EXISTS notes(
 id INTEGER PRIMARY KEY,job TEXT REFERENCES jobs(id) ON DELETE CASCADE,page INTEGER,bid TEXT,body TEXT,stamp REAL);
CREATE TABLE IF NOT EXISTS memory(
 id INTEGER PRIMARY KEY, job TEXT REFERENCES jobs(id) ON DELETE CASCADE,
 pair TEXT, domain TEXT, context TEXT, src TEXT, tgt TEXT, signature TEXT, origin TEXT, batch TEXT, stamp REAL, retired INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS tm_pair ON memory(pair,domain,src);
"""


def metadata(job, record):
    with store.db() as c:
        row = c.execute("SELECT title,doi,link FROM bookshelf WHERE job=?", (job["id"],)).fetchone()
    if row:
        return row[0] or job["name"], row[1] or "", row[2] or ""
    return record.get("title") or job["name"], record.get("doi", ""), ""


def index_jobs(jobs):
    with store.db() as c:
        meta = {k: (t, d) for k, t, d in c.execute("SELECT job,title,doi FROM bookshelf")}
        exported = {k: v for k, v in c.execute("SELECT job, MAX(rev) FROM exports GROUP BY job")}
    for j in jobs:
        title, doi = meta.get(j["id"], ("", ""))
        j.update(title=title or "", doi=doi or "", exported=exported.get(j["id"]))


ZOTERO = re.compile(
    r"zotero://(?:select|open-pdf)/(?:library|groups/[1-9][0-9]*)/items/[0-9A-Z]{8}"
    r"(?:\?page=[1-9][0-9]{0,6}(?:&annotation=[0-9A-Z]{8})?)?"
)


def citations(path):
    """Read title and DOI only. Never interpret file attachments, text as HTML, or web URLs as commands."""
    import json

    if Path(path).stat().st_size > 12 * 1024**2:
        raise ValueError("文件过大，请按文献分批导出 CSL JSON。")
    try:
        obj = json.loads(Path(path).read_text("utf-8-sig"))
    except (ValueError, RecursionError) as exc:
        raise ValueError("请使用 UTF-8 编码的 CSL JSON 文件。") from exc
    items = obj.get("items", [obj]) if isinstance(obj, dict) else obj
    if not isinstance(items, list) or len(items) > 5000:
        raise ValueError("请选择不超过 5000 条记录的 CSL JSON 文件。")
    result = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("title"), str):
            continue
        title = " ".join(item["title"].split())[:1000]
        if not title:
            continue
        doi = re.sub(
            r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)",
            "",
            " ".join(str(item.get("DOI", "")).split()),
            flags=re.I,
        )
        if not re.fullmatch(r"10\.\d{4,9}/[^\s<>\x00-\x1f]{1,300}", doi):
            doi = ""
        link = ""
        for k in ("id", "uri", "zotero"):
            value = item.get(k)
            if not isinstance(value, str):
                continue
            if ZOTERO.fullmatch(value):
                link = value
                break
            m = re.fullmatch(
                r"https?://(?:www\.)?zotero\.org/(users/(?:local/[A-Za-z0-9]+|\d+)|groups/[1-9]\d*)/items/([0-9A-Z]{8})",
                value,
            )
            if m:
                collection = m[1] if m[1].startswith("groups/") else "library"
                link = f"zotero://select/{collection}/items/{m[2]}"
                break
        result.append((title, doi, link))
    if not result:
        raise ValueError("没有找到含题名的 CSL JSON 记录。")
    return result


def describe(key, title, doi, link):
    if link and not ZOTERO.fullmatch(link):
        raise ValueError("只接受 Zotero 条目或 PDF 回链。")
    with store.db(True) as c:
        store._active(c, key)
        c.execute("INSERT OR REPLACE INTO bookshelf VALUES(?,?,?,?)", (key, title, doi, link))


def annotate(key, page, bid, text):
    with store.db(True) as c:
        store._active(c, key)
        if bid and store._load(c, key, bid)["page"] != page:
            raise ValueError("段落位置已更新。")
        c.execute(
            "INSERT INTO notes(job,page,bid,body,stamp) VALUES(?,?,?,?,?)",
            (key, page, bid, text.strip() or "书签", time.time()),
        )


def notes(key):
    with store.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM notes WHERE job=? ORDER BY page,id", (key,))]


def pair(settings):
    return settings.get("source", "auto") + "|" + settings["target"]


def context(b):
    return fingerprint(
        [b.get("kind"), b.get("cell", [0, 0, None])[-1], b.get("context", ""), b.get("terms", [])]
    )


def signature(s):
    return fingerprint([symbols(s), anchors(s)])


def add(rows):
    batch = uuid.uuid4().hex
    inserted = conflicts = 0
    with store.db(True) as c:
        for key, langs, domain, ctx, src, tgt, origin in rows:
            if not src.strip() or not tgt.strip():
                continue
            if key:
                store._active(c, key)
            old = c.execute(
                "SELECT tgt,origin FROM memory WHERE job IS ? AND pair=? AND domain=? AND context=? AND src=? AND retired=0",
                (key, langs, domain, ctx, src),
            ).fetchall()
            # Keep the earlier machine candidate recoverable when a human approves the same text.
            if any(
                r[0] == tgt and (r[1].startswith("人工确认") or not origin.startswith("人工确认"))
                for r in old
            ):
                continue
            conflicts += int(any(r[0] != tgt for r in old))
            c.execute(
                "INSERT INTO memory(job,pair,domain,context,src,tgt,signature,origin,batch,stamp) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (key, langs, domain, ctx, src, tgt, signature(src), origin, batch, time.time()),
            )
            inserted += 1
    return inserted, conflicts


def collect(key, include_machine=False, source=None):
    job = store.job(key)
    prefs = job["settings"]
    if source:
        prefs["source"] = source
    if prefs.get("source", "auto") == "auto":
        raise ValueError("请先指定实际源语言，再建立语言对记忆。")
    return add(
        (
            key,
            pair(prefs),
            prefs.get("genre", ""),
            context(b),
            b["src"],
            b["text"],
            ("人工确认" if b.get("confirmed") else "机器候选") + f" · r{job['revision']}",
        )
        for b in for_delivery(store.record(key))["blocks"]
        if not b.get("preserve")
        and not artwork.protected(b)
        and b["text"]
        and (b.get("confirmed") or include_machine and not b.get("pending") and not b.get("error"))
    )


def retire(key):
    with store.db(True) as c:
        latest = c.execute(
            "SELECT batch FROM memory WHERE job IS ? AND retired=0 ORDER BY id DESC LIMIT 1", (key,)
        ).fetchone()
        if not latest:
            raise ValueError("没有可撤销的记忆批次。")
        c.execute("UPDATE memory SET retired=1 WHERE batch=? AND job IS ?", (latest[0], key))


def entries(key, shared=False):
    query = """SELECT * FROM memory WHERE retired=0 AND (job IS ? OR ?)
      AND (job IS NULL OR job NOT IN (SELECT job FROM trash)) ORDER BY id DESC"""
    with store.db() as c:
        return [dict(r) for r in c.execute(query, (key, shared))]


def strict_match(key, settings, b):
    """Use indexed exact lookups. Never turn a memory hit into a new human approval."""
    from .quality import review_result

    scope = settings.get("tm_scope", "off")
    if (
        scope not in ("global", "document")
        or settings.get("source", "auto") == "auto"
        or not b["src"].strip()
        or any(b.get(k) for k in ("confirmed", "preserve", "pending", "conflicts", "risk", "text"))
    ):
        return None
    ctx = context(b)
    with store.db() as c:
        hits = c.execute(
            """SELECT id,tgt,signature,origin,context FROM memory WHERE retired=0
            AND pair=? AND domain=? AND src=? AND (context=? OR (context='' AND ?))
            AND (job IS ? OR ?) AND (job IS NULL OR job NOT IN (SELECT job FROM trash))
            ORDER BY id DESC""",
            (
                pair(settings),
                settings.get("genre", ""),
                b["src"],
                ctx,
                not b.get("cell"),
                key,
                scope == "global",
            ),
        ).fetchall()
    if len({item["tgt"] for item in hits}) != 1:
        return None
    match = next((r for r in hits if r["context"] == ctx and r["origin"].startswith("人工确认")), None)
    if not match or match["signature"] != signature(b["src"]):
        return None
    trial = review_result(dict(b), match["tgt"], settings["target"], auto_fix=False)
    if trial.get("pending") or trial["issues"]:
        return None
    trial.pop("error", None)
    trial.pop("cache", None)
    trial.update(initial=match["tgt"], memory=dict(id=match["id"], origin=match["origin"]))
    return trial


def candidates(key, settings, b, shared=False):
    src = b["src"]
    if not src or settings.get("source", "auto") == "auto":
        return []
    ctx = context(b)
    results = []
    with store.db() as c:
        # Do not load other projects or language pairs unless explicitly requested.
        pool = c.execute(
            """SELECT * FROM memory WHERE retired=0 AND (job IS ? OR ?)
            AND (job IS NULL OR job NOT IN (SELECT job FROM trash)) AND pair=? AND domain=?
            AND (context=? OR (context='' AND ?)) AND length(src) BETWEEN ? AND ?
            ORDER BY (src=?) DESC,id DESC LIMIT 1500""",
            (
                key,
                shared,
                pair(settings),
                settings.get("genre", ""),
                ctx,
                not b.get("cell"),
                int(len(src) * 0.51),
                int(len(src) * 1.95) + 1,
                src,
            ),
        ).fetchall()
    for row in pool:
        item = dict(row)
        matcher = SequenceMatcher(None, src, item["src"])
        if matcher.quick_ratio() < 0.68:
            continue
        ratio = matcher.ratio()
        if ratio >= 0.68:
            safe = (
                ratio == 1
                and item["signature"] == signature(src)
                and not changes(src, item["tgt"])
                and item["origin"].startswith("人工确认")
            )
            results.append(dict(item, score=round(ratio * 100, 1), exact=safe))
    if len({r["tgt"] for r in results if r["src"] == src}) > 1:
        for r in results:
            if r["src"] == src:
                r.update(exact=False, conflict=True)
    return sorted(results, key=lambda r: (r["exact"], r["score"]), reverse=True)


def import_tmx(path, domain):
    if Path(path).stat().st_size > 32 * 1024**2:
        raise ValueError("TMX 超过 32 MB，请分批导入。")
    try:
        root = parse(path).getroot()
    except (ET.ParseError, ValueError) as e:
        raise ValueError("请检查 TMX 的 XML 结构。") from e
    if root.tag != "tmx":
        raise ValueError("文件不是 TMX。")

    def rows():
        for unit in root.findall("./body/tu"):
            variants = []
            for tuv in unit.findall("tuv"):
                lang = tuv.get("{http://www.w3.org/XML/1998/namespace}lang", tuv.get("lang", ""))
                seg = tuv.find("seg")
                if not re.fullmatch("[A-Za-z0-9-]+", lang) or seg is None:
                    raise ValueError("TMX 语言对或段落缺失。")
                variants.append((lang, "".join(seg.itertext())))
            if len(variants) != 2:
                raise ValueError("请选择双语 TMX。")
            (s, src), (t, tgt) = variants
            props = {p.get("type"): p.text for p in unit.findall("prop")}
            yield (
                None,
                s + "|" + t,
                props.get("domain") or domain,
                props.get("pts-context") or "",
                src,
                tgt,
                "TMX 候选",
            )

    return add(rows())


def export_tmx(path, items):
    root = ET.Element("tmx", version="1.4")
    ET.SubElement(
        root,
        "header",
        creationtool="PDFTranslationStudio",
        creationtoolversion="2.1",
        segtype="paragraph",
        **{"o-tmf": "PTS"},
        adminlang="zh",
        srclang="*all*",
        datatype="PlainText",
    )
    body = ET.SubElement(root, "body")
    for item in items:
        unit = ET.SubElement(body, "tu")
        for k, v in (("domain", item["domain"]), ("pts-context", item["context"])):
            ET.SubElement(unit, "prop", type=k).text = v
        for lang, text in zip(item["pair"].split("|"), (item["src"], item["tgt"]), strict=True):
            ET.SubElement(ET.SubElement(unit, "tuv", {"xml:lang": lang}), "seg").text = text
    with Path(path).open("xb") as f:
        ET.ElementTree(root).write(f, encoding="utf-8", xml_declaration=True)


def reading_data(key):
    job = store.job(key)
    from .export_policy import project

    rec = for_delivery(store.record(key))
    rec["target"] = job["settings"].get("target")
    rec, _ = project(rec, job["settings"].get("skip_review"), job["settings"].get("use_candidates"))
    title, doi, link = metadata(job, rec)
    rows = [
        dict(
            page=b["page"] + 1,
            id=b["id"],
            kind=b["kind"],
            status="保留"
            if b["preserve"] or b.get("skip")
            else "待确认"
            if b.get("pending")
            else "已确认"
            if b.get("confirmed")
            else "未译"
            if not b["text"]
            else "待核查"
            if b.get("issues")
            else "机器译文",
            source=b["src"],
            translation=b["text"] if not b.get("skip") else b["src"],
            revision=job["revision"],
            doi=doi,
        )
        for b in rec["blocks"]
    ]
    return job, (title, doi, link), rows, notes(key)


def exchange(key, folder, fmt):
    job, (title, doi, link), rows, memo = reading_data(key)
    if fmt == "jsonl":
        text = "".join(store.encode(r) + "\n" for r in rows)
    elif fmt == "tsv":
        stream = io.StringIO()
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow(["page", "id", "kind", "status", "source", "translation", "revision", "doi"])
        for r in rows:
            writer.writerow(
                [
                    "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                    for v in r.values()
                ]
            )
        text = "\ufeff" + stream.getvalue()
    elif fmt in ("md", "html"):

        def esc(v):
            x = html.escape(str(v))
            return re.sub(r"([\\*_\[\]\x60#!])", r"\\\1", x) if fmt == "md" else x

        groups = (
            [(title, doi, link)]
            + [
                (f"第 {r['page']} 页 · {r['id']} · {r['status']}", r["source"], r["translation"])
                for r in rows
            ]
            + [(f"笔记 · 第 {r['page'] + 1} 页", r["body"], r["bid"] or "") for r in memo]
        )
        if fmt == "html":
            text = (
                '<!doctype html><meta charset="utf-8"><title>'
                + esc(title)
                + "</title><style>body{margin:5% auto;max-width:52rem;background:#fffbf3;color:#302823;line-height:1.8}h2{color:#7c3436;font-size:1rem}p{white-space:pre-wrap}</style>"
            )
            text += "".join(
                f"<section><h2>{esc(h)}</h2><p dir='auto'>{esc(a)}</p><p dir='auto'>{esc(b)}</p></section>"
                for h, a, b in groups
            )
        else:
            text = "".join(f"## {esc(h)}\n\n{esc(a)}\n\n{esc(b)}\n\n" for h, a, b in groups)
    else:
        raise ValueError("格式不支持")
    path = Path(folder) / f"双语摘录-r{job['revision']}-{uuid.uuid4().hex[:8]}.{fmt}"
    with path.open("x", encoding="utf8", newline="") as f:
        f.write(text)
    return path


def term_preview(blocks, term, old, preferred):
    """Scope a literal target change by its source term. Preserve every existing decision."""
    term, old, preferred = (s.strip() for s in (term, old, preferred))
    if not all([term, old, preferred]) or old == preferred or max(map(len, (term, old, preferred))) > 160:
        raise ValueError("请填写原文术语、当前译名和不同的建议译名，每项不超过 160 字。")

    def pattern(value, flags=0):
        left = r"(?<![a-zA-Z0-9_])" if value[0].isascii() and value[0].isalnum() else ""
        right = r"(?![a-zA-Z0-9_])" if value[-1].isascii() and value[-1].isalnum() else ""
        return re.compile(left + re.escape(value) + right, flags)

    source = pattern(term, re.I)
    target = pattern(old)
    out = []
    for b in blocks:
        if not source.search(b["src"]) or not target.search(b["text"]):
            continue
        candidate = target.sub(lambda _: preferred, b["text"])
        if b.get("confirmed"):
            reason = "人工已确认"
        elif b.get("preserve") or b.get("skip"):
            reason = "保留原文"
        elif b.get("pending"):
            reason = "已有候选"
        elif b.get("error") or not b["text"]:
            reason = "待翻译"
        elif b.get("conflicts"):
            reason = "存在歧义"
        elif changes(b["text"], candidate):
            reason = "科学符号变化"
        else:
            reason = ""
        out.append(
            dict(id=b["id"], page=b["page"], source=b["src"], before=b["text"], after=candidate, skip=reason)
        )
    return out


def propose_terms(key, revision, term, old, preferred, ids):
    wanted = set(ids)
    if not wanted:
        raise ValueError("没有选择可建议的段落。")
    with store.db(True) as c:
        store._active(c, key)
        job = c.execute("SELECT revision,state,readonly FROM jobs WHERE id=?", (key,)).fetchone()
        if not job or job[0] != revision or job[1] in store.BUSY | {"排队"} or job[2]:
            raise ValueError("任务正在运行或内容已变化，请刷新后重新预览。")
        blocks = [store._load(c, key, i) for i in wanted]
        checked = {x["id"]: x for x in term_preview(blocks, term, old, preferred) if not x["skip"]}
        if set(checked) != wanted:
            raise ValueError("选择包含需单独核对的段落。未写入任何建议。")
        for b in blocks:
            issue = f"术语统一建议 · {term.strip()} → {preferred.strip()}"
            new = dict(
                b,
                pending=checked[b["id"]]["after"],
                reason=issue,
                issues=list(dict.fromkeys([issue, *b.get("issues", [])])),
            )
            store._store(c, key, b, new, revision + 1, "术语统一建议")
        c.execute("UPDATE jobs SET state='已修订',message='术语建议待确认，原有译文保留' WHERE id=?", (key,))
    return len(wanted)
