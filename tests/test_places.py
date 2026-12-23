"""What somebody has scrolled to stays where it is while the app shows something new."""

from types import SimpleNamespace

import pytest

from conftest import PAGE, add_fonts
from test_desktop import open_and_translate, wait

pytest.importorskip("pdfglot_desktop")
from pdfglot_desktop.widgets import ScrollArea  # noqa: E402


def settle(app):
    """Let everything find its place, and return at once if nothing has to."""
    done = []
    app.root.after(250, lambda: done.append(True))
    wait(app, lambda: done)


def area_in(widget):
    if isinstance(widget, ScrollArea):
        return widget
    return next(filter(None, map(area_in, widget.winfo_children())), None)


def scroll_down(app, widget, share=1.0):
    area = area_in(widget)
    area.canvas.yview_moveto(share)
    app.root.update()
    assert area.canvas.canvasy(0) > 50, "there is nothing to scroll"
    return area


def test_the_guide_stays_while_the_connection_is_tested(app):
    app.root.geometry("1000x480")
    app.server.check()
    wait(app, lambda: app.server.connected and app.server.model)
    settle(app)
    area, places = scroll_down(app, app.guide), set()
    before = area.canvas.canvasy(0)

    def tested():
        places.add(area.canvas.canvasy(0))
        return app.server.answer

    app.guide._try_out()
    wait(app, tested)
    settle(app)
    places.add(area.canvas.canvasy(0))
    assert places == {before}
    app.server.refreshed = ""
    app.guide._refresh_models()
    wait(app, lambda: app.server.refreshed)
    settle(app)
    assert area.canvas.canvasy(0) == before


@pytest.mark.parametrize("name", ["translation", "settings"])
def test_a_panel_stays_when_it_is_built_again(app, name):
    app.root.geometry("1000x480")
    app.server.check()
    wait(app, lambda: app.server.connected)
    app.toggle_panel(name)
    settle(app)
    before = scroll_down(app, app.current_panel, 0.3).canvas.canvasy(0)
    if name == "translation":
        app.server.set_model("another")
        wait(app, lambda: app.server.connected)
    else:
        app.clear_recent()
    settle(app)
    assert area_in(app.current_panel).canvas.canvasy(0) == before
    app.build()  # another theme or monitor
    settle(app)
    assert area_in(app.current_panel).canvas.canvasy(0) == before


def test_a_list_stays_when_rows_are_added(app, make_pdf):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    app.toggle_panel("review")

    def reviews(*pages):
        return [
            SimpleNamespace(page=p, id="a", state="failed", source=f"text {p}", reason="")
            for p in pages
        ]

    app.tab.reviews = reviews(*range(10, 60))
    app.current_panel.refresh()
    settle(app)
    rows = app.current_panel.list
    rows.on_wheel(4)

    def first():
        return rows.rows[rows.top // rows.height].key, rows.top % rows.height

    before = first()
    assert before[0][0] > 15
    app.tab.reviews = reviews(*range(1, 60))  # page 1 to 9 come later
    app.current_panel.refresh()
    assert first() == before
    app._build_panel()
    settle(app)
    rows = app.current_panel.list
    assert first() == before


def test_the_editor_and_the_page_stay(app, make_pdf):
    app.root.geometry("1000x480")
    open_and_translate(app, make_pdf(PAGE, PAGE, PAGE, prepare=add_fonts))
    view = next(v for v in app.tab.pages[1].views if v.state == "translated")
    app.pick(1, view.id)
    settle(app)
    before = scroll_down(app, app.editor, 0.4).canvas.canvasy(0)
    app.build()
    settle(app)
    assert area_in(app.editor).canvas.canvasy(0) == before
    app.viewer.zoom_to(4)
    app.go_to(2)
    now = app.tab.position
    zoom, page = now.zoom, now.page
    app.set_language("zh-CN")  # the document is opened again
    wait(app, lambda: app.viewer and app.tab.pages)
    settle(app)
    assert (app.tab.position.zoom, app.tab.position.page) == (zoom, page) and page > 1
