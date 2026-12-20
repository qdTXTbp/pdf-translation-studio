"""Original reproducible fixtures, independent of customer documents."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pymupdf as fitz
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

WIDTH, H = A4
REPEAT = "The sample was measured under identical conditions."
TITLES = {
    "paper": "Research note on optical materials",
    "book": "Chapter 1   |   The printed page",
    "manual": "User manual for the optical reader",
    "patent": "A display frame with an adjustable cover",
    "standard": "ISO example   /   Inspection of printed sheets",
    "general": "Quarterly review and planning notes",
}
SECTIONS = {
    "paper": ("Abstract", "Optical transmittance was recorded for two samples."),
    "book": ("Table of contents", "The printed book has a long and varied history."),
    "manual": ("Safety instructions", "Check the status indicator before reading the display."),
    "patent": ("Claims", "An adjustable frame comprising a base and a cover."),
    "standard": ("Normative references", "Each test report shall include the date of inspection."),
    "general": ("Summary", "The regional team reviewed the proposed schedule."),
}


def _line(c, x, y, s, size=10, font="Helvetica", color="#242125"):
    c.setFont(font, size)
    c.setFillColor(HexColor(color))
    c.drawString(x, H - y, s)


def _top(c, title, i):
    _line(c, 45, 40, "FIELD NOTES    /    SAMPLE FOR LAYOUT TESTING", 8, "Helvetica-Bold", "#806045")
    _line(c, 509, 40, str(i).zfill(2), 9, "Helvetica", "#806045")
    c.setStrokeColor(HexColor("#ceb99e"))
    c.setLineWidth(0.6)
    c.line(45, H - 54, 547, H - 54)
    _line(c, 45, 89, title, 19, "Times-Bold")
    c.bookmarkPage("p" + str(i))
    c.addOutlineEntry(title, "p" + str(i))


def _table(c, y=347):
    xs = [45, 212, 368, 547]
    rows = [y, y + 33, y + 64, y + 102, y + 140, y + 178]
    c.setFillColor(HexColor("#EDF1EF"))
    c.rect(45, H - rows[1], 502, 33, stroke=0, fill=1)
    c.setLineWidth(0.65)
    c.setStrokeColor(HexColor("#56645f"))
    for yy in rows:
        c.line(xs[0], H - yy, xs[-1], H - yy)
    for i, x in enumerate(xs):
        c.line(x, H - (rows[1] if i == 2 else rows[0]), x, H - rows[-1])
    _line(c, 55, y + 21, "Specimen", 11, "Helvetica-Bold")
    _line(c, 223, y + 21, "Measurement results", 11, "Helvetica-Bold")
    _line(c, 55, y + 53, "Group")
    _line(c, 223, y + 53, "Thickness (mm)")
    _line(c, 380, y + 53, "Observation")
    for i, (s, v, t) in enumerate(
        (
            ("Sample A", "0.18", "Smooth"),
            ("Sample B", "0.25", "No visible cracks"),
            ("Sample C", "0.31", "Uniform"),
        )
    ):
        for x, string in [(55, s), (223, v), (380, t)]:
            _line(c, x, y + 87 + 38 * i, string)


def _figure(c):
    c.setStrokeColor(HexColor("#273D50"))
    c.setLineWidth(1.0)
    c.line(63, H - 574, 63, H - 700)
    c.line(63, H - 700, 288, H - 700)
    for i, v in enumerate([35, 65, 99, 55, 112, 86]):
        c.setFillColor(HexColor("#50766D" if i % 2 == 0 else "#B77952"))
        c.rect(77 + 32 * i, H - 700, 21, v, fill=1, stroke=0)
        _line(c, 80 + 32 * i, 715, str(i + 1), 8)
    _line(c, 77, 576, "Intensity", 9)
    _line(c, 310, 600, "The chart shows the recorded signal.", 11)
    _line(c, 310, 622, "The controls are shown in green.", 11)
    _line(c, 65, 743, "Figure 1. Measurement results by group.", 10, "Times-Italic")


def _paper(c, genre):
    _top(c, TITLES[genre], 1)
    heading, opening = SECTIONS[genre]
    _line(c, 45, 127, heading, 13, "Helvetica-Bold")
    _line(c, 45, 149, opening, 9.2)
    for yy in (176, 199):
        _line(c, 45, yy, REPEAT, 9.2)
    _line(c, 45, 227, "The first reading was 0.25 mm at 25 °C.", 9.5)
    _line(c, 45, 251, "E = mc²", 12, "Times-Italic")
    _line(c, 45, 276, "Left column ends here.")
    _line(c, 311, 127, "Results", 13, "Helvetica-Bold")
    _line(c, 311, 149, "Right column starts here.")
    _line(c, 311, 176, "The model uses a control group.")
    _line(c, 311, 201, "No changes were made to the reference.")
    _line(c, 311, 226, "A comparison is shown in Table 2.")
    _line(c, 311, 255, "Data are available in the appendix.")
    c.linkRect("Appendix", "p2", (310, H - 260, 498, H - 243), relative=0, thickness=0)
    _line(c, 45, 328, "Table 2. Sample thickness", 12, "Helvetica-Bold")
    _table(c)
    _figure(c)
    _line(c, 45, 798, "1. Footnote with a reference to the original source.", 8)
    c.showPage()


def _scan(c):
    temp = BytesIO()
    page = canvas.Canvas(temp, pagesize=A4)
    _line(page, 55, 95, "Scanned page", 25, "Helvetica-Bold")
    _line(page, 55, 182, "The sample was collected in May.", 17)
    _line(page, 55, 232, "The total length is 125 mm.", 17)
    _line(page, 55, 282, "The page contains three lines.", 17)
    page.save()
    with fitz.open(stream=temp.getvalue(), filetype="pdf") as pdf:
        pix = pdf[0].get_pixmap(matrix=fitz.Matrix(1.9, 1.9), alpha=False)
        c.drawImage(ImageReader(BytesIO(pix.tobytes("png"))), 0, 0, *A4)
    c.showPage()


def document(path, genre="paper", variant=0, long=False):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    c = canvas.Canvas(str(path), pagesize=A4, pageCompression=1, invariant=1)
    c.setTitle(TITLES[genre])
    c.setAuthor("PDF Translation Studio QA")
    _paper(c, genre)
    _top(c, "Appendix", 2)
    if variant == 1:
        pdfmetrics.registerFont(UnicodeCIDFont("HeiseiMin-W3"))
        _line(c, 48, 147, "測定値と表の内容を確認します。", 14, "HeiseiMin-W3")
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        _line(c, 48, 184, "实验数据见附表。", 14, "STSong-Light")
        _line(c, 48, 240, "The digital layer must remain readable.", 12)
    elif variant == 2:
        _table(c, 140)
        _line(c, 45, 383, "Percentage change was -3.75% in group B.", 11)
        _line(c, 45, 425, "Final sentence of the source chapter.", 11)
    else:
        _line(c, 45, 164, "A second page follows the two-column summary.", 12)
        _line(c, 45, 222, "Annual precipitation decreased during the rain storm.", 12)
        _line(c, 45, 272, "Precipitation hardening of the steel alloy was studied.", 12)
        _line(c, 45, 345, "Final sentence of the source chapter.", 11)
    c.showPage()
    if variant == 1:
        _scan(c)
    if long:
        for i in range(3, 104):
            _top(c, f"Part {i}   |   Editorial notes", i)
            _line(c, 45, 167, "The document includes running headings, references and page numbers.", 11)
            _line(c, 45, 217, f"Section {i}. The chapter continues on the following page.", 11)
            if i == 103:
                _line(c, 45, 317, "Last paragraph in the last chapter.", 12)
            c.showPage()
    c.save()
    return path


def short(path, text="Design principle"):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    for y in (87, 158):
        _line(c, 45, y, text, 12)
    _line(c, 67, 206, "E = mc²", 12)
    c.save()
    return path
