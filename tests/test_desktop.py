"""The desktop app with its second process, a small PDF and a stand-in for the model."""

import os
import sys
import time
from collections import Counter
from types import SimpleNamespace

import pikepdf
import pytest

from conftest import PAGE, add_fonts

pytest.importorskip("pdfglot_desktop", reason="the desktop app is not installed")
app_module = pytest.importorskip("pdfglot_desktop.app")
from pdfglot_desktop.preferences import Preferences  # noqa: E402
from pdfglot_desktop.render import Job, Renderer  # noqa: E402
from pdfglot_desktop.widgets import Row, RowList  # noqa: E402

if sys.platform == "linux" and not os.environ.get("DISPLAY"):
    pytest.skip("there is no display", allow_module_level=True)


def wait(app, condition, seconds=30):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, f"nothing happened: {state(app)}"
        app.root.update()
        time.sleep(0.01)


def state(app):
    """What is known when a test waits in vain, perhaps on a computer nobody can look at."""
    tab, log = app.tab, app.folder / "errors.log"
    names = "path", "asked", "stale", "running", "active", "finished", "message"
    known = {name: getattr(tab, name) for name in names}
    known |= {"pages": {n: [view.state for view in page.views] for n, page in tab.pages.items()}}
    known |= {"visible": app.viewer and app.viewer.visible(), "alive": tab.process.is_alive()}
    known |= {"shown": app.shown, "server": app.server.problem}
    return known | {"errors": log.read_text("utf-8") if log.exists() else ""}


def open_and_translate(app, path):
    app.open(path)
    wait(app, lambda: app.tab.pages)
    app.start_or_pause()
    wait(app, lambda: not app.tab.running and any(v.state == "translated" for v in views(app)))


def views(app, number=1):
    return app.tab.pages[number].views if number in app.tab.pages else []


def test_translate_edit_and_export(app, make_pdf, tmp_path, monkeypatch):
    open_and_translate(app, make_pdf(PAGE, PAGE, prepare=add_fonts))
    wait(app, lambda: app.tab.finished == {1, 2})
    assert app.tab.work_label() == "都翻好了"

    heading = next(view for view in views(app) if view.kind == "heading")
    app.pick(1, heading.id)
    app.editor.text.delete("1.0", "end")
    app.editor.text.insert("1.0", "開始使用")

    def texts():
        return Counter(view.text for view in views(app))

    app.tab.stale.add(1)  # a page that arrives while somebody types must not undo it
    wait(app, lambda: texts()["開始使用"])
    assert [review.state for review in app.tab.reviews] == ["changed"]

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
    assert app.tab.position.selected == (1, views(app)[0].id)


def test_work_survives_the_end_of_the_core(app, make_pdf):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    before = [view.text for view in views(app)]
    app.tab.process.kill()
    wait(app, lambda: app.shown and views(app))
    assert "意外停止" in app.shown[0]
    assert app.tab.finished == {1}
    assert [view.text for view in views(app)] == before


def test_an_error_does_not_stop_the_window(app, make_pdf):
    app.events.put((app.tab, "finished", ["too", "many"]))
    wait(app, (app.folder / "errors.log").exists)
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    (app.folder / "errors.log").unlink()


def test_broken_file(app, tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"no PDF")
    app.open(path)
    wait(app, lambda: app.shown)
    assert app.tab.path is None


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
    assert app.tab.position.selected is None  # moving is not choosing


def test_joined_pages_are_one_sheet(app, make_pdf):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    app.root.update()
    viewer, view = app.viewer, next(v for v in views(app) if v.state == "translated")
    canvas = viewer.canvas
    assert viewer._left(1, "translation") == viewer._left(1) + viewer._size(1)[0]
    for side in ("original", "translation"):  # both halves can be clicked
        app.tab.position.selected = None
        box, frame = viewer._box(view, side), app.tab.frames[0]
        x = viewer._left(1, side) + (box[0] + 2 - frame[0]) * viewer.scale
        y = viewer.tops[0] + viewer.label + ((box[1] + box[3]) / 2 - frame[1]) * viewer.scale
        point = At(canvas, x - canvas.canvasx(0), y - canvas.canvasy(0))
        viewer._press(point)
        viewer._release(point, True)
        assert app.tab.position.selected == (1, view.id)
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
        app.columns.set(name, 5000)
        app.root.update()
        assert holder.winfo_width() >= before
        assert app.viewer.winfo_width() >= app.look.px(250)
        app.columns.set(name, 130)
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


def test_choosing_a_language(app, make_pdf):
    open_and_translate(app, make_pdf(*[PAGE] * 12, prepare=add_fonts))
    app.toggle_panel("translation")
    app.set_pages("2")
    app.go_to(3)
    app.root.update()
    assert app.tab.position.page == 3

    app.set_language("zh-CN")
    wait(app, lambda: app.tab.frames)
    assert (app.tab.position.page, app.tab.page_range, app.tab.finished) == (3, "2", set())
    assert app.preferences.target == "zh-CN"
    app.set_language("zh-TW")
    wait(app, lambda: app.tab.finished)  # the earlier work is still there


