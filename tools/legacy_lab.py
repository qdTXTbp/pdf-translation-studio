"""Manual v2.0.3 -> candidate rehearsal on copies. Requires Windows, both signed
candidate packages, the archived source tree, the original portable ZIP and the
isolated QA Argos package. Never registers an application or writes to an actual profile.
"""

import argparse
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from upgrade_lab import seed, worker

from studio import VERSION, updater, updates
from studio.paths import digest, read, save

ROOT = Path(__file__).resolve().parents[1]
PRIOR = "ce6ec25f95ad26ffbde3eb66e6387ee174038066f535861f6d67c6b32ad57e2f"
OLD = r"""
import sys
from pathlib import Path
from studio import VERSION, settings, store, vocabulary, paths
assert VERSION=="2.0.3"
sys.path.insert(0,sys.argv[1])
from stress210 import run, fixture
exe=Path(sys.argv[2])
store.initialize()
prefs=dict(settings.defaults(),theme="dark",engine="argos-en-zh",source="en",target="zh",local_only=True,genre="普通文档",vocabulary="manual")
settings.remember(prefs)
lib,_=vocabulary.commit("自定义试验库",[dict(source="birefringence",target="双折射",src_lng="en",tgt_lng="zh")])
key=store.create(fixture(paths.HOME,2),settings.snapshot(prefs))
ok=run(key,exe)
assert ok['saved']==ok['total'] and ok['calls']
bid=next(b["id"] for b in store.record(key)["blocks"] if not b["preserve"])
rev=store.edit(key,bid,"人工修订","核准的晶体性质")
part=store.create(fixture(paths.HOME,18),settings.snapshot(prefs))
cancel=run(part,exe,True)
assert cancel["state"]=="已暂停" and 0<cancel["saved"]<cancel["total"]
old={b["id"]:b["text"] for b in store.record(part)["blocks"] if b.get("text") and not b["preserve"]}
assert old
paths.save(paths.HOME/"seed.json",dict(key=key,rev=rev,bid=bid,partial=part,lib=lib,old=old,calls=cancel["calls"]))
"""
NEW = r"""
import sqlite3,sys
from pathlib import Path
from studio import VERSION,settings,store,vocabulary,library
from studio.paths import HOME,read,save
sys.path.insert(0,sys.argv[1])
from stress210 import run
exe=Path(sys.argv[2])
s=read(HOME/"seed.json")
p=settings.preferences()
assert p["theme"]=="dark" and p["engine"]=="argos-en-zh" and p["local_only"]
assert vocabulary.libraries()[s["lib"]]["terms"][0]["target"]=="双折射"
assert store.job(s["key"])["revision"]==s["rev"]
assert next(b for b in store.record(s["key"])["blocks"] if b["id"]==s["bid"])["text"]=="核准的晶体性质"
assert store.history(s["key"],s["bid"])
assert library.collect(s["key"])[0]==1
key=s["partial"]
assert store.job(key)["state"]=="已暂停"
no_inference=sys.argv[3]=="smoke"
if no_inference:
 import os
 from upgrade_lab import worker
 assert p["performance"]=="quiet"
 test_job=s["key"]
 before=store.job(test_job)["calls"]
 worker(exe.parent,HOME,os.environ.copy(),dict(op="export",mode="smart",dual="repeat",job=test_job,attempt=store.start(test_job,"试排")))
 assert store.job(test_job)["calls"]==before
 assert store.job(key)["state"]=="已暂停" and store.job(key)["calls"]==s["calls"]
else:
 done=run(key,exe)
 assert done["saved"]==done["total"] and done["calls"]>s["calls"]
final={v["id"]:v for v in store.record(key)["blocks"]}
assert all(final[k]["text"]==text for k,text in s["old"].items())
folder,report=store.products(s["key"] if no_inference else key)
assert len(report["outputs"])==2 and all(len(pdf["origins"])==(2 if no_inference else 18) for pdf in report["outputs"].values())
with store.db()as db:
 assert db.execute("PRAGMA quick_check").fetchone()[0]=="ok"
 assert db.execute("PRAGMA user_version").fetchone()[0]==2
result=dict(retained=len(s["old"]),verified_revision=s["rev"],new_pdfs=2)
if no_inference:
 result.update(performance=p["performance"],new_translation_calls=0,checked_existing_partial=True)
else:
 result.update(translated=done["saved"],total=done["total"],calls=done["calls"])
save(HOME/"done.json",result)
"""


def inventory(home):
    entries = {}
    for f in home.rglob("*"):
        if f.is_file():
            n = f.relative_to(home).as_posix()
            if n.startswith(("jobs/", "engines/", "vocab/")) or f.suffix == ".pdf" or n == "settings.json":
                entries[n] = digest(f)
    return entries


