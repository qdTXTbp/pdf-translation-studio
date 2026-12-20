"""Bundle the standalone folder only. Never collect items from the data profile."""

import sys
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
folder = root / "dist" / "PDFTranslationStudio"
out = Path(sys.argv[1])
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=7) as z:
    for p in sorted(folder.rglob("*")):
        if not p.is_file():
            continue
        if p.name.lower() in ("config.json", "settings.json", "library.sqlite3") or p.suffix in (
            ".pdf",
            ".gguf",
            ".argosmodel",
            ".partial",
        ):
            raise SystemExit(f"Unexpected file in standalone build: {p.name}")
        z.write(p, p.relative_to(folder.parent))
with zipfile.ZipFile(out) as z:
    if z.testzip():
        raise SystemExit("Archive CRC check failed")
    assert "PDFTranslationStudio/PDFTranslationStudio.exe" in z.namelist()
