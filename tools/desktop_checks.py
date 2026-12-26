"""Offscreen Windows widget walkthrough with a new, synthetic sample, no external service."""

import os
import sys
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabWidget

from studio import pipeline, settings, store, theme, worker
from studio.desktop import Window
from studio.paths import HOME, ROOT, read, save
from studio.study import risk_dialog, study_dialog
from tests.samples import document


def seed_sample():
    pdf = document(HOME / "光学材料研究笔记.pdf")
    opts = dict(
        engine="hy-3-18",
        runtime="llama-vulkan",
        source="en",
        target="zh",
        strict_offline=True,
        parallel=2,
        mode="smart",
        dual="repeat",
        genre="学术论文",
        vocabulary="auto",
    )
    key = store.create(pdf, opts)
    pipeline.JobRun(key, store.start(key, "准备")).run()
    save(HOME / "ui-test.json", dict(uid=key))
    m = store.products(key)[1]
    print("Local model", m["coverage"]["visible"], "/", m["coverage"]["expected"], flush=True)


def walk(target):
    uid = read(HOME / "ui-test.json")["uid"]
    src = store.job(uid)["source"]
    factor = float(os.environ.get("QT_SCALE_FACTOR", 1))
    width, height = {
        1: (1366, 768),
        1.25: (1920, 1080),
        1.5: (2560, 1440),
        2: (3840, 2160),
        2.5: (3840, 2160),
    }[factor]
    config = Path(os.path.relpath(target / "monitors.json"))
    screen = dict(x=0, y=0, logicalDpi=96, logicalBaseDpi=96, dpr=1.0)
    save(
        config,
        dict(
            screens=[
                dict(screen, name="first", width=width, height=height),
                dict(screen, name="second", x=width, width=3840, height=2160),
            ]
        ),
    )
    os.environ["QT_QPA_PLATFORM"] = "offscreen:configfile=" + config.as_posix()
    app = QApplication([])
    from studio.scientific_fonts import NAMES, register_ui

    loaded = register_ui()
    assert all(n in loaded for n in NAMES)
    assert len(app.screens()) == 2
    geometry = app.primaryScreen().availableGeometry()
    assert abs(geometry.width() * factor - width) < 2
    from PySide6.QtGui import QFontDatabase

    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for name in ("msyh.ttc", "msyhbd.ttc", "simsun.ttc", "segoeui.ttf"):
        if (fonts / name).is_file():
            QFontDatabase.addApplicationFont(str(fonts / name))
    assert "Microsoft YaHei UI" in QFontDatabase.families()
    app.setStyle("Fusion")
    theme.apply("light")
    prefs = dict(
        settings.defaults(),
        theme="light",
        motion=False,
        engine="hy-3-18",
        runtime="llama-vulkan",
        strict_offline=True,
        source="en",
        genre="学术论文",
        parallel=2,
    )
    w = Window(prefs)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.resize(min(1370, geometry.width()), min(855, geometry.height() - 38))
    w.show()
    w.notice.hide()
    target.mkdir(parents=True, exist_ok=True)
    captures = {}

    def grab(name, widget=w):
        QTest.qWait(130)
        pix = widget.grab()
        assert pix.save(str(target / (name + ".png")))
        if pix.width() > 1440:
            small = pix.scaledToWidth(1000, Qt.TransformationMode.SmoothTransformation)
            assert small.save(str(target / (name + "-overview.png")))
        captures[name] = [widget.width(), widget.height(), pix.width(), pix.height(), pix.devicePixelRatio()]

    def wait(fn):
        until = time.monotonic() + 35
        while not fn() and time.monotonic() < until:
            QTest.qWait(50)
        assert fn(), "preview not ready"

    def modal(name):
        d = app.activeModalWidget()
        try:
            assert d is not None
            grab(name, d)
            if name == "study":
                tabs = d.findChild(QTabWidget)
                tabs.setCurrentIndex(1)
                grab("structure", d)
                tabs.setCurrentIndex(tabs.count() - 2)
                grab("notebook", d)
                tabs.setCurrentIndex(tabs.count() - 1)
                grab("outline", d)
        finally:
            if d:
                d.accept()

    records = worker.inspect_files([src])
    w.home.records = records
    w.home._display()
    grab("home")
    QTimer.singleShot(1900, lambda: modal("preflight"))
    risk_dialog(w, records[0])
    w.go("history")
    grab("tasks")
    w.review_job(uid)
    r = w.pages["review"]
    r.filter.choose("all")
    r.pick(next(b["id"] for b in r.blocks.values() if "optical materials" in b["src"]))
    r.view.choose("both")
    wait(lambda: r.left.loaded and r.right.loaded)
    grab("review")
    r.left.map_scroll()
    QTimer.singleShot(2900, lambda: modal("study"))
    study_dialog(r)
    r.view.choose("sentences")
    grab("parallel")
    r.view.choose("changes")
    grab("diff")
    w.toggle_theme()
    r.view.choose("both")
    grab("night")
    w.resize(775, 665)
    grab("narrow")
    assert r.center.isVisible() or r.panel.isVisible()
    w.resize(1366, 768)
    w.go("home")
    grab("compact")
    assert w.home.trial.isVisible() and w.home.run.isEnabled()
    assert w.home.document.isVisible() and not w.home.cover.pixmap().isNull()
    w.resize(660, 700)
    grab("compact-home")
    w.resize(1366, 768)
    w.go("settings")
    grab("prefs")
    prefs = w.pages["settings"]
    mode = prefs.options["performance"]
    assert mode.isVisible() and mode.width() > mode.fontMetrics().horizontalAdvance(mode.currentText()) + 52
    assert mode.value() == "quiet" and not prefs.options["parallel"].isVisible()
    grab("resource-settings")
    w.setScreen(app.screens()[1])
    w.go("home")
    w.move(app.screens()[1].availableGeometry().topLeft())
    grab("second")
    assert w.screen() == app.screens()[1]
    w.close()
    app.processEvents()
    save(target / "sizes.json", captures)
    print(captures["review"], flush=True)


if __name__ == "__main__":
    if not HOME.is_relative_to(ROOT / ".scratch") or not os.environ.get("PTS_HOME") or not __debug__:
        raise SystemExit("use an isolated profile under .scratch")
    store.initialize()
    if "--seed" in sys.argv:
        if "--allow-load" not in sys.argv:
            raise SystemExit("Seeding runs a model. Use --allow-load on an idle test machine.")
        seed_sample()
    else:
        walk(HOME / ("widgets-" + os.getenv("QT_SCALE_FACTOR", "1")))
