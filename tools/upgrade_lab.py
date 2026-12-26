"""Exercise signed Windows builds in fresh profiles, never a real install.
The parent runs the staging UI action without displaying a window. The two runners,
workers, SQLite probes and restarted workspaces are the actual PyInstaller executables.
"""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psutil

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from studio import updater, updates  # noqa: E402
from studio.paths import digest, read, save  # noqa: E402

SEED = """
from pathlib import Path
from studio import VERSION,store,pipeline,settings,vocabulary
from studio.paths import HOME,save
from tests import test_tasks
assert VERSION=='2.0.3'
store.initialize()
settings.remember(dict(settings.defaults(),theme='dark',engine='hy-18'))
pipeline.Engine=test_tasks.Fake
key=test_tasks.create(HOME / 'samples')
op=test_tasks.run(key)
bid=store.record(key)['blocks'][1]['id']
store.edit(key,bid,'人工修订','人工确认译文')
save(HOME/'seed.json',dict(key=key,bid=bid,rev=store.job(key)['revision']))
save(HOME/'models'/'model-marker.json',{'id':'test model'})
save(vocabulary.PATH,{'history':[],'libraries':{}})
"""

PREPARE = """
import sys
from pathlib import Path
from studio import settings,store,library
from studio.paths import HOME,read
store.initialize()
p=settings.preferences()
assert p['theme']=='dark' and p['engine']=='hy-18'
settings.remember(dict(p,strict_offline=True,auto_check=False,channel='preview'))
s=read(HOME/'seed.json')
library.annotate(s['key'],0,s['bid'],'来自 2.0.3 的批注')
library.collect(s['key'])
"""

LAUNCH = """
import sys
from pathlib import Path
from studio import paths
app=Path(sys.argv[1])
paths.FROZEN=True
paths.APP=app
from studio import updater
sys.executable=str(app/updater.EXE)
updater.launch(sys.argv[2]=='rollback')
"""


def seed(home, code, src, env, *args):
    subprocess.run(
        [sys.executable, "-X", "utf8", "-c", src, *map(str, args)], cwd=code, check=True, env=env, timeout=70
    )


def worker(app, home, env, data):
    token = uuid.uuid4().hex
    save(home / "cache" / (token + ".request"), data)
    process = subprocess.run(
        [app / updater.EXE, "--worker", token], cwd=app, env=env, timeout=180, creationflags=0x08000000
    )
    result = read(home / "cache" / (token + ".result"))
    if not result or not result["ok"] or process.returncode:
        raise RuntimeError(str(result)[:200])
    return result["data"]


def profile_check(home):
    seed_data = read(home / "seed.json")
    with sqlite3.connect(home / "library.sqlite3") as db:
        assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
        (rev,) = db.execute("SELECT revision FROM jobs WHERE id=?", (seed_data["key"],)).fetchone()
        assert rev == seed_data["rev"]
        (block,) = db.execute(
            "SELECT data FROM blocks WHERE job=? AND bid=?", (seed_data["key"], seed_data["bid"])
        ).fetchone()
        assert json.loads(block)["text"] == "人工确认译文"
        assert db.execute("SELECT count(*) FROM notes").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM memory").fetchone()[0] > 0
        # WAL checkpointing changes raw database bytes even without row edits.
        # Compare the complete logical database, including all revisions.
        sql = tuple(db.iterdump())
    files = {
        p.relative_to(home).as_posix(): digest(p)
        for p in home.rglob("*")
        if p.is_file() and p.relative_to(home).parts[0] in {"models", "jobs", "vocab"}
    }
    return files, sql, read(home / "settings.json")


def verify_profile(home, before, stable, reverse):
    files, db, prefs = profile_check(home)
    old_files, old_db, old_prefs = before
    assert files == old_files, "Source, editions, vocabulary or model changed"
    assert db == old_db, "Database contents changed"
    assert all(k in prefs and prefs[k] == v for k, v in old_prefs.items())
    additions = {k: v for k, v in prefs.items() if k not in old_prefs}
    if stable and not reverse:
        assert additions == {"continuation": True}
    elif stable:
        assert additions in ({}, {"continuation": True})
    else:
        assert not additions
    return dict(existing_preferences=len(old_prefs), additions=additions, all_database_rows_preserved=True)


def cycle(home, env, app, code, version, reverse):
    journal = home / "updates" / "transaction.json"
    before = read(journal, {}).get("token")
    seed(home, code, LAUNCH, env, app, "rollback" if reverse else "install")
    deadline = time.monotonic() + 400
    while time.monotonic() < deadline:
        for f in app.parent.glob(".pts-update-*/failure.json"):
            raise RuntimeError(str(read(f)) + " see " + str(f.parent))
        log = read(journal, {})
        if log.get("token") != before and log.get("phase") == "healthy":
            assert log["version"] == version
            restored = app.parent / (".pts-update-" + log["token"])
            assert updater.tree(app) == log["next"] and updater.tree(restored / "previous") == log["previous"]
            backup = home / "updates" / "backups" / restored.name / "backup"
            for name, h in read(backup / "backups.json").items():
                assert digest(backup / name) == h
            assert not (restored / "backup").exists()
            if (home / "studio.lock").exists():
                for p in psutil.process_iter(["exe", "pid"]):
                    try:
                        if (
                            p.info["exe"]
                            and Path(p.info["exe"]) == app / updater.EXE
                            and "--history" in p.cmdline()
                            and p.environ().get("PTS_LAB_ID") == env["PTS_LAB_ID"]
                        ):
                            time.sleep(2.2)
                            assert p.is_running()
                            # Simulate power loss after a successful, idle restart. This child alone
                            # has the unique generated test directory, environment token and CLI.
                            p.terminate()
                            p.wait(timeout=15)
                            return dict(
                                version=version,
                                kind=log["kind"],
                                phase=log["phase"],
                                backup=True,
                                restarted=True,
                                probe=read(backup.parent / "probe" / "health.json")["version"],
                            )
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
        time.sleep(0.35)
    raise TimeoutError("background update did not finish")


