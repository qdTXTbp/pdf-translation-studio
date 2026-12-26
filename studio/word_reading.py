"""Opt-in local reading copy, with an unmodified page facsimile beside the transcript.

Only generated XML and rendered PNGs enter the ZIP. No original PDF attachments,
external relationships, embedded actions, macros, paths or model requests.
"""

import os
import re
import unicodedata
import uuid
import zipfile
from collections import defaultdict
from itertools import groupby
from pathlib import Path
from xml.sax.saxutils import escape

import pymupdf as fitz
from defusedxml.ElementTree import iterparse

from . import library, scientific_fonts, store
from .paths import digest

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
DRAW = "http://schemas.openxmlformats.org/drawingml/2006"
PKG = "http://schemas.openxmlformats.org/package/2006"
MIME = "application/vnd.openxmlformats-officedocument"
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
FORBIDDEN = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
MAX_OUTPUT = 480 * 1024**2
MAX_BODY = 30 * 1024**2


def _rels(rows):
    return (
        XML
        + f'<Relationships xmlns="{PKG}/relationships">'
        + "".join(f'<Relationship Id="{id_}" Type="{R}/{kind}" Target="{path}"/>' for id_, kind, path in rows)
        + "</Relationships>"
    )


def _parts(z, pages):
    defaults = {
        "rels": "application/vnd.openxmlformats-package.relationships+xml",
        "xml": "application/xml",
        "png": "image/png",
        "odttf": MIME + ".obfuscatedFont",
    }
    overrides = {
        "document": "document.main",
        "styles": "styles",
        "fontTable": "fontTable",
        "settings": "settings",
    }
    z.writestr(
        "[Content_Types].xml",
        XML
        + f'<Types xmlns="{PKG}/content-types">'
        + "".join(f'<Default Extension="{ext}" ContentType="{t}"/>' for ext, t in defaults.items())
        + "".join(
            f'<Override PartName="/word/{name}.xml" ContentType="{MIME}.wordprocessingml.{role}+xml"/>'
            for name, role in overrides.items()
        )
        + "</Types>",
    )
    z.writestr("_rels/.rels", _rels([("main", "officeDocument", "word/document.xml")]))
    z.writestr(
        "word/_rels/document.xml.rels",
        _rels(
            [(x, x, x + ".xml") for x in ("styles", "fontTable", "settings")]
            + [(f"pg{i}", "image", f"media/p{i}.png") for i in range(1, pages + 1)]
        ),
    )
    z.writestr(
        "word/settings.xml",
        XML
        + f'<w:settings xmlns:w="{W}"><w:embedTrueTypeFonts/><w:compat><w:compatSetting w:name="compatibilityMode" w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat></w:settings>',
    )
    fonts, links = [], []
    for i, name in enumerate(scientific_fonts.NAMES):
        # ECMA-376 §17.8.1, standard OOXML font packaging. Source files remain unchanged.
        uid = uuid.uuid4()
        data = bytearray(scientific_fonts.verified(scientific_fonts.FILES[i]))
        for n in range(32):
            data[n] ^= uid.bytes[15 - n % 16]
        file = f"fonts/font{i}.odttf"
        z.writestr("word/" + file, data)
        links.append((f"f{i}", "font", file))
        fonts.append(
            f'<w:font w:name="{name}"><w:embedRegular r:id="f{i}" w:fontKey="{{{str(uid).upper()}}}"/></w:font>'
        )
    z.writestr(
        "word/fontTable.xml", XML + f'<w:fonts xmlns:w="{W}" xmlns:r="{R}">' + "".join(fonts) + "</w:fonts>"
    )
    z.writestr("word/_rels/fontTable.xml.rels", _rels(links))
    styles = []
    for ident, label, color, size, bold, keep in [
        ("Normal", "Normal", "312A22", 22, False, False),
        ("Heading1", "heading 1", "743633", 32, True, True),
        ("Source", "Original text", "534B44", 20, False, False),
        ("Meta", "Source reference", "715448", 18, False, True),
        ("Note", "Research note", "6D3335", 22, False, False),
    ]:
        head = ident == "Heading1"
        base = '<w:basedOn w:val="Normal"/>' if ident != "Normal" else ""
        default = ' w:default="1"' if not base else ""
        styles.append(
            f'<w:style w:type="paragraph" w:styleId="{ident}"{default}><w:name w:val="{label}"/>{base}<w:qFormat/><w:pPr>'
            + ("<w:keepNext/>" if keep else "")
            + '<w:widowControl/><w:spacing w:before="45" w:after="110" w:line="312" w:lineRule="auto"/>'
            + ('<w:outlineLvl w:val="0"/>' if head else "")
            + '</w:pPr><w:rPr><w:rFonts w:ascii="Cambria" w:hAnsi="Cambria" w:eastAsia="SimSun" w:cs="Arial"/>'
            + ("<w:b/>" if bold else "")
            + f'<w:color w:val="{color}"/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr></w:style>'
        )
    z.writestr("word/styles.xml", XML + f'<w:styles xmlns:w="{W}">' + "".join(styles) + "</w:styles>")


