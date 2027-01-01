"""Cancellable document operations. The renderer only reads the persisted draft."""

from __future__ import annotations

import re
from contextlib import ExitStack, contextmanager, nullcontext

from . import artwork, performance, store
from .documents import parse, release_ocr
from .engines import TEMPLATE_VERSION, BudgetExhausted, Engine
from .export_policy import needs_translation, usable
from .layout import render
from .local_guard import recover_unknown, repair
from .paths import fingerprint, taskdir
from .quality import CJK, changes, copied_sentences, diagnose, for_delivery, norm, review_result
from .resources import CATALOG, external_models
from .vocabulary import Matcher, detect_genre, libraries


def page_range(spec, count):
    if not spec.strip():
        return set(range(count))
    hits = set()
    for item in re.split(r"[,，;；]", spec):
        m = re.fullmatch(r"\s*(\d+)\s*(?:[-–]\s*(\d+))?\s*", item)
        if not m:
            raise ValueError("页码格式应为 1-3, 5, 7-9。")
        a = int(m[1])
        b = int(m[2] or a)
        if not 1 <= a <= b <= count:
            raise ValueError(f"页码超出此文档的范围 1–{count}。")
        hits.update(range(a - 1, b))
    return hits


def _already_target(text, lang):
    if lang == "zh":
        return bool(CJK.search(text)) and not re.search(r"[a-zA-Z]{4,}|[ぁ-ヿ가-힣]", text)
    if lang == "en":
        return (
            bool(re.search("[a-zA-Z]", text))
            and not re.search(r"[^\x00-\x7f]", text)
            and len(text.split()) >= 4
        )
    return False


def context_for_tables(record):
    """Use the nearest caption, column headers and a few adjacent rows for short labels."""
    from collections import defaultdict

    by_table = defaultdict(list)
    headings = {}
    captions = {}
    for b in record["blocks"]:
        page = b["page"]
        if b["kind"] == "title" and b["size"] >= 15:
            headings.setdefault(page, b["src"])
        if b["kind"] == "caption":
            captions[page] = b["src"]
        if b.get("cell"):
            key = (page, b["cell"][0])
            by_table[key].append(b)
            b["caption"] = captions.get(page, "")
    for (page, _), cells in by_table.items():
        # Supply labels, never a serialized row that can leak adjacent values into the answer.
        rows = defaultdict(list)
        for b in cells:
            rows[b["cell"][1]].append(b)
        for b in cells:
            _, ri, ci = b["cell"]
            context = [headings.get(page), b.get("caption")]
            heads = [
                v["src"]
                for r in (1, 2)
                for v in rows.get(r, [])
                if v is not b
                and not re.search(r"\d", v["src"])
                and len(v["src"]) < 70
                and (r == 1 or not any(re.search(r"\d", c["src"]) for c in rows[r]))
            ]
            labels = [
                v["src"]
                for v in cells
                if v is not b
                and v["cell"][2] == ci
                and abs(v["cell"][1] - ri) <= 2
                and not re.search(r"\d", v["src"])
                and len(v["src"]) < 45
            ]
            if heads:
                context.append("表头　" + "、".join(dict.fromkeys(heads))[:230])
            if labels:
                context.append("同列用语　" + "、".join(dict.fromkeys(labels))[:160])
            b["context"] = "\n".join(t for t in context if t)[:650]


def _readable_part(b):
    """Retain the printed line and translate its legible prose around a missing glyph."""
    from .analysis import undecoded
    from .quality import keep

    if not b.get("source_unverified") or b.get("locked") or b.get("confirmed") or b.get("skip"):
        return
    rows = b.get("source_rows", ())
    if not rows or any(row.get("origin") != "pdf" for row in rows) or not undecoded(b["src"]):
        return
    readable = "".join("□" if undecoded(c) else c for c in b["src"])
    if (
        keep(readable)
        or b.get("kind") == "formula"
        or not re.search(r"[^\W\d_]{3,}|[\u3400-\u9fff]{2,}", readable)
    ):
        return
    b.update(
        unverified_original=b["src"],
        src=readable,
        preserve=False,
        text="",
        force_flow=True,
        risk="已译可读部分，□ 处原字待核",
    )


