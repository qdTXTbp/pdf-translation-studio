"""Saved provider keys belong to Windows Credential Manager, scoped to the base URL."""

from __future__ import annotations

import ctypes
import hashlib
import os
from ctypes import wintypes as w
from urllib.parse import urlsplit


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", w.DWORD),
        ("Type", w.DWORD),
        ("TargetName", w.LPWSTR),
        ("Comment", w.LPWSTR),
        ("LastWritten", w.FILETIME),
        ("CredentialBlobSize", w.DWORD),
        ("CredentialBlob", ctypes.c_void_p),
        ("Persist", w.DWORD),
        ("AttributeCount", w.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", w.LPWSTR),
        ("UserName", w.LPWSTR),
    ]


def _target(url):
    ident = hashlib.sha256(url.strip().rstrip("/").encode("utf8")).hexdigest()[:24]
    return f"PDFTranslationStudio/v2/{urlsplit(url).hostname}/{ident}"


def put(url, key):
    if os.environ.get("PTS_PRIVATE_BASE"):
        raise ValueError("临时工作区不读写系统凭据。")
    lib = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    key = key.strip()
    if not key:
        if not lib.CredDeleteW(_target(url), 1, 0) and ctypes.get_last_error() != 1168:
            raise ValueError("无法移除当前账号的凭据。")
        return
    data = key.encode("utf8")
    if len(data) > 2560:
        raise ValueError("密钥长度超出 Windows 凭据限制。")
    buf = ctypes.create_string_buffer(data)
    cred = _Credential(
        Type=1,
        TargetName=_target(url),
        CredentialBlobSize=len(data),
        CredentialBlob=ctypes.cast(buf, ctypes.c_void_p),
        Persist=2,
        UserName="PDF Translation Studio",
    )
    if not lib.CredWriteW(ctypes.byref(cred), 0):
        raise ValueError("Windows 凭据管理器无法保存密钥。")


def get(url):
    if os.environ.get("PTS_PRIVATE_BASE"):
        return ""
    lib = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    p = ctypes.POINTER(_Credential)()
    if not lib.CredReadW(_target(url), 1, 0, ctypes.byref(p)):
        if ctypes.get_last_error() == 1168:
            return ""
        raise ValueError("无法访问 Windows 凭据管理器。")
    try:
        return ctypes.string_at(p.contents.CredentialBlob, p.contents.CredentialBlobSize).decode("utf8")
    finally:
        lib.CredFree(p)
