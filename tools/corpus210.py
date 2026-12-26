"""Assemble an attributed, blinded offline review pack. Never publish source paragraphs or scores by default."""

import argparse
import csv
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path

from defusedxml import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import VERSION, pipeline
from studio.paths import HOME, PRIVATE, digest, fingerprint, read, save
from studio.resources import CATALOG

PAPERS = (
    "32-101-2020",
    "35-479-2023",
    "35-523-2023",
    "35-569-2023",
    "35-679-2023",
    "35-737-2023",
    "35-1125-2023",
    "37-13-2025",
    "37-437-2025",
    "37-829-2025",
)
MODELS = ("hy-7", "hy-3-7")
SEED = 210731
BY = "https://creativecommons.org/licenses/by/4.0/"
DIGITS = "0123456789+-−()"
SUB = "₀₁₂₃₄₅₆₇₈₉₊₋₋₍₎"
SUP = "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁽⁾"


def script(raw, up):
    raw = raw.strip()
    if up and raw == "∘":
        return "°"
    if not raw:
        return ""
    if set(raw) <= set(DIGITS):
        return raw.translate(str.maketrans(DIGITS, SUP if up else SUB))
    return ("^" if up else "_") + "{" + raw + "}"


def plain(node):
    kind = node.tag.rsplit("}", 1)[-1]
    children = [plain(c) for c in node]
    if kind in {"msup", "msub", "msubsup"}:
        if len(children) != (3 if kind == "msubsup" else 2):
            raise ValueError("ambiguous MathML")
        return (
            children[0]
            + script(children[1], kind == "msup")
            + (script(children[2], True) if len(children) == 3 else "")
        )
    value = (node.text or "") + "".join(a + (b.tail or "") for a, b in zip(children, node))
    if kind in ("sub", "sup"):
        return script(value, kind == "sup")
    if kind == "mspace":
        return " "
    if kind not in (
        "p",
        "italic",
        "bold",
        "mi",
        "mn",
        "mo",
        "mrow",
        "mtext",
        "math",
        "inline-formula",
        "named-content",
        "uri",
        "xref",
        "article-title",
    ):
        raise ValueError("unsupported source layout")
    return value


def extract(folder, code):
    name = "ejm-" + code
    url = "https://ejm.copernicus.org/articles/" + code.replace("-", "/") + "/"
    path = folder / (name + ".xml")
    node = ET.fromstring(path.read_bytes())
    article = node.find(".//article-meta")
    doi = article.findtext("article-id[@pub-id-type='doi']")
    assert doi == "10.5194/" + name and b"creativecommons.org/licenses/by/4.0" in ET.tostring(
        article.find("permissions/license")
    )
    people = [
        " ".join(((p.findtext(".//given-names") or "") + " " + (p.findtext(".//surname") or "")).split())
        for p in article.findall("contrib-group/contrib")
        if p.get("contrib-type", "author") == "author"
    ]
    title = article.find("title-group/article-title")
    try:
        text = plain(title)
    except ValueError:
        text = "".join(title.itertext())
    assert people and all(people)
    meta = dict(
        id=name,
        doi=doi,
        url=url,
        pdf=url + name + ".pdf",
        xml=url + name + ".xml",
        license=BY,
        authors=people,
        title=" ".join(text.split()),
        language="en",
        published_pages=[int(article.findtext("fpage")), int(article.findtext("lpage"))],
        xml_sha256=digest(path),
    )
    options = []
    for index, p in enumerate(node.findall(".//body//sec/p"), 1):
        try:
            text = " ".join(plain(p).split())
        except ValueError:
            continue
        if (
            90 <= len(text) <= 1080
            and not re.search(r"\ufffd", text)
            and len(re.findall("[A-Za-z]{3,}", text)) >= 7
        ):
            options.append(dict(doi=doi, paragraph=index, src=text, source_hash=fingerprint(text)))
    if len(options) < 10:
        raise ValueError(f"{code} has only {len(options)} eligible paragraphs")
    meta["eligible"] = len(options)
    picks = random.Random(str(SEED) + code).sample(options, 10)
    return meta, picks


def select(path):
    metadata, examples = [], []
    for article in PAPERS:
        citation, ten = extract(path, article)
        metadata.append(citation)
        examples.extend(ten)
    assert len({row["source_hash"] for row in examples}) == 100
    random.Random(SEED).shuffle(examples)
    return metadata, examples