def test_settings_of_older_versions(tmp_path):
    """They could also translate into English, and had a language of the original."""
    path = tmp_path / "preferences.json"
    path.write_text('{"source": "zh-CN", "target": "en", "zoom": 120}', encoding="utf-8")
    loaded = Preferences.load(path)
    assert (loaded.target, loaded.zoom) == ("zh-TW", 120)


def test_a_document_in_another_language(app, make_pdf):
    text = "Die Platine liest alle Werte des Sensors und sendet sie an den Computer."
    page = "".join(f"BT /F1 8 Tf 20 {180 - 12 * n} Td ({text}) Tj ET\n" for n in range(12))
    path = make_pdf(page)
    app.open(path)
    wait(app, lambda: app.tab.frames)
    assert "不是英文" in app.tab.message and "不是英文" in app.shown[-1]
    count = len(app.shown)
    app.set_language("zh-CN")  # opens it again
    wait(app, lambda: app.tab.frames)
    assert len(app.shown) == count


def pull(app, grip, distance):
    """What the mouse does, in two steps."""
    grip.on_press()
    grip.on_pull(distance // 2)
    grip.on_pull(distance)
    assert app.columns.guide.winfo_manager() == "place"
    grip.on_release()
    app.root.update()
    assert not app.columns.guide


def test_pulling_a_column_closed(app, make_pdf):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    app.root.update()
    width = app.panel_holder.winfo_width()
    pull(app, app.panel_grip, app.look.px(40))
    assert app.panel_holder.winfo_width() >= width
    wide = app.preferences.left
    pull(app, app.panel_grip, -app.look.px(wide - 20))
    assert app.panel is None and not app.panel_holder.winfo_ismapped()
    app.toggle_panel("files")
    app.root.update()
    assert app.panel_holder.winfo_ismapped() and app.preferences.left == wide

    right = app.preferences.right
    pull(app, app.editor_grip, app.look.px(right))
    assert not app.editor_holder.winfo_ismapped() and not app.preferences.editor
    view = next(view for view in views(app) if view.state == "translated")
    app.pick(1, view.id)  # choosing a block needs the editor
    app.root.update()
    assert app.editor_holder.winfo_ismapped() and app.preferences.right == right
    pull(app, app.editor_grip, app.look.px(right))
    pull(app, app.editor_grip, -app.look.px(right))  # it can be pulled out again
    assert app.editor_holder.winfo_ismapped()


def test_several_documents(app, make_pdf, tmp_path):
    first = make_pdf(PAGE, PAGE, prepare=add_fonts)
    open_and_translate(app, first)
    one = app.tab
    second = tmp_path / "second.pdf"
    with pikepdf.open(first) as pdf:
        del pdf.pages[1]
        pdf.save(second)
    app.open(second)
    two = app.tab
    assert two is not one and app.tabs == [one, two]
    wait(app, lambda: two.pages)
    app.start_or_pause()
    app.select(one)  # the other one goes on in the background
    wait(app, lambda: two.finished == {1})
    assert app.tab is one and one.finished == {1, 2}
    view = next(view for view in views(app) if view.kind == "heading")
    app.pick(1, view.id)
    app.editor.text.delete("1.0", "end")
    app.editor.text.insert("1.0", "第一份")
    app._next_tab(1)  # leaving a tab keeps what was typed
    assert app.tab is two
    wait(app, lambda: any(v.text == "第一份" for v in one.pages[1].views))
    wait(app, lambda: views(app))
    assert all(v.text != "第一份" for v in views(app))
    app.open(first)
    assert app.tab is one and len(app.tabs) == 2  # not opened twice

    app.close(one)
    assert app.tabs == [two] and app.tab is two
    app.open(first)  # at once, while the closed one may still be saving
    wait(app, lambda: views(app))
    assert any(v.text == "第一份" for v in views(app))

    copy = tmp_path / "copy.pdf"
    copy.write_bytes(first.read_bytes())
    third = app.tab
    app.open(copy)  # the same work must not be changed at two places
    wait(app, lambda: len(app.tabs) == 2)
    assert app.tab is third
    app.close(app.tab)
    app.close(app.tab)
    assert not app.tab.path and app.tabs == [app.tab]


def test_pages_get_ready_while_nothing_happens(app, make_pdf, monkeypatch):
    monkeypatch.setattr(app_module, "KEPT_PAGES", 6)
    open_and_translate(app, make_pdf(*[PAGE] * 10, prepare=add_fonts))
    tab = app.tab
    app.go_to(1)
    wait(app, lambda: {1, 2, 3, 4, 5} <= set(tab.pages))
    assert max(app.viewer.visible()) < 5  # nobody has looked at that page yet
    assert len(tab.pages) <= 6
    app.go_to(10)  # far away: loaded when it is needed, and others are forgotten
    wait(app, lambda: 10 in tab.pages)
    assert len(tab.pages) <= 6


def test_pages_are_shown_in_small_pieces(app, make_pdf):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    viewer = app.viewer
    viewer.zoom_to(4)
    wait(app, lambda: viewer.latest["translation", 1][3] == round(viewer.scale, 4))
    wait(app, lambda: not viewer.tiler)
    sizes = {(tile.width(), tile.height()) for tile in viewer.tiles.values()}
    assert sizes and max(sizes) <= (512, 256)
    whole = viewer._size(1)
    assert len(viewer.tiles) * 512 * 256 < 2 * whole[0] * whole[1]  # only what is near


def test_drawing_ends_with_the_app(make_pdf):
    path = make_pdf(PAGE, prepare=add_fonts)
    for _ in range(3):
        renderer = Renderer()
        renderer.want([Job(number, path, 0, 4) for number in range(3)])
        key, picture = renderer.finished.get(timeout=30)
        assert key == 0 and picture
        renderer.stop()
        assert not renderer.is_alive()


def test_zoom_controls_stay_in_place(app, make_pdf):
    app.root.geometry("1300x760")
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    places = set()
    for value in (0, 0.5, 1):
        app.slider._set(value)
        app.root.update()
        places.add((app.percent.winfo_width(), app.slider.winfo_x()))
        assert app.slider.value == pytest.approx(value, abs=0.01)
    assert app.viewer.percent == 400 and len(places) == 1
    app.zoom(-1)
    assert app.viewer.percent == 300 and app.slider.value < 1


def test_tabs_use_the_room_there_is(app, make_pdf, tmp_path):
    app.root.geometry("1300x760")
    source, name = make_pdf(PAGE, prepare=add_fonts), "a long name of a document"
    for number in range(9):
        path = tmp_path / f"{name} {number}.pdf"
        with pikepdf.open(source) as pdf:
            pdf.docinfo["/Title"] = str(number)
            pdf.save(path)
        app.open(path)
        wait(app, lambda: app.tab.pages)
        bar = app.tab_bar  # built again for each document
        spans = bar._spans()
        widths = {end - start for start, end in spans.values()}
        if number == 0:
            assert min(widths) > app.look.text.measure(path.name)  # the whole name
            wide = min(widths)
        assert max(end for _, end in spans.values()) <= bar.winfo_width()
    assert max(widths) < wide


def test_a_tip_goes_away_without_a_message(app, make_pdf, monkeypatch):
    app.open(make_pdf(PAGE, prepare=add_fonts))
    wait(app, lambda: app.tab.pages)
    bar = app.tab_bar
    mouse = [bar.winfo_rootx() + 20, bar.winfo_rooty() + 10]
    monkeypatch.setattr(bar, "winfo_pointerx", lambda: mouse[0])
    monkeypatch.setattr(bar, "winfo_pointery", lambda: mouse[1])
    bar.tip.change("a path", (0, 40))
    wait(app, lambda: bar.tip.window)
    mouse[1] += 500  # gone, and Windows did not tell
    wait(app, lambda: not bar.tip.window, seconds=0.5)


def test_the_window_is_tried_again(app, monkeypatch):
    tried = []

    class Root:
        def __init__(self, className):
            tried.append(self)
            if len(tried) < 3:
                raise app_module.tk.TclError("couldn't read file")

        def drop_target_register(self, kind): ...
        def dnd_bind(self, event, command): ...

    monkeypatch.setattr(app_module, "TkinterDnD", SimpleNamespace(Tk=Root))
    assert app._make_root() is tried[2]


def test_number_of_texts_at_the_same_time(app):
    assert app.settings(app.tab).workers is None  # the server decides
    app.toggle_panel("translation")
    app.current_panel._set_workers("7")
    assert app.settings(app.tab).workers == 7
    assert app_module.Preferences.load(app.preferences_path).workers == 7


def test_clearing_what_is_kept(app, make_pdf, monkeypatch):
    open_and_translate(app, make_pdf(PAGE, prepare=add_fonts))
    wait(app, lambda: app.tab.work.exists())
    other = app.folder / f"{'0' * 20}.en.zh-TW.json"
    stranger = app.folder / "notes.json"
    for file in (other, other.with_suffix(".damaged.json"), stranger):
        file.write_text("{}", encoding="utf-8")
    app.toggle_panel("settings")

    monkeypatch.setattr(app_module.messagebox, "askokcancel", lambda *_, **__: False)
    app.clear_work()
    app.clear_recent()
    assert len(app.kept_work()) == 2 and app.preferences.recent  # the person said no

    texts = []
    monkeypatch.setattr(
        app_module.messagebox, "askokcancel", lambda _, text, **__: texts.append(text) or True
    )
    app.clear_work()
    wait(app, lambda: "已清除 2 份" in app.tab.message)
    assert "不能復原" in texts[0] and "你自己改過" in texts[0]
    assert app.tab.work.exists() and stranger.exists() and not other.exists()

    app.clear_recent()
    assert not app.preferences.recent and app.preferences.guided  # the guide stays closed
    app.close(app.tab)
    app.clear_work()
    wait(app, lambda: "已清除 1 份" in app.tab.message)
    assert not app.kept_work()
