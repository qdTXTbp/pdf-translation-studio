"""Small process entry points. All requests and results are isolated by a random id."""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

from .paths import HOME, PRIVATE, fingerprint, init_dirs, read, save


def request_path(ticket, suffix):
    if not re.fullmatch("[a-f0-9]{32}", ticket):
        raise ValueError("无效的请求编号。")
    return HOME / "cache" / (ticket + "." + suffix)


def thumbnail(page, width=104):
    import base64

    import pymupdf as fitz

    try:
        scale = min(width * 1.42 / max(1, page.rect.height), width / max(1, page.rect.width))
        pix = page.get_pixmap(
            matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False, annots=False
        )
        return base64.b64encode(pix.tobytes("png")).decode("ascii")
    except (ValueError, RuntimeError, MemoryError):
        return ""


def inspect_files(paths, target="zh", emit=lambda *a: None, stop=lambda: False):
    import pymupdf as fitz

    from .analysis import FLAGS, analyze
    from .vocabulary import Matcher, detect_genre, libraries

    matcher = Matcher(libraries(), target)
    out = []
    for idx, p in enumerate(paths):
        if stop():
            raise InterruptedError()
        try:
            with fitz.open(p) as pdf:
                if pdf.needs_pass:
                    raise ValueError("需要密码，先导出可读取的副本。")
                if not pdf.is_pdf or not len(pdf):
                    raise ValueError("没有可读取的 PDF 页面。")
                scan = 0
                risks = []
                chars = 0
                sample = []
                points = set(range(min(3, len(pdf)))) | {round(j * (len(pdf) - 1) / 18) for j in range(19)}
                for i, page in enumerate(pdf):
                    if stop():
                        raise InterruptedError()
                    emit(i, len(pdf), f"文档 {idx + 1}/{len(paths)} · 检查扫描页")
                    evidence = analyze(page)
                    risks.append(evidence.public())
                    chars += evidence.chars
                    scan += int(evidence.route != "native")
                    if (
                        i in points
                        and not evidence.hidden
                        and (not (evidence.unknown or evidence.suspect) or evidence.route == "region")
                    ):
                        sample.append(page.get_text("text", flags=FLAGS)[:2000])
                content = "\n".join(sample)
                jp = len(re.findall("[ぁ-ヿ]", content))
                zh = len(re.findall("[一-龥]", content))
                language = (
                    "日语"
                    if jp > 15
                    else "中文"
                    if zh > len(content) * 0.12
                    else "英语"
                    if len(re.findall("[a-zA-Z]", content)) > 40
                    else "自动识别"
                )
                out.append(
                    dict(
                        path=p,
                        pages=len(pdf),
                        thumb=thumbnail(pdf[0], 268 if len(paths) == 1 else 104) if idx < 60 else "",
                        scans=scan,
                        risks=risks,
                        chars=chars,
                        title=pdf.metadata.get("title") or Path(p).stem,
                        genre=detect_genre(content),
                        language=language,
                        recommend=matcher.recommend(content),
                        size=Path(p).stat().st_size,
                    )
                )
        except InterruptedError:
            raise
        except Exception as exc:
            out.append(
                dict(path=p, error=str(exc) if isinstance(exc, ValueError) else "页结构异常或文件无法打开")
            )
    return out


def preview(data):
    import pymupdf as fitz

    file = Path(data["file"])
    from . import performance

    info = performance.memory()
    low = performance.current().name == "quiet" and info and info[1] < 2048
    w = min(1500 if low else 3200, max(260, int(data.get("width", 850))))
    idx = int(data["page"])
    name = (
        "p-"
        + fingerprint([str(file.resolve()), file.stat().st_mtime_ns, file.stat().st_size, w, idx, bool(low)])
        + ".png"
    )
    target = HOME / "cache" / name
    with fitz.open(file) as doc:
        if doc.needs_pass:
            raise ValueError("此文件已加密。")
        if not 0 <= idx < len(doc):
            raise ValueError("预览页码超出范围。")
        page = doc[idx]
        if not target.is_file():
            scale = min(w / max(1, page.rect.width), (2100 if low else 4600) / max(1, page.rect.height))
            pix = page.get_pixmap(
                matrix=fitz.Matrix(scale, scale), alpha=False, colorspace=fitz.csRGB, annots=True
            )
            temp = target.with_suffix(f".{os.getpid()}.png")
            pix.save(temp)
            os.replace(temp, target)
            from . import maintenance, settings

            maintenance.trim_previews(settings.preferences()["cache_mb"], keep=target)
        return dict(
            path=str(target),
            pages=len(doc),
            rect=list(page.rect),
            matrix=list(page.rotation_matrix),
            index=idx,
        )


