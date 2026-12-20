"""Collect the installed distributions' own notices and record the build inputs."""

from __future__ import annotations

import json
import platform
import shutil
from importlib.metadata import distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
target = ROOT / "build" / "notices"
target.mkdir(parents=True, exist_ok=True)
shutil.copytree(ROOT / "packaging" / "licenses", target / "licenses", dirs_exist_ok=True)
shutil.copyfile(ROOT / "requirements-lock.txt", target / "requirements-lock.txt")
shutil.copyfile(ROOT / "packaging" / "NOTICE.md", target / "NOTICE.md")
manifest = {"platform": "Windows x64", "python": platform.python_version(), "dependencies": []}
for item in (ROOT / "requirements-lock.txt").read_text(encoding="utf-8-sig").splitlines():
    if not item.strip() or item.startswith("#"):
        continue
    name, version = item.split("==")
    d = distribution(name)
    if d.version != version:
        raise RuntimeError(f"Unexpected {name} version {d.version}")
    md = d.metadata
    entry = {
        "name": name,
        "version": version,
        "source": f"https://pypi.org/project/{name}/{version}/",
        "license": (md.get("License-Expression") or md.get("License") or "See project")[:120],
        "files": [],
    }
    for f in d.files or []:
        file = d.locate_file(f)
        if not file.is_file() or file.stat().st_size > 4 * 1024**2:
            continue
        if not any(t in f.name.lower() for t in ("license", "licence", "copying", "notice", "copyright")):
            continue
        if f.suffix.lower() in (".py", ".pyc", ".pyd", ".dll"):
            continue
        dest = target / "packages" / name / f.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and not dest.read_bytes() == file.read_bytes():
            dest = dest.with_name(str(len(entry["files"])) + "-" + dest.name)
        shutil.copyfile(file, dest)
        entry["files"].append(dest.relative_to(target).as_posix())
    manifest["dependencies"].append(entry)
(target / "dependencies.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")