def configure(record, settings):
    artwork.mark(record)
    record["target"] = settings["target"]
    pages = page_range(settings.get("pages", ""), len(record["pages"]))
    if settings.get("prefer_complete") and not record.get("revising"):
        from . import figures, references

        references.prepare(record, pages)
        figures.classify(record, pages)
    if settings.get("genre", "自动识别") == "自动识别":
        settings["genre"] = detect_genre("\n".join(b["src"] for b in record["blocks"][:120]))
    from . import paper_text

    if not record.get("revising") and paper_text.enabled(settings):
        paper_text.prepare(record, pages)
    for b in record["blocks"]:
        if b["page"] not in pages:
            b.update(preserve=True, text=b["src"], skip="页码范围外", issues=[])
            continue
        if settings.get("prefer_complete"):
            _readable_part(b)
        if artwork.protected(b) and not b.get("confirmed"):
            if settings.get("prefer_complete") and not b.get("locked") and artwork.label_text(b):
                artwork.allow_label(b)
            else:
                b.update(preserve=True, text=b["src"])
        if (
            not b.get("preserve")
            and settings.get("source", "auto") == "auto"
            and settings["target"] == "zh"
            and _already_target(b["src"], "zh")
        ):
            b.update(preserve=True, text=b["src"], skip="已有目标语")
        elif not b.get("preserve"):
            if (spaced := paper_text.label_input(b)) != b["src"]:
                b["label_input"] = spaced
            b["issues"] = diagnose(b, settings["target"])
    for i, p in enumerate(record["pages"]):
        if i not in pages:
            p.update(warnings=[], skip=True)
    if settings["engine"].startswith("argos-"):
        for b in record["blocks"]:
            if b["preserve"]:
                continue
            wrong = re.search(r"[ぁ-ヿ가-힣Ѐ-ӿ]", b["src"])
            if wrong and settings.get("prefer_complete") and re.search(r"\b[A-Za-z]{3,}\b", b["src"]):
                b["risk"] = "多语种混排，已尝试翻译可识别部分"
            elif wrong:
                b.update(
                    preserve=True,
                    text=b["src"],
                    risk="语言包不支持此语种",
                    issues=["语言包不支持此语种"],
                    unsupported_language=bool(settings.get("prefer_complete")),
                )
    context_for_tables(record)
    if settings.get("prefer_complete"):
        from . import semantics

        if not record.get("revising"):
            semantics.connect(record)
        semantics.context(record)
    libs = libraries()
    keys = settings.get("selected", [])
    mode = settings.get("vocabulary", "assist")
    if mode == "manual":
        libs = {k: libs[k] for k in keys if k in libs}
    elif mode == "assist":
        libs = {k: v for k, v in libs.items() if k not in settings.get("excluded", [])}
    matcher = Matcher(libs, settings["target"], settings.get("source", "auto"))
    rec, used = matcher.assign(record["blocks"], mode, keys, settings.get("excluded", []))
    if settings.get("prefer_complete") and not record.get("revising"):
        figures.caption_terms(record["blocks"], settings, doi=record.get("doi"))
    from .science import protect_names

    if settings["target"].startswith("zh"):
        record["protected_names"] = protect_names(record["blocks"], record.get("protected_names", []))
    if record.get("journal") and not record.get("revising"):
        paper_text.spectral_terms(record["blocks"], settings)
        paper_text.apply(record, settings)
    record["recommendations"] = rec
    record["glossaries"] = {k: dict(name=libs[k]["name"], hash=fingerprint(libs[k]["terms"])) for k in used}
    settings["glossary_hash"] = fingerprint(record["glossaries"])
    eid = settings["engine"]
    settings["engine_version"] = (
        CATALOG[eid].sha
        if eid in CATALOG
        else external_models().get(eid, {}).get("sha", eid)
        if eid.startswith("external-")
        else settings.get("model", eid)
    )
    runtime = settings.get("runtime")
    if runtime in CATALOG:
        settings["runtime_version"] = CATALOG[runtime].sha
    return record


def _cache_key(b, settings):
    return fingerprint(
        [
            settings.get(k)
            for k in (
                "engine",
                "engine_version",
                "runtime",
                "runtime_version",
                "endpoint",
                "model",
                "source",
                "target",
                "genre",
                "glossary_hash",
                "profile",
                "context_size",
                "kv_type",
                "gpu_layers",
                "gpu_index",
                "active_device",
                "parallel",
                "performance",
                "auto_fix",
                "review_engine",
            )
        ]
        + [
            "science.complete.2",
            b.get("journal"),
            b.get("cell"),
            b["src"],
            b["terms"],
            b["kind"],
            b.get("context_type"),
            b.get("context"),
            b.get("conflicts"),
            b.get("protected_names"),
            b.get("mineral_terms"),
            TEMPLATE_VERSION,
        ]
    )


