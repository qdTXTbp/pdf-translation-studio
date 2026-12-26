"""Packaged OpenType fonts for offline scientific text, on screen and in PDF."""

import hashlib
import json
import re
import unicodedata
from functools import lru_cache
from itertools import groupby

import pymupdf as fitz

from .paths import ROOT

BASE = ROOT / "studio" / "assets" / "fonts"
FILES = ("STIXTwoMath-Regular.ttf", "NotoSansSymbols2-Regular.ttf")
NAMES = ("STIX Two Math", "Noto Sans Symbols 2")
_MATH = re.compile(r"[±µ·¹²³×÷Å\u0300-\u036f\u0370-\u03ff\u2070-\u209f\u2100-\u2bff\U0001d400-\U0001d7ff]")


@lru_cache(2)
def verified(name):
    manifest = json.loads((BASE / "sources.json").read_text("utf8"))
    data = (BASE / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != manifest[name]["sha256"]:
        raise ValueError("内置科学字体校验未通过，请修复安装。")
    return data


@lru_cache(1)
def register_ui():
    # Application fonts live in this Qt instance. Do not install system fonts.
    from PySide6.QtGui import QFontDatabase

    result = []
    if not QFontDatabase.families(QFontDatabase.WritingSystem.SimplifiedChinese):
        # Reuse the packaged CJK face only on a system with no Chinese fonts.
        cjk = QFontDatabase.addApplicationFontFromData(font(-1).buffer)
        result.extend(QFontDatabase.applicationFontFamilies(cjk))
    for name in FILES:
        key = QFontDatabase.addApplicationFontFromData(verified(name))
        if key < 0:
            raise ValueError("无法载入内置科学字体，请重新安装。")
        result.extend(QFontDatabase.applicationFontFamilies(key))
    return result


@lru_cache(3)
def font(i):
    return fitz.Font(fontbuffer=verified(FILES[i])) if i >= 0 else fitz.Font("cjk")


@lru_cache(8192)
def pick(char):
    n = ord(char)
    if n < 128 or 0x3400 <= n <= 0x9FFF:
        return -1
    if _MATH.fullmatch(char) or not font(-1).has_glyph(n):
        for index in range(len(FILES)):
            if font(index).has_glyph(n):
                return index
    return -1


def runs(text):
    if text.isascii():
        yield -1, text
        return
    for index, chars in groupby(text, key=pick):
        yield index, "".join(chars)


def available(char):
    if char.isspace():
        return True
    if (
        char == "\ufffd"
        or unicodedata.category(char) in ("Cn", "Cs", "Co", "Cc")
        or unicodedata.bidirectional(char) in {"R", "AL", "RLE", "RLO", "RLI"}
    ):
        return False
    return bool(font(pick(char)).has_glyph(ord(char), fallback=True))


def _utf16_code(match):
    value = int(match[1], 16)
    if not 0x10000 <= value <= 0x10FFFF:
        raise ValueError("科学字体 Unicode 映射异常。")
    return b"<" + chr(value).encode("utf-16-be").hex().encode("ascii") + b">"


def finish(writer, page, **kwargs):
    """Fix non-BMP ToUnicode destinations in *newly embedded* scientific fonts.

    MuPDF 1.28 can emit <1d465> instead of a UTF-16BE pair for italic x.
    Only touch new Type0 fonts from our own writer. Never patch source fonts.
    """
    doc = page.parent
    begin = doc.xref_length()
    writer.write_text(page, **kwargs)
    for xref in range(begin, doc.xref_length()):
        if doc.xref_get_key(xref, "Subtype")[1] != "/Type0":
            continue
        # The CJK fallback can also embed a secondary symbol font here.
        if doc.xref_get_key(xref, "Encoding")[1] != "/Identity-H":
            continue
        kind, ref = doc.xref_get_key(xref, "ToUnicode")
        if kind != "xref":
            continue
        target = int(ref.split()[0])
        if target < begin:
            continue
        original = doc.xref_stream(target)
        fixed = re.sub(rb"<([0-9a-fA-F]{5,6})>", _utf16_code, original)
        if original != fixed:
            doc.update_stream(target, fixed)
