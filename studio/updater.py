"""Two-phase Windows hand-off. Only verified release artifacts may enter a staging tree."""

import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from . import VERSION, settings, store, updates
from .paths import APP, FROZEN, HOME, digest, read, save

EXE = "PDFTranslationStudio.exe"
BUNDLE = "PDFTranslationStudio"
SLOTS = ("_internal", EXE, "release-proof.json")
RECEIPT = updates.CACHE / "transaction.json"


def clean(p):
    p = Path(p)
    if not p.is_absolute() or p.resolve() != p or p.is_symlink() or p.is_junction():
        raise ValueError("程序和更新目录不能是链接。")
    return p


def unpack(path, dest):
    dest.mkdir()
    with zipfile.ZipFile(path) as z:
        size = sum(i.file_size for i in z.infolist())
        if size > 4 * 1024**3 or size > shutil.disk_usage(dest).free:
            raise ValueError("暂存空间不足或解压体积异常。")
        for member in z.infolist():
            if member.is_dir():
                continue
            name = PurePosixPath(member.filename)
            if (
                len(name.parts) < 2
                or name.parts[0] != BUNDLE
                or name.parts[1] not in SLOTS
                or ".." in name.parts
                or any(x in member.filename for x in ("\\", ":"))
            ):
                raise ValueError("便携包路径异常。")
            path_out = dest.joinpath(*name.parts[1:])
            if not path_out.resolve().is_relative_to(dest.resolve()) or path_out.is_reserved():
                raise ValueError("更新文件超出暂存目录。")
            path_out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(member) as src, path_out.open("xb") as out:
                shutil.copyfileobj(src, out)
    if not (dest / EXE).is_file() or not (dest / "_internal").is_dir():
        raise ValueError("便携包缺少组件。")


def private_folder(root):
    if not re.fullmatch(r"\.pts-update-[a-f0-9]{32}", root.name):
        raise ValueError("更新事务编号不正确。")
    target = updates.CACHE / "backups" / root.name
    clean(target)
    return target


def snapshot(root):
    root.mkdir()
    with store.db() as src:
        if src.execute("PRAGMA user_version").fetchone()[0] != 2:
            raise ValueError("工作库版本不兼容。")
        if any(r[0] in store.BUSY | {"排队"} for r in src.execute("SELECT state FROM jobs")):
            raise ValueError("任务未停止，暂不切换程序。")
        db = sqlite3.connect(root / "library.sqlite3")
        try:
            src.backup(db)
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("备份损坏。")
        finally:
            db.close()
    if settings.FILE.exists():
        shutil.copy2(clean(settings.FILE), root / "settings.json")
    for file in (HOME / "vocab").rglob("*.json"):
        dst = root / file.relative_to(HOME)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(clean(file), dst)
    for path in (HOME / "jobs").glob("*/document.json"):
        dst = root / path.relative_to(HOME)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(clean(path), dst)
    save(
        root / "backups.json",
        {p.relative_to(root).as_posix(): digest(p) for p in root.rglob("*") if p.is_file()},
    )


def tree(root):
    clean(root)
    files = {}
    for name in SLOTS:
        path = clean(root / name)
        if not path.exists():
            raise ValueError("工作台程序不完整。")
        for p in [path] if path.is_file() else path.rglob("*"):
            clean(p)
            if p.is_file():
                files[p.relative_to(root).as_posix()] = digest(p)
    return files


def authenticate(root, v):
    from .updates import check_proof

    proof = read(clean(root / "release-proof.json"))
    files = tree(root)
    files.pop("release-proof.json")
    check_proof(proof, v, files)


def prepared():
    state = updates.saved_state()
    kind = updates.install_kind()
    info = updates.verify_manifest(state.get("bundle"), settings.preferences()["channel"])
    path = updates.CACHE / updates.artifact(info["version"], kind)[0]
    updates.validate_binary(clean(path), info["artifacts"][kind])
    return path, kind, state["bundle"]