def _repair_sentence(b, lang, engine):
    """Retry a single, unambiguously aligned sentence without regenerating its neighbours."""
    from .science import sentences

    if b.get("confirmed") or b.get("locked"):
        return False
    original = b["src"]
    before = b.get("pending") or b.get("text", "")
    if not usable(original, before, lang):
        return False
    src, values = sentences(original), sentences(before)
    if len(src) != len(values) or not src:
        return False
    copied = set(copied_sentences(original, before, lang))
    focus = (
        "数值与单位配对",
        "样品编号",
        "实体与比较方向",
        "比较方向",
        "否定关系",
        "否定关系或限定词",
        "观察范围",
        "可能性",
        "显著性的例外范围",
        "例外范围",
        "因果关系",
        "峰高与积分强度",
    )
    prior = set(changes(original, before))
    if not copied and not prior.intersection(focus):
        return False
    offset = 0
    for i, (source, previous) in enumerate(zip(src, values)):
        start = before.index(previous, offset)
        offset = start + len(previous)
        if previous in copied:
            if norm(source).rstrip(".。!?！？") != norm(previous).rstrip(".。!?！？"):
                continue
            issue = "残留未译句"
        elif copied:
            continue
        else:
            problems = set(changes(source, previous)) & prior
            issue = next((w for w in focus if w in problems), "")
        if not issue or (engine.pair and len(src) == 1):
            continue
        b["retry_reason"] = f"第 {i + 1} 句 · {issue}"
        role = b.get("context_type") or "正文"
        context = f"【{role}】\n核查并修正本句的{issue}，只返回本句译文。\n待核候选　{previous[:350]}"
        try:
            fixed = engine.translate(source, b["terms"], retry=True, context=context).strip()
        except ValueError:
            return True
        if not usable(source, fixed, lang) or norm(fixed) == norm(previous):
            return True
        after = before[:start] + fixed + before[offset:]
        problems = set(changes(original, after))
        if (
            issue in problems
            or problems - prior
            or len(copied_sentences(original, after, lang)) > len(copied)
        ):
            return True
        trial = {**b, "auto": list(b.get("auto", [])), "text": ""}
        review_result(trial, after, lang)
        if "疑似漏译" in trial["issues"] or "异常文本" in trial["issues"]:
            return True
        trial["auto"].append([before, after, "逐句修复 · " + b["retry_reason"]])
        for key in ("reason", "pending"):
            b.pop(key, None)
        b.update(trial)
        return True
    return False