def run(out, examples, key):
    source_id = fingerprint(examples)
    options = dict(
        engine=key,
        runtime="llama-vulkan",
        strict_offline=True,
        performance="full",
        source="en",
        target="zh",
        genre="学术论文",
        parallel=2,
        auto_fix=True,
    )
    path = out / (key + ".json")
    rows = read(path, [])
    if rows:
        assert all(
            r["set"] == source_id and r["model"] == CATALOG[key].sha and r["source_hash"] == p["source_hash"]
            for r, p in zip(rows, examples)
        )
    if len(rows) == len(examples):
        return rows
    work = [
        dict(id=str(i), page=i // 10, src=p["src"], text="", terms=[], kind="text")
        for i, p in enumerate(examples)
    ]
    start = time.monotonic()
    with pipeline.Engine(options) as engine:
        for b, calls, tokens in pipeline._parallel(engine, work[len(rows) :], options, {}, lambda: False):
            i = len(rows)
            assert b["src"] == examples[i]["src"]
            rows.append(
                dict(
                    model=CATALOG[key].sha,
                    set=source_id,
                    source_hash=examples[i]["source_hash"],
                    text=b.get("pending") or b.get("text") or "",
                    held=bool(b.get("pending")),
                    failed=bool(b.get("error")),
                    reasons=b.get("issues"),
                    calls=calls,
                    tokens=tokens,
                    run_elapsed_s=round(time.monotonic() - start, 3),
                )
            )
            save(path, rows)
            if (i + 1) % 10 == 0:
                print(key, i + 1, rows[-1]["run_elapsed_s"], flush=True)
    return rows


def safe(s):
    value = " ".join(str(s).split())
    return "'" + value if value.startswith(("=", "-", "+", "@")) else value


def package(out, meta, examples):
    from public_workflow import instrument

    outside = instrument()
    data = {key: run(out, examples, key) for key in MODELS}
    assert not outside
    rng = random.SystemRandom()
    by_doc = {m["doi"]: [0] * 5 + [1] * 5 for m in meta}
    for order in by_doc.values():
        rng.shuffle(order)
    review = out / "review"
    review.mkdir(exist_ok=True)
    answer = []
    with (review / "review.tsv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter="\t")
        writer.writerow(
            [
                "编号",
                "DOI",
                "正文段序",
                "英文",
                "候选 A",
                "候选 B",
                *[
                    tag + " " + field
                    for tag in "AB"
                    for field in ("术语", "忠实度", "漏译", "增译", "数值与实体", "严重度", "原词与证据")
                ],
                "优选",
                "校阅人",
            ]
        )
        for i, p in enumerate(examples):
            order = MODELS if by_doc[p["doi"]].pop() else MODELS[::-1]
            answer.append(dict(index=i + 1, A=order[0], B=order[1], source_hash=p["source_hash"]))
            writer.writerow(
                [
                    i + 1,
                    p["doi"],
                    p["paragraph"],
                    safe(p["src"]),
                    *[safe(data[k][i]["text"]) for k in order],
                    *[""] * 16,
                ]
            )
    save(out / "answer-key.json", answer)
    save(review / "attribution.json", meta)
    (review / "使用说明.txt").write_text(
        "10 篇 European Journal of Mineralogy 论文，每篇抽取 10 个英文正文段落。作者、标题、原文链接与许可见 attribution.json，按 DOI 对应。\n"
        "源文件按 CC BY 4.0 授权，见 https://creativecommons.org/licenses/by/4.0/ 。本地整理时统一了空格、上下标和简单 MathML，生成两份候选译文。请以原文核对疑点。\n"
        "段序从 1 开始，对应 JATS 正文 .//body//sec/p，不含图注。每篇两模型作为 A 各出现 5 次。空白为未评，空译文计失败。\n"
        "每项录入错误数。严重度填 无、轻微、重要、关键；列出具体短语和原因。优选写 A、B、相当或均不可用。请先独立评审，再查看单独保存的对照表。\n"
        "本表用于检查模型候选。风险拦截和原文保留不计作已完成的译文。没有真实校阅前不得宣称盲评通过。\n",
        encoding="utf-8-sig",
    )
    summary = dict(
        version=VERSION,
        articles=len(meta),
        segments=len(examples),
        human_reviewed=0,
        seed=SEED,
        source_selection=fingerprint(examples),
        source_unchanged=True,
        network_attempts=len(outside),
        runtime="llama-vulkan",
        parallel=2,
        dictionaries=False,
        models={},
    )
    for key, rows in data.items():
        summary["models"][key] = dict(
            sha=CATALOG[key].sha,
            held=sum(r["held"] for r in rows),
            failed=sum(r["failed"] for r in rows),
            calls=sum(r["calls"] for r in rows),
            flagged=sum(bool(r["reasons"]) for r in rows),
            nonempty=sum(bool(r["text"]) for r in rows),
            reasons=dict(Counter(w for r in rows for w in r["reasons"])),
        )
    save(out / "metrics.json", summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("xml", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--translate", action="store_true")
    parser.add_argument(
        "--allow-load",
        action="store_true",
        help="Permit a sustained local model benchmark on a dedicated machine",
    )
    args = parser.parse_args()
    if args.translate and not args.allow_load:
        parser.error("This run loads translation models. Use --allow-load only on an idle test computer.")
    if (
        not __debug__
        or not PRIVATE
        or not HOME.is_relative_to(Path(__file__).resolve().parents[1] / ".scratch")
    ):
        raise SystemExit("Set PTS_HOME under .scratch and PTS_PRIVATE_BASE to the test model profile")
    args.output.mkdir(parents=True, exist_ok=True)
    meta, examples = select(args.xml)
    save(args.output / "sources.json", meta)
    save(args.output / "selection.json", [{k: v for k, v in e.items() if k != "src"} for e in examples])
    print("Selected", len(examples), flush=True)
    if args.translate:
        package(args.output, meta, examples)
        assert select(args.xml) == (meta, examples)
