"""Run the desktop preview with a separate task database and engine directory."""

import os
import sys
from pathlib import Path


def start():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    profile = Path(os.environ.get("PTS_PREVIEW_HOME") or root.parent / "QualityPreview").resolve()
    os.environ["PTS_HOME"] = str(profile)
    os.environ["PTS_QUALITY_PREVIEW"] = "1"
    from desktop import main

    return main()


if __name__ == "__main__":
    raise SystemExit(start())
