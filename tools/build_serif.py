"""Rebuild the OFL paper faces with fontTools 4.69.1 from the pinned local input."""

import argparse
import json
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ASSETS = Path(__file__).resolve().parents[1] / "studio/assets/fonts"


def distinct_glyphs(font):
    """Give Unicode aliases their own IDs, so PDF ToUnicode can round-trip both."""
    order = list(font.getGlyphOrder())
    seen = set()
    for point, glyph in sorted(font.getBestCmap().items()):
        if glyph not in seen:
            seen.add(glyph)
            continue
        alias = f"pts{point:06X}"
        order.append(alias)
        font["glyf"][alias] = deepcopy(font["glyf"][glyph])
        for table in ("hmtx", "vmtx"):
            font[table][alias] = font[table][glyph]
        for table in font["cmap"].tables:
            if table.isUnicode() and table.cmap.get(point) == glyph:
                table.cmap[point] = alias
    font.setGlyphOrder(order)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path, help="NotoSerifSC[wght].ttf matching sources.json")
    ap.add_argument("--output", type=Path, default=ASSETS)
    args = ap.parse_args()
    meta = json.loads((ASSETS / "sources.json").read_text("utf-8"))
    digest = sha256(args.source.read_bytes()).hexdigest()
    args.output.mkdir(parents=True, exist_ok=True)
    for label in ("Book", "Bold"):
        name = f"StudioSerifSC-{label}.ttf"
        entry = meta[name]
        if entry["source_sha256"] != digest:
            raise ValueError("Font input differs from the pinned source")
        font = TTFont(args.source, recalcTimestamp=False)
        target = instantiateVariableFont(font, {"wght": entry["weight"]}, inplace=True, optimize=False)
        overrides = {
            1: "Studio Serif SC",
            2: label,
            3: "StudioSerifSC-2.1.2-" + label,
            4: "Studio Serif SC " + label,
            6: "StudioSerifSC-" + label,
            16: "Studio Serif SC",
            17: label,
            25: "StudioSerifSC",
        }
        for row in target["name"].names:
            if row.nameID in overrides:
                row.string = overrides[row.nameID].encode(row.getEncoding())
        distinct_glyphs(target)
        path = args.output / name
        target.save(path)
        with TTFont(path) as rebuilt:
            mapping = rebuilt.getBestCmap()
            if len(mapping) != len(set(mapping.values())):
                raise ValueError("Ambiguous PDF glyphs")
        entry.update(
            sha256=sha256(path.read_bytes()).hexdigest(),
            bytes=path.stat().st_size,
            modified="Static instance, family renamed to Studio Serif SC, distinct glyph IDs for Unicode aliases. fontTools 4.69.1.",
        )
        print(name, path.stat().st_size, entry["sha256"], flush=True)
    (args.output / "sources.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", "utf-8", newline="\n"
    )


if __name__ == "__main__":
    main()