def execute(data, emit, stop):
    op = data["op"]
    if PRIVATE and op in {"software", "migration", "providers", "download", "install", "register"}:
        raise ValueError("临时离线工作区不支持此操作。")
    if op == "software":
        from .updates import operation

        return operation(data, emit, stop)
    if op == "preview":
        return preview(data)
    if op == "inspect":
        return inspect_files(data["paths"], data["target"], emit, stop)
    if op == "snapshot":
        from .delivery import snapshot

        return snapshot(data, emit, stop)
    if op == "copy_saved":
        from . import store
        from .delivery import copy_set, saved_result

        uid = data["source_job"]
        edition = data["edition"]
        if edition not in {row["name"] for row in store.editions(uid)}:
            raise ValueError("找不到原试排版本，请刷新任务列表。")
        folder, manifest = store.products(uid, edition)
        if not manifest:
            raise ValueError("试排版本缺少清单，请重新试排。")
        return saved_result(copy_set(store.job(uid), folder, manifest, data["save_to"]), manifest)
    if op == "docx":
        from .word_reading import export

        return dict(
            saved_docx=str(export(data["source_job"], data["destination"], data["revision"], emit, stop))
        )
    if op == "structure":
        from .structure import revise

        return dict(
            selected=revise(
                data["job"],
                data["page"],
                data["rev"],
                data["action"],
                attempt=data["attempt"],
                clip=data.get("clip"),
                stop=stop,
            )
        )
    if op in ("translate", "export", "retry", "read"):
        from .pipeline import JobRun

        t = JobRun(data["job"], data["attempt"], emit, stop)
        products = None
        if op == "read":
            from . import store

            t.prepare()
            store.set_state(data["job"], "已暂停", "仅阅读 · 可继续翻译", data["attempt"])
        elif op == "translate":
            if "missing_pages" in data:
                products = t.run(missing_pages=data["missing_pages"])
            elif "failed_pages" in data:
                products = t.run(failed_pages=data["failed_pages"])
            else:
                products = t.run()
        elif op == "export":
            products = t.export(
                data["mode"],
                data["dual"],
                skip_review=data.get("skip_review"),
                use_candidates=data.get("use_candidates"),
                continuation=data.get("continuation"),
                remember_review=data.get("remember_review", False),
            )
        else:
            t.translate_one(data["bid"], data["rev"])
        if products and products[1].get("review_skipped"):
            from . import store
            from .delivery import copy_set, saved_result

            folder, manifest = products
            destination = data.get("save_to")
            if not destination and op == "translate" and not PRIVATE:
                destination = (read(HOME / "settings.json", {}) or {}).get("output")
                if not destination:
                    destination = HOME / "导出"
                    try:
                        destination.mkdir(exist_ok=True)
                    except OSError:
                        return {
                            "edition": folder.name,
                            "save_error": "成品已保留。请在「预览与导出」中改选可写目录另存。",
                        }
            if destination:
                try:
                    path = copy_set(store.job(data["job"]), folder, manifest, destination)
                except (ValueError, OSError):
                    return {
                        "edition": folder.name,
                        "save_error": "排版已完成，另存失败。请在「预览与导出」中选择可写目录重试。",
                    }
                return saved_result(path, manifest)
        return {}
    if op == "hardware":
        from .resources import hardware

        return hardware()
    if op in ("download", "install", "verify", "register"):
        from .resources import install, register, verify

        if op == "download":
            from .downloads import download

            download(data["key"], emit, stop, data.get("mirror", False))
        if op == "install":
            install(data["key"], data["file"], emit, stop)
        if op == "verify":
            verify(data["key"], emit, stop)
        if op == "register":
            return dict(key=register(data["file"], stop))
        return {}
    if op == "providers":
        from .engines import model_list

        return model_list(data["endpoint"])
    if op == "compare":
        from .trial import compare

        return compare(data["settings"], emit, stop)
    if op == "inference":
        from .engines import Engine

        with Engine(data["settings"], emit, stop) as e:
            sample = "样品厚度为 0.25 mm。" if e.target == "en" else "The sample thickness is 0.25 mm."
            if e.key not in ("openai", "ollama", "lmstudio", "deepseek") and e.target == "zh":
                from .trial import measure

                r = measure(e, emit, stop)
                return dict(
                    src=f"四项实测 · {r['seconds']:.1f} 秒 · {r['flags']} 项提示 · {r['device']}",
                    answer=" / ".join(item["answer"] for item in r["items"]),
                    calls=e.calls,
                    tokens=e.tokens,
                )
            return dict(src=sample, answer=e.translate(sample), calls=e.calls, tokens=e.tokens)
    if op == "backup":
        from .maintenance import snapshot

        return snapshot(data["destination"], emit, stop)
    if op == "trim":
        from .maintenance import trim_previews

        return {"freed": trim_previews(0)}
    if op == "migration":
        from .migration import migrate

        return migrate(data, emit, stop)
    raise ValueError("未知的任务类型。")