def launch(rollback=False):
    if not FROZEN or os.name != "nt":
        raise ValueError("请在 Windows 打包版中执行升级或回退。")
    clean(APP)
    if APP == APP.parent or HOME.is_relative_to(APP) or APP.is_relative_to(HOME):
        raise ValueError("程序和资料目录需要相互独立。")
    if not Path(sys.executable).samefile(APP / EXE):
        raise ValueError("当前运行程序不匹配。")
    authenticate(APP, VERSION)
    prior = read(RECEIPT, {})
    if rollback:
        if (
            prior.get("phase") != "healthy"
            or prior.get("target") != str(APP)
            or prior.get("version") != VERSION
        ):
            raise ValueError("当前程序没有兼容的回退点。")
    path, kind, bundle = prepared() if not rollback else (None, "rollback", None)
    amount = (
        store.DB.stat().st_size
        + sum(p.stat().st_size for p in (HOME / "jobs").glob("*/document.json"))
        + sum(p.stat().st_size for p in (HOME / "vocab").rglob("*.json"))
    )
    if shutil.disk_usage(HOME).free < amount * 3 + 128 * 1024**2:
        raise ValueError("资料盘空间不足，无法为工作库建立一致备份。")
    if shutil.disk_usage(APP.parent).free < 3 * 1024**3:
        raise ValueError("切换版本需预留 3 GB 暂存空间。")
    token = uuid.uuid4().hex
    root = APP.parent / (".pts-update-" + token)
    root.mkdir()
    internal = root / "runner"
    internal.mkdir()
    for n in SLOTS:
        src = clean(APP / n)
        if src.is_dir():
            shutil.copytree(src, internal / n, symlinks=True)
        else:
            shutil.copy2(src, internal / n)
    if tree(APP) != tree(internal):
        raise ValueError("独立更新程序复制校验失败。")
    request = dict(
        app=APP.name,
        version=VERSION,
        kind=kind,
        token=token,
        bundle=bundle,
        prior=prior.get("token"),
        pid=os.getpid(),
    )
    if path:
        package = root / path.name
        shutil.copyfile(path, package)
        updates.validate_binary(package, bundle["signed"]["artifacts"][kind])
    save(root / "request.json", request)
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen(
        [str(internal / EXE), "--handoff", token], env=env, cwd=internal, creationflags=0x08000000
    )


def switch(app, stage, root, log, probe):
    previous = root / "previous"
    previous.mkdir()
    log.update(phase="switching", previous=tree(app), next=tree(stage))
    save(RECEIPT, log)
    try:
        for name in SLOTS:
            (app / name).rename(previous / name)
            (stage / name).rename(app / name)
        if tree(app) != log["next"] or not probe(app):
            raise ValueError("首次健康检查未通过。")
        log["phase"] = "healthy"
        save(RECEIPT, log)
    except BaseException:
        restore(app, root, log)
        raise


def restore(app, root, log):
    failed = root / "failed"
    failed.mkdir(exist_ok=True)
    for name in reversed(SLOTS):
        old = root / "previous" / name
        if old.exists():
            if (app / name).exists():
                (app / name).rename(failed / name)
            old.rename(app / name)
    if tree(app) != log["previous"]:
        raise ValueError("旧程序校验异常，已停止自动重启。")
    log["phase"] = "restored"
    save(RECEIPT, log)


def health(app, root, version):
    # Only the disposable database clone is ever opened by the candidate before commit.
    vault = private_folder(root)
    probe = vault / "probe"
    if not probe.exists():
        shutil.copytree(vault / "backup", probe)
    env = dict(
        os.environ, PTS_HOME=str(probe), PYINSTALLER_RESET_ENVIRONMENT="1", QT_QPA_PLATFORM="offscreen"
    )
    result = subprocess.run(
        [str(app / EXE), "--check-install", version], env=env, cwd=app, timeout=120, creationflags=0x08000000
    )
    return result.returncode == 0 and read(probe / "health.json", {}).get("version") == version


def wait_for_parent(pid):
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if handle:
        try:
            if kernel.WaitForSingleObject(wintypes.HANDLE(handle), 15000) != 0:
                raise ValueError("工作台尚未退出，未执行切换。")
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))


def recover_if_needed():
    """A double click on the signed rescue copy may only restore its own interrupted switch."""
    if not FROZEN or APP.name != "runner" or not re.fullmatch(r"\.pts-update-[a-f0-9]{32}", APP.parent.name):
        return None
    token = APP.parent.name.removeprefix(".pts-update-")
    prior = read(RECEIPT, {})
    if prior.get("phase") != "switching" or prior.get("token") != token:
        return 2
    return handoff(token)


