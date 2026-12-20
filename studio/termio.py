"""Loss-aware glossary interchange. Reading never mutates a library."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from .paths import atomic

FIELDS = ("source", "target", "tgt_lng", "src_lng", "domain", "aliases", "note", "origin")
HEADERS = ("原文", "译文", "目标语言", "源语言", "专业", "同义词", "备注", "来源")
ALIAS = {
    "source": ["源文", "术语", "原词", "源术语", "term", "src", "英文", "en", "english"],
    "target": ["译词", "翻译", "目标词", "中文", "translation", "zh", "chinese", "tgt"],
    "tgt_lng": ["target_language", "target_lang", "目标语", "目标语种", "lang"],
    "src_lng": ["source_language", "source_lang", "源语", "源语种"],
    "domain": ["专业方向", "领域", "subjectfield", "field"],
    "aliases": ["alias", "synonyms", "别名"],
    "note": ["说明", "notes", "comment"],
}
FORMATS = {"csv": "CSV", "xlsx": "Excel", "txt": "文本", "tsv": "TSV", "tbx": "TBX", "json": "JSON"}
LANG = "{http://www.w3.org/XML/1998/namespace}lang"
MAX_ROWS = 150000


def normalize_lang(value):
    v = value.strip().lower().replace("_", "-")
    return {
        "简体中文": "zh",
        "中文": "zh",
        "繁体中文": "zh-TW",
        "英语": "en",
        "英文": "en",
        "zh-cn": "zh",
        "zh-hans": "zh",
        "zh-hant": "zh-TW",
        "zh-tw": "zh-TW",
        "日语": "ja",
        "韩语": "ko",
    }.get(v, v)


def _text(v):
    return " | ".join(map(str, v)) if isinstance(v, list) else "" if v is None else str(v).strip()


def _mapping(header):
    data = [x.strip().lower() for x in header]
    ans = {}
    for field, name in zip(FIELDS, HEADERS):
        labels = [field, name] + ALIAS.get(field, [])
        ans[field] = next((i for i, k in enumerate(data) if k in labels), -1)
    return ans


@dataclass
class Table:
    columns: list
    rows: list
    suggested: dict
    offset: int
    sheets: tuple = ()
    encoding: str = ""

    def entries(self, mapping=None, source="en", target="zh", domain="", origin=""):
        mapping = self.suggested if mapping is None else mapping
        if (
            min(mapping.get(k, -1) for k in ("source", "target")) < 0
            or mapping["source"] == mapping["target"]
        ):
            raise ValueError("请分别指定原文列和译文列。")
        rows = []
        bad = []
        for i, row in enumerate(self.rows, self.offset):
            obj = {}
            for k in FIELDS:
                col = mapping.get(k, -1)
                v = row[col] if 0 <= col < len(row) else ""
                if v.startswith(("'=", "'+", "'-", "'@")):
                    v = v[1:]
                obj[k] = v
            if not obj["source"] or not obj["target"]:
                if any(row):
                    bad.append((i, "原文或译文为空"))
                continue
            if max(len(obj["source"]), len(obj["target"])) > 1000:
                bad.append((i, "单个术语超过 1000 字符"))
                continue
            obj["src_lng"] = normalize_lang(obj["src_lng"] or source)
            obj["tgt_lng"] = normalize_lang(obj["tgt_lng"] or target)
            obj["domain"] = obj["domain"] or domain
            obj["origin"] = obj["origin"] or origin
            rows.append(obj)
        return rows, bad


def _tbx(path, source, target):
    from defusedxml.ElementTree import parse

    xml = parse(path).getroot()

    def tag(e):
        return e.tag.split("}")[-1]

    for concept in xml.iter():
        if tag(concept) not in ("termEntry", "conceptEntry"):
            continue
        langs = {}
        attrs = {"domain": "", "note": "", "origin": ""}
        for node in concept.iter():
            if tag(node) in ("langSet", "langSec"):
                lang = normalize_lang(node.attrib.get(LANG, ""))
                values = [
                    "".join(v.itertext()).strip()
                    for v in node.iter()
                    if tag(v) == "term" and "".join(v.itertext()).strip()
                ]
                langs.setdefault(lang, []).extend(values)
            elif tag(node) == "descrip" and node.get("type") == "subjectField":
                attrs["domain"] = node.text or ""
            elif tag(node) == "note":
                attrs["note"] = node.text or ""
            elif tag(node) == "admin" and node.get("type") == "source":
                attrs["origin"] = node.text or ""
        langs = {k: v for k, v in langs.items() if v}
        if len(langs) < 2:
            continue
        first = (
            next(iter(langs))
            if not source
            else next((k for k in langs if k == source or k.startswith(source + "-")), None)
        )
        if not first:
            continue
        for key, terms in langs.items():
            if key == first or target and key != target and not key.startswith(target + "-"):
                continue
            for term in dict.fromkeys(terms):
                yield [
                    langs[first][0],
                    term,
                    key,
                    first,
                    attrs["domain"],
                    " | ".join(langs[first][1:]),
                    attrs["note"],
                    attrs["origin"],
                ]


def _decode(path, encoding):
    data = path.read_bytes()
    encs = (
        [encoding]
        if encoding and encoding != "auto"
        else (["utf-16"] if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ["utf-8-sig", "gb18030", "big5"])
    )
    for enc in encs:
        try:
            return data.decode(enc), enc
        except UnicodeError:
            continue
    raise ValueError("无法识别文本编码，请手动选择。")


def read_table(path, *, encoding="auto", sep="", sheet=0, header=None, start=1, source="", target=""):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > 64 * 1024**2:
        raise ValueError("文件不存在或超过 64 MB，请拆分导入。")
    ext = path.suffix.lower()[1:]
    sheets = ()
    actual = ""
    if ext in ("csv", "tsv", "txt"):
        text, actual = _decode(path, encoding)
        if not sep:
            sep = (
                "\t"
                if ext == "tsv"
                else ","
                if ext == "csv"
                else max(["\t", ",", "|", ";", "="], key=lambda k: text[:4096].count(k))
            )
        table = list(csv.reader(io.StringIO(text, newline=""), delimiter=sep, strict=True))
    elif ext == "xlsx":
        import openpyxl

        with zipfile.ZipFile(path) as z:
            if sum(v.file_size for v in z.infolist()) > 256 * 1024**2:
                raise ValueError("展开的工作簿过大，请先拆分。")
        book = openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            sheets = tuple(book.sheetnames)
            ws = book[sheets[sheet]]
            if (ws.max_row or 0) > MAX_ROWS + 1 or (ws.max_column or 0) > 512:
                raise ValueError("工作表范围过大，请先选取术语所在区域。")
            table = []
            for row in ws.iter_rows():
                fields = []
                for cell in row:
                    v = cell.value
                    if isinstance(v, int) and re.fullmatch("0{2,}", cell.number_format or ""):
                        v = str(v).zfill(len(cell.number_format))
                    fields.append(_text(v))
                table.append(fields)
        finally:
            book.close()
    elif ext == "json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            if "terms" in data:
                data = data["terms"]
            elif "entries" in data:
                data = data["entries"]
            else:
                data = [{"source": k, "target": v} for k, v in data.items()]
        if not isinstance(data, list) or not all(isinstance(v, dict) for v in data):
            raise ValueError("JSON 应为词条对象数组。")
        keys = list(dict.fromkeys(key for v in data for key in v))
        table = [keys] + [[_text(row.get(k)) for k in keys] for row in data]
        header = True
        start = 1
    elif ext == "tbx":
        table = [list(FIELDS), *_tbx(path, source, target)]
        header = True
        start = 1
    else:
        raise ValueError("仅支持 CSV、XLSX、TXT、TSV、TBX 及 JSON 文件。")
    if len(table) > MAX_ROWS + 1:
        raise ValueError("一次最多导入 15 万条。")
    table = table[start - 1 :]
    if not table:
        raise ValueError("没有可预览的数据。")
    cols = max(map(len, table), default=0)
    if cols > 512:
        raise ValueError("列数超过限制。")
    guess = _mapping(table[0])
    if header is None:
        header = guess["source"] >= 0 and guess["target"] >= 0
    names = table.pop(0) if header else []
    columns = [(names[i] if i < len(names) and names[i] else f"第 {i + 1} 列") for i in range(cols)]
    suggested = _mapping(columns)
    if suggested["source"] == suggested["target"] == -1:
        suggested.update(source=0 if cols else -1, target=1 if cols >= 2 else -1)
    return Table(columns, table, suggested, start + int(header), sheets, actual)


def _write_tbx(rows):
    xml = ET.Element("martif", {"type": "TBX", LANG: "en"})
    header = ET.SubElement(xml, "martifHeader")
    ET.SubElement(
        ET.SubElement(ET.SubElement(header, "fileDesc"), "sourceDesc"), "p"
    ).text = "PDF Translation Studio"
    body = ET.SubElement(ET.SubElement(xml, "text"), "body")
    for i, v in enumerate(rows):
        entry = ET.SubElement(body, "termEntry", id=f"c{i + 1}")
        if v["domain"]:
            ET.SubElement(entry, "descrip", type="subjectField").text = v["domain"]
        if v["note"]:
            ET.SubElement(entry, "note").text = v["note"]
        if v["origin"]:
            ET.SubElement(entry, "admin", type="source").text = v["origin"]
        aliases = [s.strip() for s in re.split(r"\s*\|\s*", v["aliases"]) if s.strip()]
        for lang, terms in (
            (v["src_lng"] or "en", [v["source"]] + aliases),
            (v["tgt_lng"] or "zh", [v["target"]]),
        ):
            section = ET.SubElement(entry, "langSet", {LANG: lang})
            for term in terms:
                ET.SubElement(ET.SubElement(section, "tig"), "term").text = term
    ET.indent(xml)
    return ET.tostring(xml, encoding="utf-8", xml_declaration=True)


def export(path, entries):
    path = Path(path)
    rows = [{k: _text(v.get(k)) for k in FIELDS} for v in entries]
    ext = path.suffix.lower()[1:]
    if ext == "tbx":
        raw = _write_tbx(rows)
    elif ext == "json":
        raw = json.dumps({"version": 2, "terms": rows}, ensure_ascii=False, indent=2).encode()
    elif ext == "xlsx":
        import openpyxl

        book = openpyxl.Workbook(write_only=True)
        sheet = book.create_sheet("术语")
        sheet.append(FIELDS)
        for v in rows:
            cells = [openpyxl.cell.WriteOnlyCell(sheet, value=v[k]) for k in FIELDS]
            for cell in cells:
                cell.data_type = "s"
            sheet.append(cells)
        payload = io.BytesIO()
        book.save(payload)
        raw = payload.getvalue()
    elif ext in ("csv", "txt", "tsv"):
        payload = io.StringIO(newline="")
        writer = csv.writer(payload, delimiter="," if ext == "csv" else "\t")
        writer.writerow(FIELDS)
        for row in rows:
            writer.writerow(["'" + v if v.startswith(("=", "+", "-", "@")) else v for v in row.values()])
        raw = payload.getvalue().encode("utf-8-sig")
    else:
        raise ValueError("未选择支持的导出格式。")
    atomic(path, raw)