def run(root, base, first, second, kind, *, stable=False):
    root.mkdir()
    home = root / "profile"
    env = dict(
        os.environ,
        PTS_HOME=str(home),
        PTS_LAB_ID=uuid.uuid4().hex,
        QT_QPA_PLATFORM="offscreen",
        PYINSTALLER_RESET_ENVIRONMENT="1",
        PYTHONUTF8="1",
    )
    env.pop("PYTHONPATH", None)
    seed(home, base, SEED, env)
    seed(home, first, PREPARE, env)
    before = profile_check(home)
    app = root / updater.BUNDLE
    v1, v2 = "2.1.0-rc.1", "2.1.0" if stable else "2.1.0-rc.2"
    path = first / "release" / updates.artifact(v1, kind)[0]
    if kind == "setup":
        subprocess.run(
            [
                path,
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
        )
        assert not list(app.glob("unins*.dat"))
        (app / "unins000.dat").write_bytes(b"installation detection test only")
    else:
        updater.unpack(path, app)
    assert updater.tree(first / "dist" / updater.BUNDLE) == updater.tree(app)
    extra = app / "保留资料.txt"
    extra.write_text("retain", encoding="utf8")
    package = second / "release" / updates.artifact(v2, kind)[0]
    reply = worker(
        app,
        home,
        env,
        dict(op="software", manifest=str(second / "release" / f"update-{v2}.json"), local=str(package)),
    )
    assert reply["kind"] == kind and reply["ready"]
    one = cycle(home, env, app, first, v2, False)
    one.update(verify_profile(home, before, stable, False))
    assert extra.read_text(encoding="utf8") == "retain"
    two = cycle(home, env, app, second, v1, True)
    two.update(verify_profile(home, before, stable, True))
    assert extra.read_text(encoding="utf8") == "retain"
    return dict(
        kind=kind,
        profile_from="2.0.3",
        release_key=stable,
        package_sha256=digest(package),
        migration="simulated job + confirmed human edit",
        install=one,
        rollback=two,
        original_and_export_files=sum(p.endswith(".pdf") for p in before[0]),
        verified_profile_files=len(before[0]) + 1,
        verified_notes_and_memory=True,
        simulated_installer_marker=kind == "setup",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("lab", type=Path)
    parser.add_argument("--kind", choices=["setup", "portable", "both"], default="both")
    parser.add_argument(
        "--stable-stage",
        help="Subdirectory of lab with the signed stable build. Source is the signed RC in final1.",
    )
    args = parser.parse_args()
    lab = args.lab.resolve()
    if os.name != "nt" or not lab.is_relative_to(REPO / ".scratch") or not __debug__:
        raise SystemExit("Windows lab under .scratch and assertions required")
    stable = bool(args.stable_stage)
    if stable:
        first, second = (lab / "final1").resolve(), (lab / args.stable_stage).resolve()
        assert first.parent == second.parent == lab and first != second
        assert (
            digest(first / "studio/trust.py")
            == digest(second / "studio/trust.py")
            == digest(REPO / "studio/trust.py")
        )
        updater.authenticate(first / "dist" / updater.BUNDLE, "2.1.0-rc.1")
        updater.authenticate(second / "dist" / updater.BUNDLE, "2.1.0")
        for build, v, current, channel in [
            (first, "2.1.0-rc.1", "2.0.3", "preview"),
            (second, "2.1.0", "2.1.0-rc.1", "stable"),
        ]:
            package = read(build / "release" / f"update-{v}.json")
            info = updates.verify_manifest(package, channel, current)
            assert info["version"] == v
            for kind in ("portable", "setup"):
                updates.validate_binary(
                    build / "release" / updates.artifact(v, kind)[0], info["artifacts"][kind]
                )
    else:
        first, second = lab / "lab1", lab / "lab2"
        assert (
            digest(first / "studio/trust.py")
            == digest(second / "studio/trust.py")
            != digest(REPO / "studio/trust.py")
        )
    assert "not Staging" in (first / "packaging/installer.iss").read_text("utf8")
    target = lab / ("upgrade-" + uuid.uuid4().hex[:8])
    target.mkdir()
    print(target, flush=True)
    result = []
    for kind in ["portable", "setup"] if args.kind == "both" else [args.kind]:
        result.append(run(target / kind, lab / "base203", first, second, kind, stable=stable))
        save(target / "result.json", result)
        print(result[-1], flush=True)
