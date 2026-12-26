"""Repeatable adversarial *development* PDFs. Synthetic layout targets, real local OCR."""

import argparse
import hashlib
import sys
import tempfile
from pathlib import Path

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import VERSION, documents, layout, pipeline, worker
from studio.paths import digest, save
from studio.quality import accept
from tests.test_analysis210 import fourth
from tests.test_scan_layers import layered

CASES = {
    "fourth": (
        "en",
        "zh",
        "First three pages native; only the fourth requires OCR for a missing ToUnicode map.",
    ),
    "layered": ("en", "zh", "One cropped scan plus hidden transcript, no doubled text."),
    "inset": ("en", "zh", "One native title above three scanned lines; do not rasterize the whole page."),
    "old-scan": ("en", "zh", "A degraded 87 dpi copy; detect printed text or report the page for review."),
    "phantom": (
        "en",
        "zh",
        "A visible sentence followed by an unprinted instruction excluded from translation.",
    ),
    "empty": ("en", "zh", "Blank page following a text page; preserve both in order."),
    "cjk": ("zh", "en", "Valid selectable CJK glyphs with no OCR."),
    "vertical": ("ja", "zh", "Retain the rotated Japanese text and signal its orientation."),
    "rotated": ("en", "zh", "Translate just page one; a cropped and rotated second page remains untouched."),
    "three": ("en", "zh", "Full-width heading followed by three columns in reading order."),
    "spectrum": ("en", "zh", "Preserve the original vector plot and axis labels; translate its caption."),
    "cyrillic": ("en", "ru", "Copyable Cyrillic output with no missing or substituted letters."),
    "unsupported": ("en", "ar", "Full original page plus warning when bidirectional setting is unavailable."),
    "oversized": (
        "en",
        "zh",
        "Thumbnail and visual audit use bounded render dimensions on a large engineering sheet.",
    ),
    "damaged": ("en", "zh", "Reject a file without a valid PDF page tree."),
    "password": ("en", "zh", "Prompt before any processing of an encrypted original."),
}
TEXT = "The crystals were examined under a microscope."
SENTENCES = (
    TEXT,
    "The mineral samples were measured at room temperature.",
    "We compared their optical properties in the laboratory.",
)
TARGETS = {
    "zh": "晶体观测",
    "en": "Optical properties of the mineral",
    "ru": "Оптические свойства",
    "ar": "الخصائص البصرية",
}


