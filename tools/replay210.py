"""Recheck saved public model responses and geometry without loading a model.

Inputs are isolated profiles produced by public_workflow.py, never live tasks.
Reports contain measurements, source IDs and hashes only, not article text.
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import artwork, layout, quality
from studio.paths import digest, read, save
from tools.public_workflow import summary


def fetch(profile, name):
    key = read(profile / (name + ".json"))["uid"]
    with sqlite3.connect((profile / "library.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
        rows = [
            json.loads(r[0]) for r in db.execute("SELECT data FROM blocks WHERE job=? ORDER BY pos", (key,))
        ]
        latest = db.execute("SELECT latest FROM jobs WHERE id=?", (key,)).fetchone()[0]
    db.close()
    job = profile / "jobs" / key
    original = job / "original.pdf"
    before = read(job / "exports" / latest / "manifest.json")
    assert digest(original) == before["source"]
    assert set(b["id"] for b in rows) == set(before["outputs"]["mono"]["locations"])
    if any(b.get("confirmed") for b in rows):
        raise ValueError("Only unedited public regression fixtures may be replayed.")
    return original, dict(read(job / "document.json"), blocks=rows), before


def measure(profile, name, output):
    source, record, original = fetch(profile, name)
    before = original["coverage"]
    held = Counter()
    stats = Counter()
    rec = artwork.for_output(record)
    for old, b in zip(record["blocks"], rec["blocks"], strict=True):
        if artwork.protected(b):
            if not old.get("preserve") and not old.get("skip"):
                stats["old_expected_now_art"] += 1
            continue
        if b.get("preserve") or b.get("error"):
            continue
        raw = b.get("pending") or b.get("text")
        if not raw:
            continue
        if quality.keep(b["src"]):
            stats["possible_literal_still_in_denominator"] += 1
        b.update(text="", issues=[])
        quality.review_result(b, raw, record.get("target", "zh"))
        if b.get("pending"):
            held[b.get("reason", "unresolved")] += 1
            stats["retained" if old.get("pending") else "new_holds"] += 1
        elif old.get("pending"):
            stats["cleared_by_current_rules"] += 1
    folder, report = layout.render(
        source, rec, output / name, 1, mode="smart", dual="repeat", continuation=True
    )
    after = report["coverage"]
    assert digest(source) == original["source"]
    assert before["expected"] == after["expected"] + stats["old_expected_now_art"]
    assert all(digest(folder / spec["file"]) == spec["sha256"] for spec in report["outputs"].values())
    result = summary(rec["blocks"], report)
    assert not result["scientific_diffs_not_flagged"]
    result.update(
        id=name,
        source_sha256=original["source"],
        source_unchanged=True,
        input_pages=len(record["pages"]),
        original_edition={k: before[k] for k in ("expected", "visible", "notes", "low", "gaps")},
        screening=dict(stats),
        protected_art=report["protected_art"],
        overflow_blocks=len(report["overflow_blocks"]),
        held_reasons=dict(held),
        missing_reasons=dict(Counter(d["reason"] for d in after["details"])),
        warnings_by_reason=dict(Counter(w["reason"] for w in report["warnings"])),
        original_denominator_visible=after["visible"],
    )
    return result


def corpus(path):
    keys = read(path / "answer-key.json")
    counts = defaultdict(Counter)
    evidence = defaultdict(Counter)
    docs = set()
    with (path / "review" / "review.tsv").open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, delimiter="\t")
        next(reader)
        for row, key in zip(reader, keys, strict=True):
            assert int(row[0]) == key["index"]
            docs.add(row[1])
            src = row[3].removeprefix("'")
            for ix, side in enumerate("AB", 4):
                model = key[side]
                c = counts[model]
                c["tested"] += 1
                raw = row[ix].removeprefix("'")
                if not raw.strip():
                    c["blank"] += 1
                    continue
                proposal = quality.review_result(dict(src=src, text=""), raw, auto_fix=False)
                c["held"] += int(bool(proposal.get("pending")))
                c["rule_signals"] += int(bool(proposal.get("issues")))
                c["possible_omission_or_join"] += int(any("漏" in x for x in proposal["issues"]))
                c["unchanged"] += int("原样返回" in proposal["issues"])
                diffs = quality.changes(src, raw)
                evidence[model].update(diffs)
                assert not diffs or proposal.get("pending")
    return dict(
        articles=len(docs),
        pairs=len(keys),
        human_reviewed=0,
        models=dict(counts),
        guard_signals=dict(evidence),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("root", type=Path, help="Root of isolated public QA profiles")
    cli.add_argument("output", type=Path)
    cli.add_argument("--only", choices=["research", "public3", "corpus"])
    args = cli.parse_args()

    def offline(event, _args):
        if event in ("socket.connect", "socket.getaddrinfo"):
            raise AssertionError("Network not allowed during saved response replay")

    sys.addaudithook(offline)
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    report = dict(replay_only=True, new_inference_calls=0, network_allowed=False, fixtures=[])
    if not args.only or args.only == "corpus":
        report["corpus"] = corpus(args.root / "corpus")
        save(output / "results.json", report)
    cases = {
        "research": ("ejm-34-95-2022", "ejm-32-545-2020"),
        "public3": ("table", "word", "openoffice", "ejm-34-95-2022", "nist"),
    }
    for label, names in cases.items():
        if args.only and label != args.only:
            continue
        for name in names:
            print("Replaying", label, name, flush=True)
            row = measure(args.root / (label + "-profile"), name, output / label)
            row["profile"] = label
            report["fixtures"].append(row)
            print(row["pdf"]["mono"]["coverage"], row["held"], row["warnings"], flush=True)
            save(output / "results.json", report)


if __name__ == "__main__":
    main()