def _runs(text):
    # Some importers only honour the run's Latin face even on East Asian
    # characters. Specify all four font slots on an explicit CJK or science run.
    for index, chars in scientific_fonts.runs(text):
        if index >= 0:
            yield scientific_fonts.NAMES[index], chars
        elif chars.isascii():
            yield "", chars
        else:
            for eastern, run in groupby(chars, key=lambda ch: unicodedata.east_asian_width(ch) in ("W", "F")):
                yield "SimSun" if eastern else "", "".join(run)


def _p(value, style="Normal", pagebreak=False):
    text = str(value)
    if FORBIDDEN.search(text):
        # Never silently remove undecodable source bytes.
        text = FORBIDDEN.sub(lambda m: f"⟦U+{ord(m[0]):04X}⟧", text)
    direction = next((d for c in text if (d := unicodedata.bidirectional(c)) in ("L", "R", "AL")), "L")
    rtl = direction in ("R", "AL")
    out = [f'<w:p><w:pPr><w:pStyle w:val="{style}"/>']
    if pagebreak:
        out.append("<w:pageBreakBefore/>")
    if rtl:
        out.append("<w:bidi/>")
    out.append("</w:pPr>")
    for face, group in _runs(text.replace("\r\n", "\n").replace("\r", "\n")):
        props = ""
        if face:
            props = f'<w:rFonts w:ascii="{face}" w:hAnsi="{face}" w:eastAsia="{face}" w:cs="{face}"/>'
        if rtl:
            props += "<w:rtl/>"
        content = (
            escape(group)
            .replace("\n", '</w:t><w:br/><w:t xml:space="preserve">')
            .replace("\t", '</w:t><w:tab/><w:t xml:space="preserve">')
        )
        out.append(f'<w:r><w:rPr>{props}</w:rPr><w:t xml:space="preserve">{content}</w:t></w:r>')
    return "".join(out) + "</w:p>"


def _picture(i, w, h):
    # Inline in its own paragraph, below the heading with room for annotations.
    k = min(6.55 / w, 8.82 / h) * 914400
    x, y = round(k * w), round(k * h)
    return (
        f'<w:p><w:pPr><w:spacing w:line="240" w:lineRule="auto"/><w:jc w:val="center"/></w:pPr>'
        f'<w:r><w:drawing><wp:inline><wp:extent cx="{x}" cy="{y}"/>'
        f'<wp:docPr id="{i}" name="PDF {i}" descr="原件第 {i} 页，含原图、表格和公式"/>'
        f'<a:graphic><a:graphicData uri="{DRAW}/picture"><pic:pic><pic:nvPicPr>'
        f'<pic:cNvPr id="{i}" name="p{i}.png"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="pg{i}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{x}" cy="{y}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
        "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"
    )


def _body(job, meta, rows, memo, sizes):
    title, doi, link = meta
    yield (
        XML
        + f'<w:document xmlns:w="{W}" xmlns:r="{R}" xmlns:wp="{DRAW}/wordprocessingDrawing" xmlns:a="{DRAW}/main" xmlns:pic="{DRAW}/picture"><w:body>'
    )
    by_page, notes = defaultdict(list), defaultdict(list)
    for row in rows:
        by_page[row["page"]].append(row)
    for note in memo:
        notes[note["page"] + 1].append(note)
    if any(p < 1 or p > len(sizes) for p in (*by_page, *notes)):
        raise ValueError("摘录与原件页码不一致，已停止导出。")
    yield _p(title, "Heading1")
    yield _p(f"双语阅读版    /    {len(sizes)} 页原件    /    修订 r{job['revision']}", "Note")
    if doi:
        yield _p("DOI    " + doi)
    if link:
        yield _p(link, "Source")
    yield _p(
        "各节先列原页影像，再列可编辑摘录。图表内部保持原文，批注单列。图像可供对照，精确排版和公式以原始 PDF 为准。"
    )
    yield _p(
        "摘录标明原页码、段落编号和状态。待确认的候选未写入译文，保留原文及未译段落不计为翻译成功。", "Source"
    )
    yield _p("原件 SHA-256    " + job["sha"], "Source")
    for i, (w, h) in enumerate(sizes, 1):
        yield _p(f"第 {i} 页    /    原件影像", "Heading1", True)
        yield _picture(i, w, h)
        if by_page[i] or notes[i]:
            yield _p(f"第 {i} 页    /    摘录与笔记", "Heading1", True)
        for row in by_page[i]:
            state = row["status"]
            if state == "保留" and len(row["source"]) < 48:
                yield _p(f"{row['id']}    原文保留    {row['source']}", "Source")
                continue
            yield _p(f"第 {i} 页    {row['id']}    {state}", "Meta")
            yield _p(row["source"], "Source")
            if state == "图表批注":
                yield _p(row["translation"], "Note")
            elif state != "保留" and row["translation"] and row["translation"] != row["source"]:
                yield _p(row["translation"])
        for note in notes[i]:
            yield _p(f"研究笔记    第 {i} 页    {note['bid'] or ''}", "Meta")
            yield _p(note["body"], "Note")
    yield (
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1220" w:right="1120" w:bottom="1220" w:left="1120" w:header="620" w:footer="620" w:gutter="0"/>'
        "</w:sectPr></w:body></w:document>"
    )


