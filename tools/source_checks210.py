"""Offline native-layer diagnostics on saved public fixtures. No inference."""

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pymupdf as fitz

from studio import artwork, documents, performance
from studio.analysis import analyze
from studio.paths import digest, save
from tools.replay210 import fetch


def check(src):
    kept = digest(src)
    pages = []
    families = Counter()
    with fitz.open(src) as pdf:
        for p in pdf:
            blocks, meta = documents.extract(p, "off")
            assert meta["analysis"] == analyze(p).public()
            artwork.tag(blocks, meta)
            evidence = meta["analysis"]
            rows = [r for b in blocks for r in b.get("source_rows", [])]
            for row in rows:
                for g in row.get("font_evidence", []):
                    families[g["font"] + "/" + g["glyph"]] += 1
            pages.append(
                dict(
                    page=p.number + 1,
                    blocks=len(blocks),
                    cells=sum(bool(b.get("cell")) for b in blocks),
                    protected_art=sum(artwork.protected(b) for b in blocks),
                    raw_unknown=evidence["unknown"],
                    raw_control_or_pua=evidence["suspect"],
                    font_recovered=evidence.get("font_recovered", 0),
                    tagged_glyphs=sum(len(row.get("font_evidence", [])) for row in rows),
                    scripts=sum(len(row.get("scripts", [])) for row in rows),
                    fragments=sum(len(row.get("fragments", [])) for row in rows),
                    uncertain=sum(bool(b["source_unverified"]) for b in blocks),
                    unlocated=len(meta["unmapped"]),
                    references=sum(b["kind"] == "references" for b in blocks),
                    protected_math=sum(b["kind"] == "formula" and b["preserve"] for b in blocks),
                )
            )
            performance.trim_pdf(fitz, p.number)
    assert digest(src) == kept
    return dict(
        source=kept,
        unchanged=True,
        pages=pages,
        totals={k: sum(p[k] for p in pages) for k in pages[0] if k != "page"},
        verified_names=dict(families),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    results = {}
    for label, names in [
        ("research", ["ejm-34-95-2022", "ejm-32-545-2020"]),
        ("public3", ["nist", "table", "openoffice", "word"]),
    ]:
        for name in names:
            source, _, _ = fetch(args.root / (label + "-profile"), name)
            results[name] = check(source)
            print(name, results[name]["totals"], flush=True)
            save(args.output, results)


if __name__ == "__main__":
    main()
