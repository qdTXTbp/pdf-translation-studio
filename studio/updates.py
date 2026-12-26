"""Authenticated Windows update metadata and resumable downloads, separate from model storage."""

import base64
import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import VERSION, trust
from .paths import APP, HOME, digest, read, save

ORIGIN = "https://github.com/qdTXTbp/pdf-translation-studio"
API = "https://api.github.com/repos/qdTXTbp/pdf-translation-studio/releases"
CACHE = HOME / "updates"
STATE = CACHE / "state.json"
PATTERN = re.compile(
    r"(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})(?:-(alpha|beta|rc)\.(0|[1-9]\d{0,5}))?"
)
ALLOWED = {
    "github.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
    "api.github.com",
}


def saved_state():
    try:
        value = read(STATE, {})
        if isinstance(value, dict) and 0 <= float(value.get("checked", 0)) <= time.time() + 86400:
            value["checked"] = float(value.get("checked", 0))
            if isinstance(value.get("status", ""), str):
                return value
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return dict(status="本地更新记录不完整，重新检查即可。")


def version(s):
    m = PATTERN.fullmatch(s)
    if not m:
        raise ValueError("不支持的版本号。")
    return (*map(int, m.groups()[:3]), ("alpha", "beta", "rc", None).index(m[4]), int(m[5] or 0))


def canonical(d):
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode(
        "utf8"
    )


def artifact(v, kind):
    version(v)
    suffix = {"setup": "setup.exe", "portable": "portable.zip"}[kind]
    name = f"PDFTranslationStudio-{v}-win-x64-{suffix}"
    return name, f"{ORIGIN}/releases/download/v{v}/{name}"


def install_kind():
    return "setup" if any(APP.glob("unins*.dat")) else "portable"


def check_proof(proof, v, files):
    from .paths import fingerprint

    try:
        if proof["key"] in trust.REVOKED:
            raise ValueError()
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(trust.KEYS[proof["key"]]))
        data = dict(version=v, tree=fingerprint(files), product="PDFTranslationStudio-tree")
        pub.verify(base64.b64decode(proof["signature"], validate=True), canonical(data))
    except (InvalidSignature, KeyError, ValueError, TypeError, AttributeError) as exc:
        raise ValueError("工作台程序文件或版本签名不符。") from exc


