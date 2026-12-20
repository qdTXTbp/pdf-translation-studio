"""Copy a verified pair of PDFs and its review report without loading Qt."""

import shutil
import uuid
from pathlib import Path

from .layout import DUALS, LAYOUTS
from .paths import digest, save


def copy_set(job, folder, manifest, destination, bundle=("mono", "dual")):
    root = Path(destination)
    if not root.is_dir():
        raise ValueError("请选择现有的保存目录。")
    name = Path(job["name"]).stem[:85]
    version = f"r{manifest['revision']}"
    tag = " · 未校对" if manifest.get("review_skipped") else " · 待校对" if manifest["draft"] else ""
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
            "coverage": {k: manifest["outputs"][k].get("coverage") for k in bundle},
            "layout": LAYOUTS[manifest["mode"]],
            "dual": DUALS[manifest["dual_mode"]],
            "checks": manifest["warnings"],
            "open_blocks": manifest["unresolved"],
            "source_sha256": manifest["source"],
            "files": {k: manifest["outputs"][k]["sha256"] for k in bundle},
        }
        save(tmp / "校对清单.json", report)
        final = root / stem
        n = 1
        while final.exists():
            n += 1
            final = root / f"{stem} ({n})"
        tmp.rename(final)
        return final
    finally:
        if tmp.is_dir():
            shutil.rmtree(tmp, ignore_errors=True)
