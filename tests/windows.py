"""The one way in which tests start the desktop app, so that every window also closes."""

import gc
import os

import pytest

from guard import Guard

LIMIT = float(os.environ.get("PDFGLOT_TEST_LIMIT", 90))  # seconds for one test
TITLE = "PDFGlot 自動測試，會自己關閉"
_guard: list[Guard] = []


def open_app(monkeypatch, folder, limit=LIMIT, **preferences):
    """The app without message boxes, which nobody would answer. ``shown`` has their texts."""
    if not _guard:
        _guard.append(Guard())
    _guard[0].allow(limit)
    gc.disable()  # see clear_windows
    from pdfglot_desktop import app as module

    shown = []
    for name in ("showerror", "showwarning", "showinfo"):
        monkeypatch.setattr(module.messagebox, name, lambda *text, **_: shown.append(text[1]))
    for name in ("askyesno", "askokcancel", "askretrycancel"):

        def ask(*text, name=name, **_):
            shown.append(text[1])
            return name != "askyesno"  # "open the exported file now?"

        monkeypatch.setattr(module.messagebox, name, ask)
    folder.mkdir(exist_ok=True)
    module.Preferences(**preferences).save(folder / "preferences.json")
    app = module.App(folder=folder)
    app.root.title(TITLE)
    app.root.lower()  # behind the windows of the person who works here
    app.shown = shown
    return app


def close_app(app):
    try:
        app.quit()
    finally:
        app.renderer.stop()  # two of them at once would disturb the next test
        for tab in app.tabs:
            tab.process.kill()
        _guard[0].allow(0)


@pytest.fixture(autouse=True)
def clear_windows():
    """Clear closed windows away before the next test, in the thread that has made them.

    Python does this at any time and in any thread, but Tk then waits a second for each picture
    and may end the whole program.
    """
    if not gc.isenabled():
        gc.collect()
        gc.enable()


@pytest.fixture
def app(tmp_path, server, monkeypatch):
    folder = tmp_path / "work"
    try:
        app = open_app(monkeypatch, folder, url=server.settings.url, theme="light")
    except Exception as error:  # the next tests would fail in the same way
        pytest.exit(f"the app does not start: {error!r}", returncode=3)
    yield app
    close_app(app)
    assert not (folder / "errors.log").exists()
