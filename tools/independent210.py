"""Native extraction and OCR routing checks on a frozen, new W3C sample list."""

import argparse
import sys
from pathlib import Path

import httpx
import pymupdf as fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio import artwork, documents, worker  # noqa: E402
from studio.paths import digest, read, save  # noqa: E402
from tools.source_checks210 import check  # noqa: E402


def download(row, root):
    path = root / row["filename"]
    link = row["url"]
    assert (
        path.parent == root
        and link.startswith("https://www.w3.org/WAI/WCAG22/working-examples/")
        and link.endswith("/" + path.name)
    )
    if path.exists():
        return path
    r = httpx.get(link, timeout=35)
    r.raise_for_status()
    if not r.content.startswith(b"%PDF"):
        raise ValueError("Unexpected document")
    path.write_bytes(r.content)
    return path


def inspect(path):
    native = check(path)
    result = worker.inspect_files([str(path)])[0]
    assert "error" not in result, str(result.get("error"))
    routing = []
    with fitz.open(path) as pdf:
        assert len(pdf) == result["pages"] == len(native["pages"])
        for page in pdf:
            blocks, meta = documents.extract(page, "auto")
            artwork.tag(blocks, meta)
            assert meta["analysis"] == result["risks"][page.number]
            assert all(b["preserve"] for b in blocks if artwork.protected(b))
            routing.append(
                dict(
                    page=page.number + 1,
                    scan=bool(meta.get("scan")),
                    ocr=bool(meta.get("ocr")),
                    blocks=len(blocks),
                    warnings=len(meta["warnings"]),
                    unlocated=len(meta["unmapped"]),
                    protected_art=sum(artwork.protected(b) for b in blocks),
                    low_confidence=sum(bool(b.get("source_unverified")) for b in blocks),
                    original_only=bool(meta.get("original_only")),
                )
            )
    documents.release_ocr()
    assert digest(path) == native["source"]
    return dict(
        filename=path.name,
        sha256=native["source"],
        pages=len(routing),
        native=native["totals"],
        original_unchanged=True,
        preview_matches=True,
        auto=routing,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("folder", type=Path)
    cli.add_argument("--fetch", action="store_true")
    args = cli.parse_args()
    root = args.folder.resolve()
    if not root.is_relative_to(ROOT / ".scratch") or not __debug__:
        raise SystemExit("Use a fresh .scratch directory with assertions")
    root.mkdir(parents=True, exist_ok=True)
    docs = ROOT / "docs" / "qa210"
    plan = read(docs / "public-extra-plan.json")
    if args.fetch:
        for row in plan["files"]:
            try:
                print(download(row, root).name, flush=True)
            except (httpx.HTTPError, ValueError) as e:
                print(row["filename"], type(e).__name__, flush=True)
        return

    def offline(event, _args):
        if event in ("socket.connect", "socket.getaddrinfo"):
            raise AssertionError("Unexpected network access")

    sys.addaudithook(offline)
    seen = {d["sha"] for d in read(docs / "public.json")}
    seen.update(x["source"] for x in read(docs / "source-210.json").values())
    results = dict(
        model_calls=0,
        network_allowed=False,
        source_revision=plan["code"],
        human_reviews=0,
        checked=[],
        missing=[],
        failed=[],
        duplicates=[],
    )
    for row in plan["files"]:
        path = root / row["filename"]
        if not path.exists():
            results["missing"].append(path.name)
        elif digest(path) in seen:
            results["duplicates"].append(path.name)
        else:
            seen.add(digest(path))
            try:
                case = inspect(path)
                results["checked"].append(case)
                print(path.name, case["pages"], sum(p["ocr"] for p in case["auto"]), flush=True)
            except Exception as exc:
                import traceback

                traceback.print_exc()
                results["failed"].append(dict(filename=path.name, type=type(exc).__name__))
        save(root / "results.json", results)
    if results["failed"] or len(results["checked"]) < 10:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