def verify_manifest(bundle, channel="stable", current=VERSION):
    try:
        kid = bundle["key"]
        if kid in trust.REVOKED:
            raise ValueError()
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(trust.KEYS[kid]))
        info = bundle["signed"]
        pub.verify(base64.b64decode(bundle["signature"], validate=True), canonical(info))
        v = info["version"]
        expected = "preview" if "-" in v else "stable"
        if (
            channel not in ("preview", "stable")
            or info["channel"] != expected
            or (channel == "stable" and expected != "stable")
        ):
            raise ValueError()
        if (
            version(v) <= version(current)
            or info["product"] != "PDFTranslationStudio"
            or info["platform"] != "windows-x64"
            or info["schema"] != 2
        ):
            raise ValueError()
        for kind in ("setup", "portable"):
            item = info["artifacts"][kind]
            if (
                item["url"] != artifact(v, kind)[1]
                or type(item["size"]) is not int
                or not 0 < item["size"] <= 2**32
                or not re.fullmatch("[a-f0-9]{64}", item["sha256"])
            ):
                raise ValueError()
        return info
    except (InvalidSignature, KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("更新清单签名、来源、版本、渠道或架构不符合要求，已阻止安装。") from exc


def check_url(request):
    bits = urlsplit(str(request.url))
    if (
        bits.scheme != "https"
        or bits.hostname not in ALLOWED
        or bits.port not in (443, None)
        or bits.username is not None
    ):
        raise ValueError("更新请求离开官方地址，已拒绝。")
    from .engines import offline

    if offline():
        raise ValueError("严格离线已启用，不检查或下载更新。")


def client():
    return httpx.Client(
        timeout=httpx.Timeout(60, connect=12),
        follow_redirects=True,
        max_redirects=5,
        event_hooks={"request": [check_url]},
        trust_env=False,
        headers={"Accept-Encoding": "identity", "User-Agent": "PDFTranslationStudio-updates"},
    )


def fetch_json(http, url, maximum):
    with http.stream("GET", url) as r:
        r.raise_for_status()
        data = bytearray()
        for part in r.iter_bytes(65536):
            data.extend(part)
            if len(data) > maximum:
                raise ValueError("更新清单过大。")
        return json.loads(data)


def discover(http, channel, current=VERSION):
    records = fetch_json(http, API + "?per_page=30", 4 * 1024**2)
    found = []
    if not isinstance(records, list):
        raise ValueError("更新源返回异常。")
    for row in records:
        tag = row.get("tag_name", "")
        if not tag.startswith("v") or not PATTERN.fullmatch(tag[1:]) or row.get("draft"):
            continue
        v = tag[1:]
        if channel == "stable" and ("-" in v or row.get("prerelease")):
            continue
        if version(v) > version(current):
            found.append(v)
    if not found:
        return None
    v = max(found, key=version)
    bundle = fetch_json(http, f"{ORIGIN}/releases/download/v{v}/update-{v}.json", 65536)
    info = verify_manifest(bundle, channel, current)
    if info["version"] != v:
        raise ValueError("发布标签与签名版本不一致。")
    return bundle


def validate_binary(path, item):
    if (
        not path.is_file()
        or path.is_symlink()
        or path.stat().st_size != item["size"]
        or digest(path) != item["sha256"]
    ):
        raise ValueError("更新包长度或 SHA-256 不符，已阻止执行。")


def obtain(bundle, channel, kind, emit, stop, local=None):
    from .downloads import _fetch

    info = verify_manifest(bundle, channel)
    item = info["artifacts"][kind]
    CACHE.mkdir(exist_ok=True, parents=True)
    if CACHE.resolve() != CACHE:
        raise ValueError("更新目录不可为链接。")
    dest = CACHE / artifact(info["version"], kind)[0]
    part = dest.with_suffix(".partial")
    resume = dest.with_suffix(".resume")
    if dest.exists():
        validate_binary(dest, item)
        return dest
    if any(p.is_symlink() or p.resolve() != p for p in (part, resume, dest)):
        raise ValueError("不允许更新文件链接。")
    if shutil.disk_usage(CACHE).free < item["size"] * 2:
        raise ValueError("可用空间不足。")
    if local:
        validate_binary(Path(local), item)
        shutil.copyfile(local, part)
    elif not part.exists() or part.stat().st_size != item["size"]:
        from .engines import offline

        if offline():
            raise ValueError("严格离线禁止下载软件。")
        with client() as http:
            _fetch(http, Payload(item["size"], item["sha256"]), item["url"], part, resume, emit, stop)
    if stop():
        raise InterruptedError()
    try:
        validate_binary(part, item)
    except ValueError:
        part.unlink(missing_ok=True)
        raise
    os.replace(part, dest)
    resume.unlink(missing_ok=True)
    return dest


@dataclass
class Payload:
    size: int
    sha: str


def operation(data, emit, stop):
    from .settings import preferences

    prefs = preferences()
    channel = prefs["channel"]
    state = saved_state()
    kind = install_kind()
    try:
        if prefs["strict_offline"] and not (data.get("manifest") and data.get("local")):
            raise ValueError("严格离线仅允许导入本地签名包。")
        if data.get("manifest"):
            path = Path(data["manifest"])
            if path.stat().st_size > 65536:
                raise ValueError("更新清单过大。")
            bundle = read(path)
        elif data.get("download"):
            bundle = state.get("bundle")
        else:
            state.update(checked=time.time(), channel=channel)
            emit(0, 1, "检查签名更新")
            with client() as http:
                bundle = discover(http, channel)
            if not bundle:
                save(STATE, dict(checked=time.time(), channel=channel, status="当前没有适用更新。"))
                return read(STATE)
        info = verify_manifest(bundle, channel)
        state.update(
            version=info["version"],
            channel=channel,
            bundle=bundle,
            kind=kind,
            status="发现签名版本 " + info["version"],
            ready=False,
        )
        save(STATE, state)
        if info["version"] == prefs.get("skipped_version") and data.get("automatic"):
            state.update(status="本次版本已跳过。")
            save(STATE, state)
            return {}
        if data.get("download") or data.get("local") or prefs["auto_download"]:
            obtain(bundle, channel, kind, emit, stop, data.get("local"))
            state.update(ready=True, status="更新包已校验，待确认重启。")
            save(STATE, state)
        return state
    except InterruptedError:
        state.update(status="已暂停，可继续下载。")
        save(STATE, state)
        raise
    except (httpx.HTTPError, ValueError, OSError) as exc:
        state.update(
            status="更新源暂时不可用，可继续工作。"
            if not isinstance(exc, ValueError)
            else "更新版本或文件未通过验证。"
        )
        save(STATE, state)
        raise ValueError(state["status"]) from exc
