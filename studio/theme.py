"""The reading room palette. Document pixmaps never inherit application colors."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QPushButton

from .paths import ROOT

ASSETS = ROOT / "studio" / "assets"
LIGHT = dict(
    bg="#F3EFE6",
    paper="#FFFBF3",
    field="#FFFDF8",
    ink="#302823",
    sub="#685C51",
    line="#DFD2C1",
    edge="#A99682",
    brand="#7C3436",
    hot="#68262A",
    on="#FFF9F1",
    select="#F2E2D9",
    gold="#825C25",
    goldbg="#F9EBCB",
    green="#26604C",
    greenbg="#E4EFE5",
    focus="#075F73",
    hover="#F6EDDF",
    shadow="#DED5CA",
    disabled="#897F74",
)
DARK = dict(
    bg="#211E1B",
    paper="#302A26",
    field="#282421",
    ink="#F4E9D7",
    sub="#CABEB0",
    line="#51473E",
    edge="#928377",
    brand="#EFB2A3",
    hot="#F7C3B7",
    on="#351F1B",
    select="#513531",
    gold="#E9C58C",
    goldbg="#4C3A23",
    green="#ABDAC3",
    greenbg="#263F34",
    focus="#8AD8E5",
    hover="#40362F",
    shadow="#1D1915",
    disabled="#A29482",
)
ICONS = {
    "add": "M12 5v14M5 12h14",
    "new": "M6 3h8l5 5v13H5V3h1M14 3v6h5M8 14h8M12 10v8",
    "home": "M3 10l9-7 9 7v10h-6v-7H9v7H3z",
    "jobs": "M3 5h6l2 3h10v12H3zM7 12h10M7 16h6",
    "review": "M2 5q5-2 10 1 5-3 10-1v14q-5-2-10 1-5-3-10-1zM12 6v14M5 10h4M5 13h3M15 11l2 2 3-4",
    "terms": "M4 4h5v16H4zM9 4h5v16H9M15 6l4-1 3 14-4 1zM5 15h3M10 8h3",
    "engine": "M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3",
    "settings": "M3 6h7m4 0h7M3 12h2m4 0h12M3 18h12m4 0h2M14 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0M9 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M19 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
    "upload": "M4 15v5h16v-5M12 15V3m-5 5 5-5 5 5",
    "download": "M4 15v5h16v-5M12 3v12m-5-5 5 5 5-5",
    "folder": "M2 6h7l2 2h10v11H2zM2 11h19",
    "left": "M15 6l-6 6 6 6",
    "right": "M9 6l6 6-6 6",
    "arrow": "M4 12h15m-6-6 6 6-6 6",
    "sun": "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1",
    "moon": "M20 15A9 9 0 0 1 9 3a9 9 0 1 0 11 12z",
    "check": "M4 13l5 5L20 6",
    "close": "M6 6l12 12M18 6 6 18",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6",
    "menu": "M3 6h18M3 12h18M3 18h18",
    "minus": "M5 12h14",
    "undo": "M9 5l-6 6 6 6M3 11h11q7 0 7 8",
    "retry": "M4 10a8 8 0 0 1 14-3l2 3M20 4v6h-6M20 14a8 8 0 0 1-14 3l-2-3M4 20v-6h6",
    "more": "M6 11v2m6-2v2m6-2v2",
    "trash": "M4 6h16m-14 0 1 15h10l1-15M9 6V3h6v3M10 10v7m4-7v7",
    "pause": "M8 5v14M16 5v14",
    "play": "M7 4l13 8-13 8z",
    "external": "M14 3h7v7m0-7L10 14M9 5H4v15h15v-5",
    "up": "M6 14l6-6 6 6",
    "down": "M6 10l6 6 6-6",
    "grid": "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
    "history": "M4 10a8 8 0 1 1 2 8M3 5v5h5M12 8v5l3 2",
    "lock": "M5 10h14v10H5zM8 10V7a4 4 0 0 1 8 0v3M12 14v2",
    "pages": "M4 4h7v16H4zM14 4h6v16h-6z",
    "fit": "M3 9V4h5M16 4h5v5M3 15v5h5M21 15v5h-5M7 12h10",
}
CURRENT = LIGHT.copy()


def icon(name, color=None, size=20):
    if not name:
        return QIcon()
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24"><path d="{ICONS[name]}" stroke="{color or CURRENT["ink"]}" fill="none" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"/></svg>'
    pix = QPixmap(size * 3, size * 3)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    QSvgRenderer(svg.encode()).render(p)
    p.end()
    pix.setDevicePixelRatio(3.0)
    return QIcon(pix)


def style_icon(button):
    if name := button.property("symbol"):
        tone = button.property("tone")
        key = "on" if tone == "primary" else "brand" if button.isChecked() or tone == "link" else "ink"
        button.setIcon(icon(name, CURRENT[key]))
        button.setIconSize(QSize(19, 19))


def polish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def contrast():
    import ctypes
    import os

    if os.name != "nt":
        return False
    values = (ctypes.c_uint32 * 4)(16, 0, 0, 0)
    return bool(
        ctypes.windll.user32.SystemParametersInfoW(0x42, 16, ctypes.byref(values), 0) and values[1] & 1
    )


def is_dark(pref):
    return (
        pref == "dark" or pref == "system" and QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    )


def apply(pref, scale=100):
    app = QApplication.instance()
    colors = DARK if is_dark(pref) else LIGHT
    CURRENT.update(colors)
    if contrast() or pref == "contrast":
        CURRENT.update(
            bg="#000000",
            paper="#000000",
            field="#000000",
            ink="#FFFFFF",
            sub="#F5F5F5",
            brand="#FFE374",
            hot="#FFECB3",
            on="#000000",
            line="#CBCBCB",
            edge="#FFFFFF",
            focus="#4FECFF",
            select="#533F0D",
            hover="#363636",
            gold="#FFE600",
            goldbg="#252000",
            green="#97FFCA",
            greenbg="#183126",
            disabled="#B9B9B9",
        )
    c = CURRENT
    from .scientific_fonts import register_ui

    f = QFont("Microsoft YaHei UI")
    f.setFamilies(["Microsoft YaHei UI", *register_ui()])
    f.setPixelSize(round(14 * scale / 100))
    app.setFont(f)
    pal = QPalette()
    for role, token in (
        ("Window", "bg"),
        ("WindowText", "ink"),
        ("Base", "field"),
        ("AlternateBase", "paper"),
        ("Text", "ink"),
        ("Button", "paper"),
        ("ButtonText", "ink"),
        ("Highlight", "brand"),
        ("HighlightedText", "on"),
        ("PlaceholderText", "sub"),
        ("ToolTipBase", "paper"),
        ("ToolTipText", "ink"),
        ("Link", "brand"),
    ):
        pal.setColor(getattr(QPalette.ColorRole, role), QColor(c[token]))
    app.setPalette(pal)
    css = (ASSETS / "paper.qss").read_text(encoding="utf8")
    for name, value in c.items():
        css = css.replace("@" + name + "@", value)
    for size in (11, 12, 13, 14, 15, 16, 17, 18, 20, 21, 22, 24, 26, 28, 30):
        css = css.replace(f"~{size}~", str(round(size * scale / 100)) + "px")
    css = css.replace(
        "@drop@", (ASSETS / ("drop-night.svg" if c["ink"] != LIGHT["ink"] else "drop.svg")).as_posix()
    )
    app.setStyleSheet(css)
    for w in app.allWidgets():
        if isinstance(w, QPushButton):
            style_icon(w)
