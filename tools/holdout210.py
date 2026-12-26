"""Independent automated native-layer checks. Never use private profiles or model calls.

Freeze application code and the order of candidate articles before the first run.
Only --fetch contacts the journal. All other operations are offline.
"""

import argparse
import html
import random
import re
import sys
from pathlib import Path

import httpx
import pymupdf as fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.paths import digest, read, save  # noqa: E402
from tools.source_checks210 import check  # noqa: E402

JOURNAL = "https://ejm.copernicus.org/articles/36/"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"
SEED = 2101226
EXCLUDE = {873}  # Previously downloaded for development.


def prepare(folder):
    index = folder / "index.html"
    if not index.exists():
        resp = httpx.get(JOURNAL, timeout=50)
        resp.raise_for_status()
        index.write_bytes(resp.content)
    data = index.read_text("utf8")
    pages = sorted(set(map(int, re.findall("/articles/36/([0-9]+)/2024/", data))) - EXCLUDE)
    random.Random(SEED).shuffle(pages)
    selection = []
    for p in pages:
        key = f"ejm-36-{p}-2024"
        url = JOURNAL + f"{p}/2024/"
        match = re.search(
            r'class="article-title"[^>]+href="'
            + re.escape(url)
            + r'">(.*?)</a>\s*<div class="authors">(.*?)</div>\s*<div class="citation">Eur. J. Mineral., 36, (\d+)&ndash;(\d+),',
            data,
            re.S,
        )
        if not match:
            continue
        name, authors, start, end = match.groups()
        count = int(end) - int(start) + 1
        avatar = data[max(0, match.start() - 1400) : match.start()]
        if count < 5 or "Creative Commons Attribution 4.0 License" not in avatar:
            continue
        selection.append(
            dict(
                id=key,
                doi="10.5194/" + key,
                url=url,
                pdf=url + key + ".pdf",
                license=LICENSE,
                language="en",
                title=html.unescape(re.sub("<[^>]*>", "", name)),
                authors=html.unescape(authors),
                pages=count,
            )
        )
        if len(selection) == 24:
            break
    if len(selection) < 10:
        raise ValueError("Unexpected journal index or insufficient licensed articles.")
    return dict(seed=SEED, excluded=sorted(EXCLUDE), index=JOURNAL, selection=selection)


def fetch(root, plan):
    result = dict(seed=plan["seed"], index=plan["index"], license=LICENSE, articles=[], unavailable=[])
    with httpx.Client(
        timeout=httpx.Timeout(50, connect=18),
        headers={"User-Agent": "PDFTranslationStudio/2.1 (public QA; PDF only)"},
    ) as web:
        for item in plan["selection"]:
            path = root / (item["id"] + ".pdf")
            try:
                if not path.is_file():
                    res = web.get(item["pdf"])
                    res.raise_for_status()
                    if not res.content.startswith(b"%PDF") or len(res.content) > 80 * 1024**2:
                        raise ValueError("No valid PDF response")
                    path.write_bytes(res.content)
                with fitz.open(path) as pdf:
                    if len(pdf) != item["pages"] or pdf.needs_pass:
                        raise ValueError("Page count or access mismatch")
                result["articles"].append(dict(item, sha256=digest(path)))
                print(item["id"], item["pages"], flush=True)
            except (httpx.HTTPError, ValueError, fitz.FileDataError) as error:
                result["unavailable"].append(dict(id=item["id"], reason=type(error).__name__))
                print(item["id"], type(error).__name__, flush=True)
            save(root / "sources.json", result)
            if len(result["articles"]) == 10:
                break
    if len(result["articles"]) < 10:
        raise ValueError("Insufficient sample size")


def offline(root, manifest):
    def guard(event, _args):
        if event in ("socket.connect", "socket.getaddrinfo"):
            raise AssertionError("Unexpected network request")

    sys.addaudithook(guard)
    output = dict(inference=False, ocr=False, scope="native layer only", human_reviews=0, results={})
    assert len(manifest["articles"]) == len({s["sha256"] for s in manifest["articles"]}) == 10
    for item in manifest["articles"]:
        src = root / (item["id"] + ".pdf")
        assert digest(src) == item["sha256"]
        data = check(src)
        assert data["source"] == item["sha256"] and len(data["pages"]) == item["pages"]
        output["results"][item["id"]] = data
        save(root / "results.json", output)
        print(item["id"], data["totals"], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("folder", type=Path)
    action = cli.add_mutually_exclusive_group()
    action.add_argument("--prepare", action="store_true")
    action.add_argument("--fetch", action="store_true")
    opts = cli.parse_args()
    root = opts.folder.resolve()
    if not root.is_relative_to(ROOT / ".scratch") or not __debug__:
        raise SystemExit("Run in a fresh .scratch directory with assertions enabled")
    root.mkdir(parents=True, exist_ok=True)
    if opts.prepare:
        save(root / "plan.json", prepare(root))
    elif opts.fetch:
        fetch(root, read(root / "plan.json"))
    else:
        offline(root, read(root / "sources.json"))
