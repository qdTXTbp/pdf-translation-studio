"""A fresh disposable workspace. Called before paths or any UI module is loaded."""

import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


def start():
    if os.environ.get("PTS_PRIVATE_BASE"):
        raise ValueError("已经位于临时工作区。")
    from .paths import FROZEN, ROOT

    executable = [sys.executable] if FROZEN else [sys.executable, str(ROOT / "desktop.py")]
    subprocess.Popen(
        [*executable, "--private-session"],
        env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
        creationflags=0x08000000 if os.name == "nt" else 0,
    )


@contextmanager
def session():
    # Only this launcher's own randomly allocated directory is eligible for cleanup.
    if os.environ.get("PTS_PRIVATE_BASE"):
        raise ValueError("不能在临时工作区内再次创建临时窗口。")
    prior = os.environ.get("PTS_HOME")
    base = Path(
        prior or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PDFTranslationStudio" / "v2")
    ).resolve()
    parent = Path(tempfile.gettempdir()).resolve()
    path = Path(tempfile.mkdtemp(prefix="pts-private-", dir=parent))
    ident = path.stat()
    os.environ.update(PTS_HOME=str(path), PTS_PRIVATE_BASE=str(base))
    try:
        yield path
    finally:
        os.environ.pop("PTS_PRIVATE_BASE", None)
        if prior is None:
            os.environ.pop("PTS_HOME", None)
        else:
            os.environ["PTS_HOME"] = prior
        if path.exists():
            if (
                path.resolve() != path
                or path.parent != parent
                or path.is_symlink()
                or path.is_junction()
                or not path.name.startswith("pts-private-")
                or not os.path.samestat(ident, path.stat())
            ):
                raise ValueError("临时目录发生变化，已停止清理。")
            try:
                shutil.rmtree(path)
            except OSError:
                if os.name == "nt":
                    import ctypes

                    ctypes.windll.user32.MessageBoxW(
                        None,
                        "有文件仍在占用，临时资料未全部清理。请关闭占用程序后检查此目录。\n" + str(path),
                        "PDF 翻译工作台",
                        0x30,
                    )
                else:
                    raise