def _translate(b, settings, engine):
    """One first attempt and a bounded repair. Keep useful responses even on failed retries."""
    src = b["src"]
    lang = settings["target"]
    auto = settings.get("auto_fix", True)
    complete = settings.get("prefer_complete", False)
    context = b.get("context", "")
    tried = False
    try:
        raw = engine.translate(b.get("label_input", src), b["terms"], context=context)
    except ValueError as exc:
        if not (
            auto and complete and any(s in str(exc) for s in ("公式标记", "空译文", "结果为空", "长度限制"))
        ):
            raise
        raw = ""
    if not raw.strip() and auto:
        tried = True
        b["retry_reason"] = "译文为空或标记、长度异常"
        raw = engine.translate(src, b["terms"], retry=True, context="")
    b["initial"] = raw
    b.pop("error", None)
    if b.get("journal") and auto and lang == "zh":
        from .paper_text import polish

        raw = polish(b, raw)
    review_result(b, raw, lang, auto_fix=settings.get("auto_fix", True))
    if not auto:
        return
    repair(b, engine, lang)
    if b.get("journal") and not tried and (b.get("pending") or "术语不一致" in b["issues"]):
        from .paper_text import retry_for_science

        tried = retry_for_science(b, engine, lang)
    if complete and not tried and recover_unknown(b, engine, lang):
        return
    if (
        complete
        and not tried
        and (b.get("pending") or "残留未译句" in b["issues"])
        and _repair_sentence(b, lang, engine)
    ):
        return
    retry = ("原样返回", "缺少中文", "疑似漏译", "异常文本", "疑似英文残留")
    absent = complete and needs_translation(b, lang)
    reason = next((x for x in retry if x in b["issues"]), "")
    if tried or not (absent or reason) or (b.get("pending") and not absent):
        return
    if engine.pair and not absent:
        return
    b["retry_reason"] = reason or "没有可用译文"
    # A deterministic offline pair needs a different input on its second pass.
    if engine.pair:
        from .science import sentences

        pieces = sentences(src)
        if len(pieces) <= 1:
            return
        values = [engine.translate(piece, b["terms"], retry=True) for piece in pieces[:8]]
        if len(pieces) > 8:
            values.append(engine.translate(" ".join(pieces[8:]), b["terms"], retry=True))
        if not all(v.strip() for v in values):
            return
        candidate = ("" if lang.startswith("zh") else " ").join(values)
    else:
        candidate = engine.translate(src, b["terms"], retry=True, context=context)
    if not candidate.strip() or norm(candidate) == norm(raw):
        return
    if complete and not usable(src, candidate, lang):
        return
    test = {**b, "auto": list(b.get("auto", []))}
    if absent:
        test["text"] = ""
    review_result(test, candidate, lang, retry=not absent)
    if test.get("pending"):
        b.update(test)
    elif absent or not any(x in test["issues"] for x in retry) and not changes(raw, candidate):
        test.setdefault("auto", []).append([raw, test["text"], "补译"])
        b.pop("pending", None)
        b.pop("reason", None)
        b.update(test)


