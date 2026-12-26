import io

import pymupdf as fitz
import pytest
from pypdf import PdfReader

from studio import formula_bank as bank
from studio import scientific_fonts as fonts
from studio import typesetting
from studio.engines import _protect, _recover
from studio.font_evidence import _declared, resolve
from studio.quality import changes, keep, review_result


def test_non_bmp_and_bank_round_trip_across_pdf_readers():
    items = [v for _, _, v in bank.entries()]
    assert len(items) >= 225
    items.extend(["晶体 𝛼𝑥𝒜𝔽 μµ ∑ Fe³⁺ ± Δ 10⁻³ nm θ Å ⇌ 𝐴 ≠ 𝑦 🜁 ✔", "H₂O / Fe²⁺ + e⁻", "αβγ 2θ cm⁻¹ ≤ √π"])
    assert all(typesetting.supported(v) for v in items)
    assert not typesetting.supported("bad \ufffd") and not typesetting.supported("\ue000")
    with fitz.open() as doc:
        for i in range(0, len(items), 23):
            p = doc.new_page()
            writer = fitz.TextWriter(p.rect)
            typesetting.draw(writer, items[i : i + 23], 18, 21, 14, 30)
            fonts.finish(writer, p)
        doc.subset_fonts()
        payload = doc.tobytes(deflate=True, garbage=3, use_objstms=1)
    with fitz.open(stream=payload, filetype="pdf") as checked:
        embedded = {font[3].split("+")[-1] for p in checked for font in p.get_fonts()}
        assert all(any(f.startswith(name) for f in embedded) for name in fonts.NAMES)
        assert [line for page in checked for line in page.get_text().splitlines()] == items
    assert [
        line for page in PdfReader(io.BytesIO(payload)).pages for line in page.extract_text().splitlines()
    ] == items


def test_whole_formula_guard_and_tex():
    for v in [
        *(v for cat in bank.FORMULAS.values() for v in cat.values()),
        r"\(\sqrt{x^2+1}\)",
        r"\[E=\hbar\omega\]",
        r"$x_{ij}^2$",
    ]:
        assert keep(v)
        masked, tokens = _protect("The formula " + v + " holds.")
        assert tokens == [v]
        assert _recover(masked, tokens) == "The formula " + v + " holds."
    assert not bank.KNOWN.search("The cost is $20 and $30.")
    for a, b in [
        ("𝑥", "𝑦"),
        ("𝛼", "α"),
        ("∂", "∇"),
        ("H₂O ⇌ H⁺ + OH⁻", "H₂O → H⁺ + OH⁻"),
        (r"$x_i$", r"$x_j$"),
    ]:
        assert "公式" in changes(a, b)
        assert review_result(dict(src="Sample " + a, text=""), "样品 " + b)["pending"]


def test_ambiguous_font_mapping_is_not_used():
    src = b"/Encoding 256 array\ndup 54 /Sigma1 put\ndup 49 /Delta1 put\nreadonly def\n"
    assert _declared("MTMI", src) == {54: ("Sigma1", "Σ"), 49: ("Delta1", "Δ")}
    assert not _declared("Other", src)
    assert not _declared("MTMI", src * 2)
    assert 54 not in _declared("MTMI", src.replace(b"readonly", b"dup 54 /Alpha put\nreadonly"))
    assert not _declared("MTMI", b"% " + src)


@pytest.mark.parametrize(
    "moved,override,restored", [(False, False, True), (True, False, False), (False, True, False)]
)
def test_embedded_evidence_needs_exact_pos_and_unambiguous_font(moved, override, restored):
    def data(ch, x=40):
        return dict(
            blocks=[
                dict(
                    lines=[
                        dict(
                            spans=[
                                dict(font="MTMI", chars=[dict(c=ch, origin=(x, 90), bbox=(40, 78, 48, 92))])
                            ]
                        )
                    ]
                )
            ]
        )

    class Document:
        def xref_get_key(self, x, key):
            if override and key == "Encoding":
                return "name", "WinAnsiEncoding"
            return ("null", "null")

        def extract_font(self, x):
            return None, None, None, b"/Encoding 256 array\ndup 54 /Sigma1 put\nreadonly def\n"

    class Page:
        parent = Document()

        def get_fonts(self):
            return [(8, "pfa", "Type1", "ABCDEF+MTMI")]

        def get_text(self, *args, **kwargs):
            return data("6", 41 if moved else 40)

    raw = data("\ufffd")
    resolve(Page(), raw)
    c = raw["blocks"][0]["lines"][0]["spans"][0]["chars"][0]
    assert c["c"] == ("Σ" if restored else "\ufffd")
    assert bool(c.get("font_evidence")) == restored


def test_native_formula_dialog(qtbot):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QLineEdit, QListWidget, QWidget

    from studio.formula_dialog import choose

    window = QWidget()
    qtbot.addWidget(window)
    assert set(fonts.NAMES) <= set(fonts.register_ui())

    def select():
        d = QApplication.activeModalWidget()
        assert d
        try:
            results = d.findChild(QListWidget)
            assert "Fe²⁺" in results.item(0).text()
            search = d.findChild(QLineEdit)
            search.setText("布拉格")
            assert results.count() == 1 and "2d sin" in results.item(0).text()
        finally:
            d.accept()

    QTimer.singleShot(10, select)
    assert choose(window, "Measured Fe²⁺.") == "2d sin θ = nλ"