def handoff(token):
    from PySide6.QtCore import QLockFile

    if (
        not FROZEN
        or not re.fullmatch("[a-f0-9]{32}", token)
        or APP.name != "runner"
        or APP.parent.name != ".pts-update-" + token
    ):
        return 2
    root = clean(APP.parent)
    req = read(root / "request.json")
    if (
        not req
        or req["token"] != token
        or req["version"] != VERSION
        or not req["app"]
        or any(t in req["app"] for t in ("\\", "/", ":"))
        or req["app"] in (".", "..")
    ):
        return 2
    app = clean(root.parent / req["app"])
    if app in (APP, root) or app.is_relative_to(HOME) or HOME.is_relative_to(app):
        return 2
    lock = QLockFile(str(HOME / "studio.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(45000):
        return 3
    ok = False
    restart = False
    try:
        authenticate(APP, VERSION)
        prior = read(RECEIPT, {})
        if prior.get("phase") == "switching" and prior.get("token") != token:
            raise ValueError("存在尚未恢复的更新事务。")
        if (
            prior.get("token") == token
            and prior.get("phase") == "switching"
            and prior.get("target") == str(app)
        ):
            restore(app, root, prior)
            authenticate(app, VERSION)
            restart = True
            save(updates.STATE, dict(status="已恢复中断前的旧版程序。", checked=time.time()))
        else:
            vault = private_folder(root)
            if vault.exists() or tree(app) != tree(APP):
                raise ValueError("程序目录已变化。")
            restart = True
            # The desktop releases its profile lock shortly before Windows unmaps the executable.
            # Wait for that process only, and never terminate it.
            if os.name == "nt" and req.get("pid") and int(req["pid"]) != os.getpid():
                wait_for_parent(int(req["pid"]))
            vault.mkdir(parents=True)
            snapshot(vault / "backup")
            kind = req["kind"]
            stage = root / "stage"
            if kind == "rollback":
                if (
                    prior.get("phase") != "healthy"
                    or prior.get("target") != str(app)
                    or prior["version"] != VERSION
                    or prior["token"] != req["prior"]
                    or not re.fullmatch("[a-f0-9]{32}", prior["token"])
                ):
                    raise ValueError("回退点与当前工作台不匹配。")
                source = clean(root.parent / (".pts-update-" + prior["token"]) / "previous")
                if tree(source) != prior["previous"]:
                    raise ValueError("上版程序校验失败。")
                version = prior["old_version"]
                shutil.copytree(source, stage)
            else:
                info = updates.verify_manifest(req["bundle"], settings.preferences()["channel"])
                version = info["version"]
                file = clean(root / updates.artifact(version, kind)[0])
                updates.validate_binary(file, info["artifacts"][kind])
                if kind == "portable":
                    unpack(file, stage)
                else:
                    subprocess.run(
                        [
                            str(file),
                            "/VERYSILENT",
                            "/SUPPRESSMSGBOXES",
                            "/NORESTART",
                            "/NOICONS",
                            "/PTSSTAGE=1",
                            "/DIR=" + str(stage),
                        ],
                        cwd=root,
                        timeout=300,
                        check=True,
                        creationflags=0x08000000,
                    )
            authenticate(stage, version)
            if not health(stage, root, version):
                raise ValueError("预检未通过。")
            (vault / "probe" / "health.json").unlink(missing_ok=True)
            log = dict(
                token=token,
                target=str(app),
                version=version,
                old_version=VERSION,
                kind=kind,
                time=time.time(),
            )
            switch(app, stage, root, log, lambda dest: health(dest, root, version))
            ok = True
            save(updates.STATE, dict(status="版本切换已完成。", checked=time.time()))
    except BaseException as exc:
        save(root / "failure.json", dict(type=type(exc).__name__))
        if read(RECEIPT, {}).get("phase") == "switching":
            restart = False
        save(updates.STATE, dict(status="升级已中止，请检查工作区和上版程序。", checked=time.time()))
    finally:
        lock.unlock()
    if restart:
        authenticate(app, version if ok else VERSION)
        subprocess.Popen(
            [str(app / EXE), "--history"], env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"), cwd=app
        )
    return 0 if ok else 1


def probe(version):
    if (
        version != VERSION
        or HOME.name != "probe"
        or not re.fullmatch(r"\.pts-update-[a-f0-9]{32}", HOME.parent.name)
    ):
        return 1
    from PySide6.QtWidgets import QApplication

    from . import theme
    from .desktop import Window

    app = QApplication([])
    store.initialize()
    with store.db() as c:
        if c.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            return 1
    prefs = settings.preferences()
    theme.apply(prefs["theme"], prefs["scale"])
    window = Window(prefs)
    window.go("history")
    app.processEvents()
    save(HOME / "health.json", dict(version=VERSION))
    return 0