def _parallel(engine, work, settings, cache, stop):
    """One verified server, bounded slots. Only the caller writes checkpoints."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    from copy import copy

    def translate(block):
        isolated = copy(engine)
        isolated.calls = isolated.tokens = 0
        try:
            _translate(block, settings, isolated)
        except ValueError as e:
            block.update(error=str(e), issues=["翻译失败"])
        return isolated.calls, isolated.tokens

    slots = min(4, max(1, int(settings.get("parallel", 1))))
    with ThreadPoolExecutor(max_workers=slots) as pool:
        # At most one extra window of completed but not yet saved work. A long
        # first paragraph need not keep the second slot idle behind a batch barrier.
        running = {}
        claimed = set()
        next_key = 0
        pos = 0
        while pos < len(work):
            if stop():
                raise InterruptedError()
            end = min(len(work), pos + 2 * slots)
            while next_key < end:
                row = work[next_key]
                row["cache"] = _cache_key(row, settings)
                next_key += 1
            active = {f for f in running.values() if not f.done()}
            for i in range(pos, end):
                if len(active) >= slots:
                    break
                row = work[i]
                key = row["cache"]
                if key not in cache and key not in claimed:
                    if stop():
                        raise InterruptedError()
                    claimed.add(key)
                    running[i] = pool.submit(translate, row)
                    active.add(running[i])
            block = work[pos]
            key = block["cache"]
            if key in cache:
                block["initial"] = cache[key]
                block.pop("error", None)
                review_result(block, cache[key], settings["target"], auto_fix=settings.get("auto_fix", True))
                block["reused"] = True
                calls = tokens = 0
            else:
                if pos not in running or not running[pos].done():
                    wait(active, timeout=0.2, return_when=FIRST_COMPLETED)
                    continue
                calls, tokens = running.pop(pos).result()
                claimed.remove(key)
                if not any(block.get(k) for k in ("error", "pending", "issues", "auto")):
                    cache[key] = block["initial"]
            if stop():
                raise InterruptedError()
            yield block, calls, tokens
            pos += 1


@contextmanager
def _warmup(job, stop):
    """Overlap only a managed model's verified startup with a fresh analysis.

    PDF work and writes stay on the caller thread. No provider, local service,
    untrusted external model, read-only operation, or resumed job is prefetched.
    """
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    prefs = performance.effective(job["settings"])
    key = prefs.get("engine", "")
    if (
        prefs["performance"] != "full"
        or job["readonly"]
        or job["revision"]
        or key not in CATALOG
        or not key.startswith("hy-")
        or prefs.get("runtime") not in ("llama-cuda", "llama-vulkan")
        or prefs.get("parallel", 1) <= 1
        or prefs.get("tm_scope") == "global"
        or stop()
    ):
        yield None
        return
    end = Event()
    with ExitStack() as session, ThreadPoolExecutor(max_workers=1) as host:
        handle = Engine(dict(prefs), lambda *_: None, lambda: end.is_set() or stop())
        worker = host.submit(session.enter_context, handle)
        try:
            yield worker
        finally:
            end.set()


def review_reasons(block):
    """Reasons to request a second, independent local opinion, never an edit."""
    src = block["src"]
    triggers = []
    if block.get("pending") or block.get("issues"):
        triggers.append("校验提示")
    if block["kind"] in ("title", "caption") or re.match(
        r"^\s*(?:abstract\b|summary\b|摘要|结论|conclusions?\b)", src, re.I
    ):
        triggers.append("题名、图注或摘要")
    if re.search(r"\d|[₀-₉⁰-⁹α-ωΑ-Ω∂∑≈±]", src):
        triggers.append("数值或科学符号")
    if (
        block.get("conflicts")
        or block.get("protected_names")
        or (re.search(r"\b[A-Z]{3,}[a-z]?\b", src) and not block.get("terms"))
    ):
        triggers.append("术语待核对")
    if len(src) >= 450 or (len(src) >= 180 and len(re.findall(r"[,;:，；：]", src)) >= 4):
        triggers.append("长句或复杂句")
    return triggers


class JobRun:
    def __init__(self, key, attempt, emit=lambda *a: None, stop=lambda: False):
        self.key = key
        self.attempt = attempt
        self.emit = emit
        self.stop = stop
        self.settings = store.job(key)["settings"]

    def phase(self, state, message=""):
        if self.stop():
            raise InterruptedError()
        store.set_state(self.key, state, message, self.attempt)
        self.emit(0, 1, message or state)

    def prepare(self):
        self.phase("准备", "核对原件")
        path = store.ensure_original(self.key, self.stop)
        value = store.job(self.key)
        if value["readonly"]:
            store.set_state(self.key, "历史成品", "旧版 PDF · 只读", self.attempt)
            return None
        if value["revision"]:
            return artwork.for_output(store.record(self.key))
        self.phase("分析", "提取文字、表格和图片")
        record = parse(
            path,
            self.settings.get("ocr", "auto"),
            self.emit,
            self.stop,
            cache=(taskdir(self.key) / "ocr", value["sha"]),
            spec=self.settings.get("pages", ""),
            include_labels=self.settings.get("prefer_complete", False),
        )
        release_ocr()
        self.emit(0, 1, "选择专业术语")
        configure(record, self.settings)
        store.seed(self.key, record, self.settings, self.attempt)
        return record

    def run(self, failed_pages=None, *, missing_pages=None):
        if missing_pages is not None:
            if failed_pages is not None:
                raise ValueError("请只选择一种补译方式。")
            failed_pages = missing_pages
        if failed_pages is not None:
            job = store.job(self.key)
            if (
                not job["revision"]
                or not isinstance(failed_pages, list)
                or not failed_pages
                or not all(type(p) is int and 0 <= p < job["page_count"] for p in failed_pages)
            ):
                raise ValueError("请选择有翻译失败记录的有效页码。")
        try:
            with _warmup(store.job(self.key), self.stop) as startup:
                blocks, rev = self._translate_document(startup, failed_pages, missing_pages is not None)
        except BudgetExhausted as exc:
            if not self.settings.get("skip_review") or not store.job(self.key)["revision"]:
                raise
            folder, manifest = self.export()
            store.set_state(
                self.key, "已暂停", str(exc) + " · " + store.job(self.key)["message"], self.attempt
            )
            return folder, manifest
        if blocks is None:
            return
        self.second_pass(blocks, rev)
        return self.export(
            skip_review=self.settings.get("skip_review", False),
            use_candidates=self.settings.get("use_candidates", False),
        )

    def _translate_document(self, startup, failed_pages=None, only_missing=False):
        record = self.prepare()
        if not record:
            return None, None
        self.settings = performance.effective(self.settings)
        blocks = record["blocks"]
        if failed_pages is not None:
            pages = set(failed_pages)
            blocks = [
                b
                for b in blocks
                if b["page"] in pages
                and (needs_translation(b, self.settings["target"]) if only_missing else b.get("error"))
                and not artwork.locked(b)
                and not b.get("locked")
                and not record["pages"][b["page"]].get("skip")
                and not b.get("preserve")
                and not b.get("confirmed")
            ]
            if not blocks:
                raise ValueError(
                    "所选页已无可补译缺项。" if only_missing else "所选页已无需要重试的失败段落。"
                )
        work = [
            b
            for b in blocks
            if not artwork.locked(b)
            and not b.get("preserve")
            and not b.get("confirmed")
            and not b.get("locked")
            and not b.get("skip")
            and (
                only_missing
                or not b["text"]
                or b.get("error")
                or self.settings.get("prefer_complete")
                and needs_translation(b, self.settings["target"])
            )
        ]
        rev = None
        if work and self.settings.get("tm_scope") in ("document", "global"):
            from .library import strict_match

            pending = []
            for b in work:
                if self.stop():
                    raise InterruptedError()
                if hit := strict_match(self.key, self.settings, b):
                    if rev is None:
                        rev = store.next_pass(self.key, self.attempt)
                    b.update(hit)
                    b.pop("error", None)
                    b.pop("cache", None)
                    store.checkpoint(self.key, b, rev, self.attempt, 0, 0)
                else:
                    pending.append(b)
            work = pending
        if work:
            self.phase("翻译", "检查翻译引擎")
            if startup is not None:
                prepared = startup.result()
                prepared.settings.update(self.settings)
                prepared.emit = self.emit
                resource = nullcontext(prepared)
            else:
                resource = Engine(
                    dict(self.settings, _job=self.key, _attempt=self.attempt), self.emit, self.stop
                )
            with resource as engine:
                if getattr(getattr(engine, "server", None), "label", None):
                    store.backend_label(self.key, self.attempt, engine.server.label)
                    self.settings["active_device"] = engine.server.device
                if rev is None:
                    rev = store.next_pass(self.key, self.attempt)
                cache = {}
                for b in blocks:
                    if (
                        b.get("cache")
                        and b.get("initial")
                        and not any(b.get(k) for k in ("error", "pending", "auto", "confirmed", "issues"))
                    ):
                        cache[b["cache"]] = b["initial"]
                concurrent = getattr(engine, "server", None) and self.settings.get("parallel", 1) > 1
                if concurrent:
                    for idx, (b, calls, tokens) in enumerate(
                        _parallel(engine, work, self.settings, cache, self.stop)
                    ):
                        self.emit(idx, len(work), f"第 {b['page'] + 1} 页 · 本机并行翻译")
                        store.checkpoint(self.key, b, rev, self.attempt, calls, tokens)
                        if b.get("error") and not any(
                            w in b["error"] for w in ("公式标记", "空译文", "长度限制", "结果为空")
                        ):
                            raise ValueError(b["error"])
                for index, b in enumerate([] if concurrent else work):
                    if self.stop():
                        raise InterruptedError()
                    self.emit(index, len(work), f"第 {b['page'] + 1} 页  ·  翻译及校对")
                    b["cache"] = _cache_key(b, self.settings)
                    calls, tokens = engine.calls, engine.tokens
                    try:
                        if b["cache"] in cache:
                            b["initial"] = cache[b["cache"]]
                            b.pop("error", None)
                            review_result(
                                b,
                                b["initial"],
                                self.settings["target"],
                                auto_fix=self.settings.get("auto_fix", True),
                            )
                            b["reused"] = True
                        else:
                            _translate(b, self.settings, engine)
                            if not b.get("pending") and not b["issues"] and not b.get("auto"):
                                cache[b["cache"]] = b["initial"]
                        if self.stop():
                            raise InterruptedError()
                    except BudgetExhausted:
                        if b.get("initial") or b.get("pending") or b.get("text"):
                            store.checkpoint(self.key, b, rev, self.attempt, 0, 0)
                        raise
                    except ValueError as exc:
                        b["error"] = str(exc)
                        b["issues"] = ["翻译失败"]
                        store.checkpoint(
                            self.key,
                            b,
                            rev,
                            self.attempt,
                            0 if getattr(engine, "reserved", False) else engine.calls - calls,
                            0 if getattr(engine, "reserved", False) else engine.tokens - tokens,
                        )
                        if not any(w in str(exc) for w in ("公式标记", "空译文", "长度限制", "结果为空")):
                            raise
                        continue
                    store.checkpoint(
                        self.key,
                        b,
                        rev,
                        self.attempt,
                        0 if getattr(engine, "reserved", False) else engine.calls - calls,
                        0 if getattr(engine, "reserved", False) else engine.tokens - tokens,
                    )
        return blocks, rev

    def second_pass(self, work, rev):
        key = self.settings.get("review_engine")
        risks = [
            b
            for b in work
            if not artwork.locked(b)
            and not b.get("locked")
            and not b.get("confirmed")
            and not b.get("error")
            and not b.get("preserve")
            and not b.get("memory")
            and b.get("text")
            and (b.get("second_opinion") or {}).get("model") != key
            and review_reasons(b)
        ]
        if not risks or key not in ("hy-7", "hy-3-7") or key == self.settings["engine"]:
            return
        self.phase("翻译", "本地模型独立复核 · 不改写译文")
        with Engine(
            dict(self.settings, engine=key, strict_offline=True, parallel=1), self.emit, self.stop
        ) as reviewer:
            if rev is None:
                rev = store.next_pass(self.key, self.attempt)
            for i, b in enumerate(risks):
                if self.stop():
                    raise InterruptedError()
                self.emit(i, len(risks), "核对高风险段落")
                calls, tokens = reviewer.calls, reviewer.tokens
                alternate = reviewer.translate(b["src"], b.get("terms", []), context=b.get("context", ""))
                target = b.get("pending") or b["text"]
                evidence = changes(target, alternate)
                reason = "、".join(evidence) or (
                    "两次译文一致" if alternate == target else "措辞不同，请对照原文"
                )
                b["second_opinion"] = dict(
                    model=key,
                    text=alternate,
                    reason=reason,
                    triggers=review_reasons(b),
                    source_diffs=changes(b["src"], alternate),
                    compared_to="pending" if b.get("pending") else "text",
                )
                if evidence:
                    b["issues"].append("复核存在差异 · " + reason)
                store.checkpoint(
                    self.key, b, rev, self.attempt, reviewer.calls - calls, reviewer.tokens - tokens
                )

    def translate_one(self, bid, revision):
        store.ensure_original(self.key, self.stop)
        record = store.record(self.key)
        artwork.mark(record)
        b = next((b for b in record["blocks"] if b["id"] == bid), None)
        if not b:
            raise ValueError("找不到原文段落。")
        if artwork.read_only(b) or b.get("locked"):
            raise ValueError("图表数据或该项已锁定，保留原样。")
        self.phase("重译", "只重新翻译所选段落")
        with Engine(
            dict(self.settings, _job=self.key, _attempt=self.attempt), self.emit, self.stop
        ) as engine:
            value = engine.translate(b["src"], b.get("terms", []), retry=True, context=b.get("context", ""))
            if self.stop():
                raise InterruptedError()
            store.edit(
                self.key,
                bid,
                "局部重译",
                value,
                expected=revision,
                calls=0 if getattr(engine, "reserved", False) else engine.calls,
                tokens=0 if getattr(engine, "reserved", False) else engine.tokens,
                attempt=self.attempt,
            )
        self.export()

    def export(
        self,
        mode=None,
        dual=None,
        *,
        skip_review=None,
        use_candidates=None,
        continuation=None,
        remember_review=False,
    ):
        self.phase("试排", "核对修订与来源")
        source = store.ensure_original(self.key, self.stop)
        meta, saved = store.checkpoint_view(self.key)
        if meta["readonly"]:
            raise ValueError("旧版成品只读。")
        record = for_delivery(saved, self.stop)
        record["target"] = self.settings["target"]
        mode = mode or self.settings.get("mode", "smart")
        dual = dual or self.settings.get("dual", "repeat")
        self.phase("导出", "准备单语和双语 PDF")
        folder, manifest = render(
            source,
            record,
            taskdir(self.key) / "exports",
            meta["revision"],
            mode,
            dual,
            self.emit,
            self.stop,
            skip_review=self.settings.get("skip_review", False) if skip_review is None else skip_review,
            use_candidates=self.settings.get("use_candidates", False)
            if use_candidates is None
            else use_candidates,
            continuation=self.settings.get("continuation", False)
            if continuation is None
            else bool(continuation),
        )
        if self.stop():
            raise InterruptedError()
        store.publish(self.key, folder, manifest, self.attempt, remember_review=remember_review)
        self.emit(1, 1, "试排完成" if manifest["draft"] else "导出完成")
        return folder, manifest
