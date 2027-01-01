"""Copy a verified pair of PDFs and its review report without loading Qt."""

import shutil
import tempfile
import uuid
from pathlib import Path

from .layout import DUALS, LAYOUTS
from .paths import digest, save


def _commit(tmp, root, stem):
    for n in range(1, 10001):
        final = root / (stem if n == 1 else f"{stem} ({n})")
        if final.exists():
            continue
        try:
            tmp.rename(final)
        except FileExistsError:
            continue
        return final
    raise ValueError("同名成品过多，请更换保存目录。")


def saved_result(path, manifest):
    result = dict(
        saved_to=str(path),
        status=manifest.get("status", ""),
        missing_count=len(manifest.get("missing", [])),
        early_export=bool(manifest.get("early_export")),
    )
    if manifest.get("coverage_alert"):
        result["coverage_warning"] = "部分页面缺少可见译文，请检查校对清单。"
    if unresolved := (manifest.get("inventory") or {}).get("unclassified"):
        result["coverage_warning"] = (
            result.get("coverage_warning", "") + f"{len(unresolved)} 处来源待核实，请查看缺项和位置。"
        )
    if kept := (manifest.get("inventory") or {}).get("retained_symbols"):
        result["coverage_warning"] = (
            result.get("coverage_warning", "") + f"{len(kept)} 处图中标记保留原样，OCR 读数待核。"
        )
    return result


def snapshot(data, emit, stop):
    """Render an independent copy. No engine, write transaction or latest-edition update."""
    from . import store
    from .layout import render
    from .quality import for_delivery

    key = data["source_job"]
    job, record = store.checkpoint_view(key, allow_empty=True)
    if job["readonly"]:
        raise ValueError("旧版成品只读，请在原件列表另存。")
    root = Path(data["save_to"])
    if not root.is_dir():
        raise ValueError("请先选择可写的保存目录。")
    original = store.original(key) if job["sha"] else Path(job["source"])
    sha = digest(original, stop)
    if job["sha"] and sha != job["sha"]:
        raise ValueError("任务原件已变化。请先恢复原件。")
    stamp = {k: job[k] for k in ("revision", "done", "total", "updated")}
    if record is None:
        # A queued job may not even have an internal original yet. Never race
        # ensure_original() or count the unexamined pages as translations.
        import pymupdf as fitz

        name = Path(job["name"]).stem[:85] + " · 未翻译"
        with tempfile.TemporaryDirectory(prefix=".pts-", dir=root) as temp:
            tmp = Path(temp)
            out = tmp / (name + ".pdf")
            shutil.copyfile(original, out)
            if stop():
                raise InterruptedError()
            if digest(out, stop) != sha or digest(original, stop) != sha:
                raise ValueError("复制过程中原件已变化，请重试。")
            with fitz.open(out) as doc:
                count = len(doc)
            report = dict(
                status="未翻译",
                early_export=True,
                revision=0,
                checkpoint=stamp,
                source_sha256=sha,
                files={"original": sha},
                translated_count=0,
                untranslated_pages=list(range(1, count + 1)),
                partial=True,
            )
            save(tmp / "校对清单.json", report)
            return saved_result(_commit(tmp, root, name), report)
    settings = job["settings"]
    view = for_delivery(record, stop)
    view["target"] = settings.get("target", "zh")
    with tempfile.TemporaryDirectory(prefix="pts-progress-", dir=store.taskdir(key)) as temp:
        folder, report = render(
            original,
            view,
            temp,
            job["revision"],
            data.get("mode", settings.get("mode", "smart")),
            data.get("dual", settings.get("dual", "repeat")),
            emit,
            stop,
            skip_review=True,
            use_candidates=True,
            continuation=data.get("continuation", settings.get("continuation", False)),
        )
        if report["source"] != sha or digest(original, stop) != sha:
            raise ValueError("生成期间原件已变化，请重试。")
        report.update(early_export=True, checkpoint=stamp)
        if stop():
            raise InterruptedError()
        return saved_result(copy_set(job, folder, report, root), report)


def copy_set(job, folder, manifest, destination, bundle=("mono", "dual")):
    root = Path(destination)
    if not root.is_dir():
        raise ValueError("请选择现有的保存目录。")
    name = Path(job["name"]).stem[:85]
    version = f"r{manifest['revision']}"
    tag = " · 未校对" if manifest.get("review_skipped") else " · 待校对" if manifest["draft"] else ""
    if manifest.get("partial"):
        tag = " · " + manifest["status"] + tag
    stem = f"{name} · {version}{tag}"
    tmp = root / (".pts-" + uuid.uuid4().hex)
    tmp.mkdir()
    try:
        for key in bundle:
            source = folder / (key + ".pdf")
            out = tmp / (name + (" · 单语" if key == "mono" else " · 双语") + tag + ".pdf")
            shutil.copyfile(source, out)
            if digest(out) != manifest["outputs"][key]["sha256"]:
                raise ValueError("成品校验失败，请重新试排。")
        report = {
            "revision": manifest["revision"],
            "draft": manifest["draft"],
            "review_skipped": bool(manifest.get("review_skipped")),
            "review_items": manifest.get("review_items", []),
            "candidates_used": manifest.get("candidates_used", []),
            "missing": manifest.get("missing", []),
            "missing_items": manifest.get("missing_items", []),
            "status": manifest.get("status", ""),
            "partial": bool(manifest.get("partial")),
            "translated_count": manifest.get("translated_count"),
            "early_export": bool(manifest.get("early_export")),
            "inventory": manifest.get("inventory"),
            "checkpoint": manifest.get("checkpoint"),
            "locations": {k: manifest["outputs"][k].get("locations", {}) for k in bundle},
            "coverage": {k: manifest["outputs"][k].get("coverage") for k in bundle},
            "navigation": {k: manifest["outputs"][k].get("navigation") for k in bundle},
            "local_reflow": manifest.get("local_reflow", []),
            "layout": LAYOUTS[manifest["mode"]],
            "continuation_pages": manifest.get("continuation_pages", 0),
            "continued_blocks": manifest.get("continued_blocks", []),
            "origins": {k: manifest["outputs"][k].get("origins", []) for k in bundle},
            "dual": DUALS[manifest["dual_mode"]],
            "checks": manifest["warnings"],
            "open_blocks": manifest["unresolved"],
            "source_sha256": manifest["source"],
            "files": {k: manifest["outputs"][k]["sha256"] for k in bundle},
        }
        save(tmp / "校对清单.json", report)
        return _commit(tmp, root, stem)
    finally:
        if tmp.is_dir():
            shutil.rmtree(tmp, ignore_errors=True)
