"""The desktop app with its second process, a small PDF and a stand-in for the model."""

import os
import sys
import time
from collections import Counter

import pikepdf
import pytest

from conftest import PAGE, add_fonts

pytest.importorskip("pdfglot_desktop", reason="the desktop app is not installed")
app_module = pytest.importorskip("pdfglot_desktop.app")
from pdfglot_desktop.widgets import Row, RowList  # noqa: E402

if sys.platform == "linux" and not os.environ.get("DISPLAY"):
    pytest.skip("there is no display", allow_module_level=True)


@pytest.fixture
def app(tmp_path, server, monkeypatch):
    shown = []
    for name in ("showerror", "showwarning", "showinfo"):
        monkeypatch.setattr(app_module.messagebox, name, lambda *text, **_: shown.append(text[1]))
    for name in ("askyesno", "askokcancel", "askretrycancel"):

        def ask(*text, name=name, **_):
            shown.append(text[1])
            return name != "askyesno"  # "open the exported file now?"

        monkeypatch.setattr(app_module.messagebox, name, ask)
    folder = tmp_path / "work"
    preferences = app_module.Preferences(url=server.settings.url, theme="light")
    folder.mkdir()
    preferences.save(folder / "preferences.json")
    app = app_module.App(folder=folder)
    app.shown = shown
    yield app
    app.quit()
    assert not (folder / "errors.log").exists()


def wait(app, condition, seconds=30):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, f"nothing happened, messages: {app.shown}"
        app.root.update()
        time.sleep(0.01)


def open_and_translate(app, path):
    app.open(path)
    wait(app, lambda: app.pages)
    app.start_or_pause()
    wait(app, lambda: not app.running and any(v.state == "translated" for v in views(app)))


def views(app, number=1):
    return app.pages[number].views if number in app.pages else []


def test_translate_edit_and_export(app, make_pdf, tmp_path, monkeypatch):
    open_and_translate(app, make_pdf(PAGE, PAGE, prepare=add_fonts))
    wait(app, lambda: app.finished == {1, 2})
    assert app.work_label() == "都翻好了"

    heading = next(view for view in views(app) if view.kind == "heading")
    app.pick(1, heading.id)
    app.editor.text.delete("1.0", "end")
    app.editor.text.insert("1.0", "開始使用")

    def texts():
        return Counter(view.text for view in views(app))

    app.stale.add(1)  # a page that arrives while somebody types must not undo it
    wait(app, lambda: texts()["開始使用"])
    assert [review.state for review in app.reviews] == ["changed"]

    target = tmp_path / "result.pdf"
    monkeypatch.setattr(app_module.filedialog, "asksaveasfilename", lambda **_: str(target))
    app.ask_export()
    wait(app, lambda: any("已經匯出" in text for text in app.shown))
    with pikepdf.open(target) as pdf:
        assert len(pdf.pages) == 2

    app.editor._restore()
    wait(app, lambda: not texts()["開始使用"])
    assert app.editor._typed_text() == heading.text


def test_everything_can_be_built_again(app, make_pdf):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    app.pick(1, views(app)[0].id)
    for name in ("review", "glossary", "translation", "settings", "files"):
        app.toggle_panel(name)
        app.root.update()
    for scale, theme in ((1.5, "dark"), (1.0, "light")):
        app.scale, app.preferences.theme = scale, theme
        app.build()
        app.root.update()
    assert app.position.selected == (1, views(app)[0].id)


def test_work_survives_the_end_of_the_core(app, make_pdf):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    before = [view.text for view in views(app)]
    app.process.kill()
    wait(app, lambda: app.shown and views(app))
    assert "意外停止" in app.shown[0]
    assert app.finished == {1}
    assert [view.text for view in views(app)] == before


def test_broken_file(app, tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"no PDF")
    app.open(path)
    wait(app, lambda: app.shown)
    assert app.path is None


class At:
    """The mouse at a point of a canvas."""

    def __init__(self, widget, x, y):
        self.widget, self.x, self.y = widget, round(x), round(y)


