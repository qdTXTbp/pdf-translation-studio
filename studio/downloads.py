"""Only fetch catalogue items. Preserve partial files across cancellations."""

import re
import shutil
import time

import httpx

from .paths import HOME, digest, read, save
from .resources import CATALOG, install, pretty


def _fetch(client, item, url, path, sidecar, emit, stop):
    resume = read(sidecar, {})
    offset = path.stat().st_size if path.is_file() else 0
    if offset and (resume.get("sha") != item.sha or resume.get("size") != item.size):
        path.unlink()
        offset = 0
    headers = {"User-Agent": "PDFTranslationStudio/2.1", "Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
        if resume.get("validator") and resume.get("origin") == url:
            headers["If-Range"] = resume["validator"]
    with client.stream("GET", url, headers=headers) as r:
        if r.status_code == 416:
            path.unlink(missing_ok=True)
            raise ValueError("远端不支持这个断点，已清除失效分片。")
        r.raise_for_status()
        if r.url.scheme != "https":
            raise ValueError("下载源未使用 HTTPS。")
        if r.status_code == 206:
            part = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", r.headers.get("content-range", ""))
            if (
                not part
                or int(part[1]) != offset
                or int(part[2]) != item.size - 1
                or int(part[3]) != item.size
            ):
                raise ValueError("服务器返回的起点或文件长度不匹配。")
        elif r.status_code == 200:
            offset = 0
        else:
            raise ValueError("下载服务未返回文件。")
        validator = r.headers.get("etag") or r.headers.get("last-modified")
        if (
            offset
            and resume.get("origin") == url
            and resume.get("validator")
            and resume["validator"] != validator
        ):
            path.unlink(missing_ok=True)
            raise ValueError("远端文件版本变化，重新获取。")
        declared = r.headers.get("content-length")
        if declared and int(declared) + offset > item.size:
            raise ValueError("下载长度超出预期。")
        save(sidecar, dict(sha=item.sha, size=item.size, validator=validator, origin=url))
        start = time.monotonic()
        end = offset
        with path.open("ab" if offset else "wb") as f:
            for part in r.iter_bytes(128 * 1024):
                if stop():
                    raise InterruptedError()
                end += len(part)
                if end > item.size:
                    raise ValueError("下载大小异常。")
                f.write(part)
                speed = (end - offset) / max(0.1, time.monotonic() - start)
                emit(end, item.size, f"{pretty(end)} / {pretty(item.size)}    {pretty(speed)}/s")
        if end != item.size:
            raise ValueError("下载中断。")


def download(key, emit=lambda *a: None, stop=lambda: False, mirror=False, client=None):
    from .engines import offline

    if offline():
        raise ValueError("严格离线禁止下载资源。")
    item = CATALOG[key]
    folder = HOME / "cache"
    partial = folder / (key + ".partial")
    sidecar = folder / (key + ".resume")
    if shutil.disk_usage(folder).free < item.size * 2.15:
        raise ValueError("磁盘空间不足，需要保留安装和校验空间。")
    created = client is None
    if created:
        client = httpx.Client(timeout=httpx.Timeout(65, connect=12), follow_redirects=True)
    try:
        urls = item.urls[::-1] if mirror else item.urls[:1]
        last = ""
        for attempt in range(3):
            if stop():
                raise InterruptedError()
            url = urls[attempt % len(urls)]
            if partial.exists() and partial.stat().st_size >= item.size:
                if partial.stat().st_size == item.size and digest(partial) == item.sha:
                    break
                partial.unlink()
            try:
                emit(0, item.size, "连接下载源")
                _fetch(client, item, url, partial, sidecar, emit, stop)
                if digest(partial) != item.sha:
                    partial.unlink()
                    raise ValueError("下载内容校验失败。")
                break
            except httpx.HTTPStatusError as e:
                last = "HTTP " + str(e.response.status_code)
            except httpx.HTTPError:
                last = "连接超时或已断开"
            except ValueError as e:
                last = str(e)
            emit(0, item.size, "正在重试 · " + last)
        else:
            raise ValueError(f"下载未完成，{last}。可继续下载，或手动选择官方安装文件。")
        directory = install(key, partial, emit, stop)
        partial.unlink(missing_ok=True)
        sidecar.unlink(missing_ok=True)
        return directory
    finally:
        if created:
            client.close()
