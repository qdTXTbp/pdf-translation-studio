"""Offline release workstation only. The encrypted signing seed stays outside every build."""

import argparse
import base64
import ctypes
import hashlib
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))


def protect(raw, seal):
    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("ptr", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(raw)
    src = Blob(len(raw), ctypes.cast(buf, ctypes.c_void_p))
    out = Blob()
    lib = ctypes.windll.crypt32
    operation = lib.CryptProtectData if seal else lib.CryptUnprotectData
    if not operation(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):
        raise OSError("签名工作台无法使用当前 Windows 账户保护的密钥。")
    try:
        return ctypes.string_at(out.ptr, out.size)
    finally:
        ctypes.memset(out.ptr, 0, out.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.ptr))


def provision():
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes_raw().hex()
    target = root / "studio/trust.py"
    if target.exists():
        raise ValueError("已有发布信任根。轮换需要单独的过渡版本。")
    vault = Path(os.environ["LOCALAPPDATA"]) / "PDFTranslationStudio" / "release-keys"
    vault.mkdir(parents=True, exist_ok=True)
    keypath = vault / (hashlib.sha256(bytes.fromhex(public)).hexdigest() + ".dpapi")
    with keypath.open("xb") as out:
        out.write(protect(key.private_bytes_raw(), True))
    with target.open("x", encoding="utf8") as out:
        out.write(
            f'"""Pinned release keys. Private material is never bundled."""\n\nKEYS = {{"release-1": "{public}"}}\nREVOKED = frozenset()\n'
        )
    print("Created a protected local signing key. Public fingerprint:", keypath.stem)


def sign(folder, version, tree=False):
    from studio.paths import digest, save
    from studio.trust import KEYS
    from studio.updates import artifact, canonical, verify_manifest

    pub = bytes.fromhex(KEYS["release-1"])
    vault = Path(os.environ["LOCALAPPDATA"]) / "PDFTranslationStudio" / "release-keys"
    keypath = vault / (hashlib.sha256(pub).hexdigest() + ".dpapi")
    key = Ed25519PrivateKey.from_private_bytes(protect(keypath.read_bytes(), False))
    if key.public_key().public_bytes_raw() != pub:
        raise ValueError("签名密钥不匹配。")
    if tree:
        from studio.paths import fingerprint

        files = {
            p.relative_to(folder).as_posix(): digest(p)
            for p in folder.rglob("*")
            if p.is_file() and p.relative_to(folder).parts[0] in ("_internal", "PDFTranslationStudio.exe")
        }
        if "PDFTranslationStudio.exe" not in files or len(files) < 2:
            raise ValueError("缺少构建文件。")
        data = dict(version=version, tree=fingerprint(files), product="PDFTranslationStudio-tree")
        save(
            folder / "release-proof.json",
            dict(key="release-1", signature=base64.b64encode(key.sign(canonical(data))).decode("ascii")),
        )
        return
    artifacts = {}
    for kind in ("setup", "portable"):
        name, url = artifact(version, kind)
        file = folder / name
        artifacts[kind] = dict(url=url, size=file.stat().st_size, sha256=digest(file))
    doc = dict(
        product="PDFTranslationStudio",
        version=version,
        platform="windows-x64",
        schema=2,
        channel="preview" if "-" in version else "stable",
        artifacts=artifacts,
        notes="英中学术论文优先逐页对照，改进本机与在线翻译、跨栏语义、表格和文献题名排版。",
    )
    bundle = dict(
        signed=doc, key="release-1", signature=base64.b64encode(key.sign(canonical(doc))).decode("ascii")
    )
    verify_manifest(bundle, "preview", "0.0.0")
    save(folder / f"update-{version}.json", bundle)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--init", action="store_true")
    parser.add_argument("--version")
    parser.add_argument("--tree", action="store_true")
    parser.add_argument("--folder", type=Path)
    args = parser.parse_args()
    if args.init:
        provision()
    elif args.folder and args.version:
        sign(args.folder, args.version, args.tree)
    else:
        parser.error("--init or --folder and --version required")
