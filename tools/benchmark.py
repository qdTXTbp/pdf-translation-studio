"""Deterministic document-structure exercise. Does not contact a translation service."""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf as fitz

from studio.documents import parse
from studio.layout import render
from studio.paths import digest, save
from studio.quality import NUM, accept
from tests.samples import REPEAT, TITLES, document

MODES = [
    ("smart", "repeat"),
    ("strict", "repeat"),
    ("reading", "repeat"),
    ("reading", "paragraph"),
    ("reading", "fixed"),
]


def check(base, genre, variant):
    beg = time.monotonic()
    name = f"{genre}-{variant + 1}"
    src = document(base / (name + ".pdf"), genre, variant, long=genre == "book" and variant == 0)
    sha = digest(src)
    rec = parse(src)
    pages = rec["pages"]
    total = len(pages)
    assert sum(p["ocr"] for p in pages) == int(variant == 1)
    assert sum(bool(b.get("cell")) for b in rec["blocks"]) >= 14
    positions = [b["src"] for b in rec["blocks"]]
    assert positions.index("Left column ends here.") < positions.index("Right column starts here.")
    repeats = 0
    for b in rec["blocks"]:
        if b.get("preserve"):
            continue
        # Deliberately controlled output. This is not evidence of linguistic quality.
        out = "校对正文" + " ".join(s.strip() for s in NUM.findall(b["src"]))
        if b["src"] == REPEAT:
            repeats += 1
            out = "先测样本" if repeats == 1 else "再测样本"
        if b["kind"] == "cell":
            out = "观察项"
        accept(b, out)
    assert repeats == 2
    tail = next(b for b in reversed(rec["blocks"]) if not b["preserve"])
    accept(tail, "终页")
    assertions = 0
    notes = 0
    unexpected = []
    counts = {}
    expected_low = []
    for mode, dual in MODES:
        long_text = "正文跨页，继续核查。" * 290 + "末页终点" if mode == "reading" else "终页"
        accept(tail, long_text)
        folder, m = render(src, rec, base / name, 5, mode, dual)
        counts[mode + "." + dual] = [len(m["outputs"][k]["origins"]) for k in ("mono", "dual")]
        for w in m["warnings"]:
            if "批注" in w["reason"]:
                notes += 1
            elif (
                (mode, dual) == ("reading", "fixed")
                and w["reason"] == "部分正文未显示译文"
                and w.get("output") == "dual"
                and w["page"] == tail["page"]
                and m["outputs"]["dual"]["locations"][tail["id"]][0]["method"] == "note"
            ):
                # This fixture intentionally overflows the final block into a fixed-page annotation.
                expected_low.append(w)
            else:
                unexpected.append([mode, dual, w])
        for key in ("mono", "dual"):
            out = m["outputs"][key]
            assert set(out["origins"]) == set(range(total)) and out["origins"][-1] == total - 1
            assert len(out["locations"]) == len(rec["blocks"])
            assert digest(folder / out["file"]) == out["sha256"]
            with fitz.open(folder / out["file"]) as doc:
                assert len(doc) == len(out["origins"])
                assert len(doc.get_toc()) == len(rec["toc"])
                if mode == "reading" and not (key == "dual" and dual == "fixed"):
                    assert len(doc) > total
                    assert "末页终点" in "".join(doc[-1].get_text().split())
                elif mode == "reading":
                    assert len(doc) == total
                    assert long_text in [a.info["content"] for a in doc[-1].annots()]
                else:
                    assert len(doc) == total
                    assert "终页" in doc[-1].get_text()
                text = "".join(doc[i].get_text() for i, v in enumerate(out["origins"]) if v == 0)
                assert "先测样本" in text and "再测样本" in text
                assert "0.18" in text and "0.31" in text
                if mode != "reading":
                    assert "E = mc²" in text
                    if key == "mono":
                        with fitz.open(src) as start:
                            for clip in [(63, 567, 296, 724), (218, 464, 259, 495), (42, 235, 134, 264)]:
                                assert (
                                    start[0].get_pixmap(clip=fitz.Rect(clip)).samples
                                    == doc[0].get_pixmap(clip=fitz.Rect(clip)).samples
                                )
            assertions += 1
    assert digest(src) == sha
    return dict(
        name=name,
        pages=total,
        blocks=len(positions),
        outputs=assertions,
        expected_notes=notes,
        expected_low=expected_low,
        warnings=unexpected,
        counts=counts,
        elapsed=round(time.monotonic() - beg, 2),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--result", type=Path, default=Path(".scratch/benchmark.json"))
    parser.add_argument("--keep", type=Path)
    parser.add_argument("--genre", choices=list(TITLES))
    args = parser.parse_args()
    data = []
    with tempfile.TemporaryDirectory(prefix="studio-bench-") as td:
        base = args.keep or Path(td)
        base.mkdir(exist_ok=True, parents=True)
        for genre in [args.genre] if args.genre else TITLES:
            for i in range(3):
                try:
                    row = check(base, genre, i)
                    print(
                        row["name"],
                        row["pages"],
                        row["outputs"],
                        len(row["warnings"]),
                        row["elapsed"],
                        flush=True,
                    )
                except Exception as exc:
                    import traceback

                    traceback.print_exc()
                    row = dict(name=f"{genre}-{i + 1}", error=type(exc).__name__)
                data.append(row)
                save(args.result, data)
    if any("error" in row or row["warnings"] for row in data):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