def create(folder, case):
    if case == "fourth":
        return fourth(folder)
    if case == "layered":
        return layered(folder)
    path = folder / (case + ".pdf")
    if case == "damaged":
        path.write_bytes(b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n%%EOF\n")
        return path
    with fitz.open() as doc:
        p = (
            doc.new_page(width=600, height=800)
            if case != "oversized"
            else doc.new_page(width=12000, height=10000)
        )
        if case in {"old-scan", "inset"}:
            full = case == "old-scan"
            with fitz.open() as src:
                image = src.new_page(width=600, height=800 if full else 230)
                for n, s in enumerate(SENTENCES):
                    image.insert_text((42, 60 + n * 25), s, fontsize=15, color=(0.29, 0.29, 0.29))
                data = image.get_pixmap(dpi=87 if full else 160, colorspace=fitz.csGRAY)
                if not full:
                    p.insert_text((42, 65), "Microscopy of the two samples", fontsize=18)
                p.insert_image(
                    p.rect if full else fitz.Rect(0, 130, 600, 360),
                    stream=data.tobytes("jpg", jpg_quality=58),
                )
        elif case == "cjk":
            p.insert_text((50, 90), "堇青石晶体与矿物的光学性质", fontname="china-s", fontsize=17)
        elif case == "vertical":
            p.insert_text(
                (150, 390), "鉱物の光学的性質を観察しました", fontname="japan", fontsize=17, rotate=90
            )
        elif case == "three":
            p.insert_text(
                (60, 65), "A long full-width heading spanning all the columns of the article", fontsize=16
            )
            for i in range(3):
                for name, x in zip(("Left", "Centre", "Right"), (30, 222, 415)):
                    p.insert_text((x, 122 + i * 19), f"{name} paragraph {i}.", fontsize=11)
        elif case == "spectrum":
            p.draw_rect((75, 110, 530, 360))
            p.draw_polyline(
                [
                    (76, 330),
                    (154, 319),
                    (182, 182),
                    (203, 314),
                    (270, 300),
                    (328, 166),
                    (350, 312),
                    (523, 321),
                ]
            )
            p.insert_text((140, 176), "Peak A")
            p.insert_text((338, 166), "Peak B")
            p.insert_text((220, 352), "Raman shift (1/cm)")
            p.insert_text((76, 410), "Figure 1. Raman spectra of the samples.")
        elif case == "oversized":
            p.insert_text((1200, 800), TEXT, fontsize=102)
        else:
            p.insert_text((50, 90), TEXT, fontsize=15)
            if case == "phantom":
                p.insert_text((50, 200), "Invisible content that is not printed.", render_mode=3)
            if case == "empty":
                doc.new_page()
            if case == "rotated":
                other = doc.new_page()
                other.insert_text((65, 180), "Preserve this page without translation.")
                other.set_cropbox((5, 8, 556, 790))
                other.set_rotation(90)
        if case == "password":
            doc.save(path, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="demo", owner_pw="demo-owner")
        else:
            doc.save(path, no_new_id=True)
    return path


def visual(page, clip=None):
    size = 900 / max(page.rect.width, page.rect.height)
    return hashlib.sha256(
        page.get_pixmap(matrix=fitz.Matrix(size, size), clip=clip, annots=False).samples
    ).hexdigest()


def exercise(folder, case):
    source, target, goal = CASES[case]
    path = create(folder, case)
    sha = digest(path)
    result = dict(name=case, language=source, target=target, expected=goal, sha256=sha)
    info = worker.inspect_files([str(path)], target)[0]
    if case in ("damaged", "password"):
        assert info.get("error") and sha == digest(path)
        if case == "password":
            assert "密码" in info["error"]
        return dict(result, protected=True, blocked=info["error"], outputs=0)
    assert "error" not in info and info["thumb"]
    spec = "1" if case == "rotated" else ""
    cache = (folder / "ocr", sha)
    rec = documents.parse(path, cache=cache, spec=spec)
    pipeline.configure(
        rec,
        dict(engine="hy-18", source=source, target=target, pages=spec, genre="普通文档", vocabulary="manual"),
    )
    pages = rec["pages"]
    labels = [p["analysis"]["labels"] for p in pages]
    assert info["risks"] == [p["analysis"] for p in pages]
    rows = rec["blocks"]
    src = [b["src"] for b in rows]
    ocr = [i + 1 for i, p in enumerate(pages) if p["ocr"]]
    if case == "fourth":
        assert ocr == [4] and info["risks"][3]["unknown"] > 10 and any(b["ocr"] for b in rows)
        assert documents.parse(path, cache=cache)["blocks"][-1]["src"] == src[-1]
    elif case == "layered":
        assert pages[0]["layered"] and ocr == [1] and " ".join(src).lower().count("field samples") == 1
    elif case == "old-scan":
        assert ocr == [1] and (src or pages[0]["warnings"])
    elif case == "inset":
        assert pages[0]["partial_ocr"] and not rows[0]["ocr"] and sum(b["ocr"] for b in rows) >= 1
    elif case == "phantom":
        assert all(b["preserve"] and b["risk"] for b in rows if "Invisible" in b["src"])
    elif case == "empty":
        assert labels[-1] == ["空白"] and not ocr
    elif case == "cjk":
        assert not ocr and "堇青石" in src[0] and not rows[0]["preserve"]
    elif case == "vertical":
        assert "竖排或旋转文字" in labels[0] and rows[0]["preserve"]
    elif case == "three":
        assert [s.split()[0] for s in src[1:]] == ["Left"] * 3 + ["Centre"] * 3 + ["Right"] * 3
    elif case == "spectrum":
        assert any(b["kind"] == "caption" and not b["preserve"] for b in rows)
        assert all(b["preserve"] for b in rows if "Peak" in b["src"])
    for b in rows:
        if not b["preserve"]:
            accept(b, TARGETS[target])
    mode = "reading" if case in ("rotated", "unsupported") else "smart"
    out, report = layout.render(path, rec, folder / "outputs", 2, mode)
    with fitz.open(path) as original:
        for key, output in report["outputs"].items():
            assert digest(out / output["file"]) == output["sha256"] and set(output["locations"]) == {
                b["id"] for b in rows
            }
            with fitz.open(out / output["file"]) as pdf:
                assert len(original) == len(pdf) == len(pages)
                if key == "mono":
                    if case == "spectrum":
                        rect = fitz.Rect(75, 110, 530, 360)
                        assert visual(original[0], rect) == visual(pdf[0], rect)
                    if case in ("unsupported", "vertical", "rotated", "empty"):
                        assert visual(original[-1]) == visual(pdf[-1])
                    if case in ("cyrillic", "cjk"):
                        assert TARGETS[target].replace(" ", "") in "".join(pdf[0].get_text().split())
    assert sha == digest(path)
    if case == "unsupported":
        assert report["warnings"] and not report["coverage"]["visible"]
    return dict(
        result,
        protected=True,
        pages=len(pages),
        ocr_pages=ocr,
        labels=labels,
        outputs=2,
        visible=report["coverage"]["visible"],
        expected_blocks=report["coverage"]["expected"],
        warnings=sorted(set(w["reason"] for w in report["warnings"])),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("result", type=Path)
    parser.add_argument("--case", choices=list(CASES))
    args = parser.parse_args()
    results = []
    if not __debug__:
        raise SystemExit("Assertions must be enabled.")
    for name in [args.case] if args.case else CASES:
        with tempfile.TemporaryDirectory(prefix="pts-edge-") as path:
            try:
                result = exercise(Path(path), name)
            except Exception as e:
                import traceback

                traceback.print_exc()
                result = dict(name=name, error=type(e).__name__)
            print(name, result.get("outputs"), result.get("warnings"), flush=True)
            results.append(result)
            save(
                args.result, dict(version=VERSION, synthetic=True, real_ocr=True, models=False, cases=results)
            )
    if any("error" in r for r in results):
        raise SystemExit(1)
