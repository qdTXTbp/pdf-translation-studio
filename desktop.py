"""Windows entry point. Workers deliberately do not load Qt."""

import multiprocessing
import os
import sys


def main():
    multiprocessing.freeze_support()
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        from studio.worker import main as worker

        return worker(sys.argv[2])
    if os.name == "nt":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PDFTranslationStudio.Desktop.2")
    from studio.desktop import run

    return run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
