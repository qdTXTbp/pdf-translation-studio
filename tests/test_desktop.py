from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from studio import pipeline, settings, store, theme
from studio.desktop import NAV, Window
from studio.new_job import PickLibraries
from studio.term_page import ImportWizard
from studio.termio import FIELDS, export

from .test_tasks import Fake, create, run


def window(qtbot):
    app = QApplication.instance()
    app.setStyle("Fusion")
    theme.apply("light")
    prefs = settings.preferences()
    prefs["motion"] = False
    w = Window(prefs)
    qtbot.addWidget(w)
    w.resize(1290, 830)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.show()
    return w


def test_pages_and_theme(qtbot):
    w = window(qtbot)
    for k in NAV:
        w.go(k)
        assert w.current == k and w.stack.currentWidget() is w.pages[k]
    w.toggle_theme()
    assert theme.CURRENT["bg"] == theme.DARK["bg"]
    w.resize(740, 680)
    assert w.sidebar.isHidden()
    w.go("terms")
    assert w.pages["terms"].list.count() == 38
    w.pages["terms"].query.setText("研究")
    assert w.pages["terms"].table.rowCount() > 0


def test_manual_picker(qtbot):
    w = window(qtbot)
    d = PickLibraries(w, w.prefs, ["earth", "materials"])
    qtbot.addWidget(d)
    d.clear_all()
    d.submit()
    assert settings.snapshot(w.prefs)["selected"] == []
    assert w.prefs["vocabulary"] == "manual"


def test_wizard(qtbot, tmp_path):
    w = window(qtbot)
    for kind in ("csv", "txt", "tsv", "json", "tbx", "xlsx"):
        file = tmp_path / ("sample." + kind)
        export(file, [dict(zip(FIELDS, ["example", "示例", "zh", "en", "通用", "", "", "录入"]))])
        d = ImportWizard(w, file)
        qtbot.addWidget(d)
        assert d.ok.isEnabled() and len(d.ready) == 1
        assert d.ready[0]["target"] == "示例"


def test_edit_repeated_text(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "Engine", Fake)
    key = create(tmp_path)
    run(key)
    w = window(qtbot)
    w.review_job(key)
    page = w.pages["review"]
    bid = store.record(key)["blocks"][1]["id"]
    page.pick(bid)
    page.edited.setPlainText("只修改第二个段落")
    page.commit.click()
    b = store.record(key)["blocks"]
    assert b[0]["text"] == "设计原则" and b[1]["text"] == "只修改第二个段落"
    page.undo.click()
    assert store.record(key)["blocks"][1]["text"] == "设计原则"
    for width in (1290, 1100, 900, 720, 540):
        w.resize(width, 690)
        QApplication.processEvents()
        assert page.pageno.lineEdit().width() >= 44 and page.pageno.text() == "1"
        visible = [v for v in (page.view, page.zoom_out, page.fit, page.zoom_in, page.tool) if v.isVisible()]
        assert all(a.geometry().right() < b.geometry().left() for a, b in zip(visible, visible[1:]))


def test_candidate_can_be_edited_without_implicit_confirmation(qtbot, tmp_path, monkeypatch):
    from studio import review

    class Wrong(Fake):
        def translate(self, *args, **kwargs):
            return "样品厚度为25 mm。"

    monkeypatch.setattr(pipeline, "Engine", Wrong)
    key = create(tmp_path, src="Sample thickness is 0.25 mm.")
    run(key)
    w = window(qtbot)
    w.review_job(key)
    page = w.pages["review"]
    assert not page.initial.isVisible() and page.candidate.isVisible()
    assert not page.commit.isEnabled()
    page.use_suggestion.click()
    assert page.edited.toPlainText() == "样品厚度为25 mm。"
    assert page.dirty and page.commit.isEnabled()
    monkeypatch.setattr(review, "ask", lambda *a: False)
    page.commit.click()
    assert store.job(key)["pending"] == 2 and page.dirty
    page.edited.setPlainText("样品厚度为0.25 mm。")
    page.commit.click()
    assert store.job(key)["pending"] == 1 and not page.dirty
    assert store.record(key)["blocks"][0]["text"] == "样品厚度为0.25 mm。"