@pytest.mark.parametrize("mode", ["joined", "step"])
def test_moving_enlarged_pages(app, make_pdf, mode):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    app._set_mode(mode)
    for _ in range(12):
        app.zoom(1)
    app.root.update()
    viewer = app.viewer
    canvas = viewer.canvases[0]
    before = canvas.canvasx(0), canvas.canvasy(0)
    viewer._press(At(canvas, 200, 200))
    viewer._drag(At(canvas, 160, 170))
    viewer._release(At(canvas, 160, 170), True)
    assert len(viewer.canvases) == (1 if mode == "joined" else 2)
    for canvas in viewer.canvases:
        assert (canvas.canvasx(0), canvas.canvasy(0)) == (before[0] + 40, before[1] + 30)
    assert app.position.selected is None  # moving is not choosing


def test_joined_pages_are_one_sheet(app, make_pdf):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    app.root.update()
    viewer, view = app.viewer, next(v for v in views(app) if v.state == "translated")
    canvas = viewer.canvas
    assert viewer._left(1, "translation") == viewer._left(1) + viewer._size(1)[0]
    for side in ("original", "translation"):  # both halves can be clicked
        app.position.selected = None
        box, frame = viewer._box(view, side), app.frames[0]
        x = viewer._left(1, side) + (box[0] + 2 - frame[0]) * viewer.scale
        y = viewer.tops[0] + viewer.label + ((box[1] + box[3]) / 2 - frame[1]) * viewer.scale
        point = At(canvas, x - canvas.canvasx(0), y - canvas.canvasy(0))
        viewer._press(point)
        viewer._release(point, True)
        assert app.position.selected == (1, view.id)
    for _ in range(12):
        app.zoom(1)
    viewer._xview("moveto", "0")
    seam = viewer._left(1, "translation")
    assert seam > canvas.winfo_width()  # at the left end there is only the original
    viewer._xview("moveto", "1")
    assert canvas.canvasx(0) > seam - 1  # and at the right end only the translation


def test_width_of_the_columns(app, make_pdf):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    app.root.update()
    for name, holder in (("left", app.panel_holder), ("right", app.editor_holder)):
        before = holder.winfo_width()
        app._pull_column(name, 5000)
        app.root.update()
        assert holder.winfo_width() >= before
        assert app.viewer.winfo_width() >= app.look.px(250)
        app._pull_column(name, 1)
        app.root.update()
        assert app.look.px(200) < holder.winfo_width() <= before


def test_size_of_the_interface(app, make_pdf):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    small = app.look.text.metrics("linespace")
    app.zoom(1)
    page = app.viewer.percent
    for _ in range(12):
        app.zoom_all(1)
        app.root.update()
    assert app.preferences.zoom > 100
    assert app.look.text.metrics("linespace") > small
    assert app.viewer.winfo_width() >= app.look.px(250)  # there is room for the pages
    assert app.viewer.percent == page  # the pages have their own size
    app.zoom_all(0)
    app.root.update()
    assert app.look.text.metrics("linespace") == small


def test_signs_move_only_when_they_change(app):
    pages = RowList(app.root, app.look)
    pages.place(x=0, y=0, width=200, height=200)
    app.root.update()
    pages.show([Row(1, "1", sign="done"), Row(2, "2", sign="working")])
    assert not pages.changed  # it was finished before the list was made
    assert pages.timer  # the ring turns
    pages.show([Row(1, "1", sign="done"), Row(2, "2", sign="done")])
    assert list(pages.changed) == [2]
    wait(app, lambda: not pages.timer, 5)
    assert not pages.changed
    pages.destroy()


def test_choosing_languages(app, make_pdf):
    open_and_translate(app, make_pdf(*[PAGE] * 12, prepare=add_fonts))
    app.toggle_panel("translation")
    app.set_pages("2")
    app.go_to(3)
    app.root.update()
    assert app.position.page == 3

    def pair():
        return app.preferences.source, app.preferences.target

    app.set_target("zh-CN")
    assert pair() == ("en", "zh-CN")
    wait(app, lambda: app.frames)
    assert (app.position.page, app.page_range, app.finished) == (3, "2", set())
    app.set_target("en")  # the same on both sides makes no sense, so they change places
    assert pair() == ("zh-CN", "en")
    app.set_source("zh-TW")
    assert pair() == ("zh-TW", "en")
    app.swap_languages()
    assert pair() == ("en", "zh-TW")
    wait(app, lambda: app.finished)  # the earlier work is still there
