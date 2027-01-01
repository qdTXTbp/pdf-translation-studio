"""Windows entry point. Workers deliberately do not load Qt."""

import multiprocessing
import os
import sys


def main():
    multiprocessing.freeze_support()
    if len(sys.argv) == 3 and sys.argv[1] in ("--handoff", "--check-install"):
        from studio.updater import handoff, probe

        return (handoff if sys.argv[1] == "--handoff" else probe)(sys.argv[2])
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        from studio.worker import main as worker

        return worker(sys.argv[2])
    if sys.argv[1:] == ["--private-session"]:
        from studio.private import session

        with session():
            return gui()
    if getattr(sys, "frozen", False) and len(sys.argv) == 1:
        from studio.updater import recover_if_needed

        recovered = recover_if_needed()
        if recovered is not None:
            return recovered
    return gui()


def gui():
    if os.name == "nt":
        import ctypes

        app_id = (
            "PDFTranslationStudio.QualityPreview"
            if os.environ.get("PTS_QUALITY_PREVIEW") == "1"
            else "PDFTranslationStudio.Desktop.2"
        )
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    from studio.desktop import run

    return run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