def main(ticket):
    init_dirs()
    data = read(request_path(ticket, "request"))
    from . import performance

    # Read the current global setting even for a job saved by an older release.
    prefs = read(HOME / "settings.json", {}) or {}
    limits = performance.policy(prefs.get("performance"))
    limited = performance.constrain(limits)
    key = data.get("job")
    sequence = 0
    last = 0.0
    last_title = ""
    canceled = request_path(ticket, "cancel")

    def emit(i, n, label):
        nonlocal sequence, last, last_title
        now = time.monotonic()
        if now - last < 0.12 and i < n and (label == last_title or now - last < 0.065):
            return
        sequence += 1
        last = now
        last_title = label
        event = dict(seq=sequence, job=key, attempt=data.get("attempt"), done=i, total=n, label=label)
        if sys.stdout:
            try:
                print("!PTS!" + json.dumps(event), flush=True)
                return
            except (OSError, AttributeError):
                pass
        save(request_path(ticket, "progress"), event)

    def stop():
        return canceled.is_file()

    response = {"ok": False}
    try:
        if data["op"] in {
            "read",
            "inspect",
            "translate",
            "retry",
            "export",
            "snapshot",
            "copy_saved",
            "docx",
            "structure",
            "inference",
            "compare",
        }:
            if not limited:
                emit(0, 1, "系统不支持 CPU 百分比上限，仍按线程数限制运行")
            stop = performance.guard(stop)
            if stop():
                raise InterruptedError()
        result = execute(data, emit, stop)
        response = {"ok": True, "data": result}
    except InterruptedError as e:
        from .engines import BudgetExhausted

        response.update(
            canceled=True,
            pressure=isinstance(e, performance.ResourcePause),
            message=str(e)
            if isinstance(e, (BudgetExhausted, performance.ResourcePause))
            else "已停止，保留已保存的进度",
        )
    except Exception as exc:
        msg = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else ""
        if isinstance(exc, PermissionError):
            msg = "该文件正被使用或没有访问权限，请换一个可写目录。"
        if isinstance(exc, FileNotFoundError):
            msg = "找不到需要的文件，请检查路径或重新安装组件。"
        if isinstance(exc, OSError) and exc.errno == 28:
            msg = "磁盘空间不足，请清理后重试。"
        msg = msg[:360] or f"处理失败（{type(exc).__name__}），请检查文件、引擎和可用空间。"
        response.update(message=msg)
        import traceback

        trace = [
            f"{Path(t.filename).name}:{t.lineno} {t.name}" for t in traceback.extract_tb(exc.__traceback__)
        ]
        save(HOME / "logs" / (ticket + ".json"), dict(op=data["op"], type=type(exc).__name__, stack=trace))
    if not response["ok"] and key:
        from . import store

        try:
            store.set_state(
                key, "已暂停" if response.get("canceled") else "失败", response["message"], data["attempt"]
            )
        except InterruptedError:
            pass
    save(request_path(ticket, "result"), response)
    return 0 if response["ok"] else 1