def prepare(lab):
    base = lab / "legacy203"
    base.mkdir()
    old = ROOT / "release" / "2.0.3" / updates.artifact("2.0.3", "portable")[0]
    if digest(old) != PRIOR:
        raise ValueError("Unexpected 2.0.3 build")
    updater.unpack(old, base / "program")
    home = base / "profile"
    shutil.copytree(lab / "engines" / "argos-en-zh", home / "engines" / "argos-en-zh")
    seed(home, lab / "base203", OLD, environment(home), ROOT / "tools", base / "program" / updater.EXE)
    save(base / "inventory.json", inventory(home))
    print("2.0.3 frozen workers: confirmed edit and partial translations prepared", flush=True)


def environment(home):
    env = dict(
        os.environ,
        PTS_HOME=str(home),
        QT_QPA_PLATFORM="offscreen",
        PYTHONUTF8="1",
        PYINSTALLER_RESET_ENVIRONMENT="1",
    )
    for key in ("PYTHONPATH", "PTS_PRIVATE_BASE", "PTS_CODE"):
        env.pop(key, None)
    return env


def run(root, lab, stage, kind, inference=False):
    root.mkdir()
    home = root / (".pts-update-" + uuid.uuid4().hex) / "probe"
    old = lab / "legacy203"
    shutil.copytree(old / "profile", home)
    before = read(old / "inventory.json")
    assert before == inventory(home)
    env = environment(home)
    app = root / updater.BUNDLE
    bundle = read(stage / "release" / f"update-{VERSION}.json")
    info = updates.verify_manifest(bundle, "preview", "2.0.3")
    pkg = stage / "release" / updates.artifact(VERSION, kind)[0]
    updates.validate_binary(pkg, info["artifacts"][kind])
    if kind == "setup":
        # Verify same-directory Inno extraction over the real previous application files.
        shutil.copytree(old / "program", app)
        (app / "用户文件.txt").write_bytes(b"keep")
        subprocess.run(
            [
                pkg,
                "/VERYSILENT",
                "/NORESTART",
                "/NOICONS",
                "/SUPPRESSMSGBOXES",
                "/PTSSTAGE=1",
                "/DIR=" + str(app),
            ],
            cwd=root,
            env=env,
            timeout=180,
            check=True,
            creationflags=0x08000000,
        )
        assert (app / "用户文件.txt").read_bytes() == b"keep" and not list(app.glob("unins*.dat"))
    else:
        updater.unpack(pkg, app)
    updater.authenticate(app, VERSION)
    assert updater.tree(app) == updater.tree(stage / "dist" / updater.BUNDLE)
    exe = app / updater.EXE
    subprocess.run(
        [exe, "--check-install", VERSION], cwd=app, env=env, timeout=100, check=True, creationflags=0x08000000
    )
    assert read(home / "health.json")["version"] == VERSION
    worker(app, home, env, dict(op="verify", key="argos-en-zh"))
    seed(home, stage, NEW, env, ROOT / "tools", exe, "resume" if inference else "smoke")
    after = inventory(home)
    original = read(old / "profile" / "settings.json")
    current = read(home / "settings.json")
    assert all(current[k] == v for k, v in original.items())
    assert all(after[k] == v for k, v in before.items() if k != "settings.json")
    return dict(
        original_zip_sha256=PRIOR,
        kind=kind,
        version=VERSION,
        package_sha256=digest(pkg),
        old_preferences_verified=len(original),
        new_preference_keys=sorted(set(current) - set(original)),
        older_files_verified=len(before) - 1,
        old_pdf_files_verified=sum(n.endswith(".pdf") for n in before),
        preserved=["preferences", "theme", "engine", "vocabulary", "revision", "copy", "old PDFs", "history"],
        same_directory_overlay=kind == "setup",
        registered=False,
        checked_argos_files=True,
        offline_argos=inference,
        **read(home / "done.json"),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("lab", type=Path)
    parser.add_argument("--stage", type=Path)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument(
        "--allow-load", action="store_true", help="Allow translating the fixture with real Argos"
    )
    args = parser.parse_args()
    if args.prepare and not args.allow_load:
        parser.error("Creating the old fixture runs a model. Supply --allow-load on an idle test machine.")
    lab = args.lab.resolve()
    if os.name != "nt" or not lab.is_relative_to(ROOT / ".scratch") or not __debug__:
        raise SystemExit("Isolated Windows lab with assertions required")
    if args.prepare:
        prepare(lab)
    if args.stage:
        dest = lab / ("legacy-upgrade-" + uuid.uuid4().hex[:8])
        dest.mkdir()
        print(dest, flush=True)
        results = []
        for kind in ("portable", "setup"):
            result = run(dest / kind, lab, args.stage.resolve(), kind, args.allow_load)
            results.append(result)
            save(dest / "result.json", results)
            print(result, flush=True)