def _verify(tmp, count, stop):
    # Read each member to EOF for its CRC and parse the generated XML incrementally.
    with zipfile.ZipFile(tmp) as z:
        if sum(x.filename.endswith(".png") for x in z.infolist()) != count:
            raise ValueError("原页影像数量不匹配。")
        for obj in z.infolist():
            if stop():
                raise InterruptedError()
            with z.open(obj) as f:
                if obj.filename.endswith((".xml", ".rels")):
                    for n, (_, node) in enumerate(iterparse(f, events=("end",))):
                        node.clear()
                        if n % 4096 == 0 and stop():
                            raise InterruptedError()
                else:
                    while f.read(1024**2):
                        if stop():
                            raise InterruptedError()


def export(key, folder, revision, emit=lambda *a: None, stop=lambda: False):
    if stop():
        raise InterruptedError()
    original = store.ensure_original(key, stop)
    job, meta, rows, memo = library.reading_data(key)
    if revision != job["revision"]:
        raise ValueError("译稿已经变更，请重新导出。")
    dest = Path(folder) / f"双语阅读版-r{revision}-{uuid.uuid4().hex[:12]}.docx"
    tmp = dest.with_suffix(".part")
    sizes = []
    stream = tmp.open("xb")
    try:
        with (
            stream,
            fitz.open(original) as pdf,
            zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z,
        ):
            total = len(pdf)
            if not total or pdf.needs_pass:
                raise ValueError("原件无法读取，未生成阅读版。")
            _parts(z, total)
            for i, page in enumerate(pdf, 1):
                if stop():
                    raise InterruptedError()
                emit(i - 1, total + 1, f"正在保存原页影像  {i} / {total}")
                rect = page.rect
                if rect.is_empty or rect.is_infinite:
                    raise ValueError(f"原件第 {i} 页尺寸异常，请改用 PDF。")
                k = min(3.0, 2020 / max(rect.width, rect.height))
                pix = page.get_pixmap(matrix=fitz.Matrix(k, k), alpha=False, colorspace=fitz.csRGB)
                sizes.append((pix.width, pix.height))
                z.writestr(f"word/media/p{i}.png", pix.tobytes("png"), compress_type=zipfile.ZIP_STORED)
                del pix
                if stream.tell() > MAX_OUTPUT:
                    raise ValueError("阅读版过大，请改用 PDF 或 HTML。")
            emit(total, total + 1, "正在写入摘录并校验阅读版")
            with z.open("word/document.xml", "w") as out:
                size = 0
                for part in _body(job, meta, rows, memo, sizes):
                    if stop():
                        raise InterruptedError()
                    size += out.write(part.encode("utf8"))
                    if size > MAX_BODY:
                        raise ValueError("阅读版正文过长，请改用 PDF 或 HTML。")
        if tmp.stat().st_size > MAX_OUTPUT:
            raise ValueError("阅读版过大，请改用 PDF 或 HTML。")
        _verify(tmp, total, stop)
        if digest(original, stop) != job["sha"] or store.job(key)["revision"] != revision:
            raise ValueError("原件或译稿已变更，未发布旧版摘录。")
        if stop():
            raise InterruptedError()
        if dest.exists():
            raise FileExistsError(dest)
        os.rename(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    emit(total + 1, total + 1, "双语阅读版已保存")
    return dest
