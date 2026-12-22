"""Try the installed program without a person: ``--check in.pdf out.pdf http://server/v1``.

It opens the PDF, translates it, exports it and ends with 0. Made for the packed program, where
a part can be missing although all tests of the source pass.
"""

from __future__ import annotations

import os
import threading
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

from .app import App, messagebox
from .preferences import Preferences

LIMIT = 180  # seconds


def check(source: Path, target: Path, url: str) -> int:
    clock = threading.Timer(LIMIT, os._exit, [3])  # also when the window is frozen
    clock.daemon = True
    clock.start()
    log = target.with_suffix(".log")
    log.write_text("", encoding="utf-8")

    def note(*words: object) -> None:
        with log.open("a", encoding="utf-8") as file:
            print(*words, file=file)

    for name in ("showinfo", "showwarning", "showerror", "askyesno", "askokcancel"):
        setattr(messagebox, name, lambda title, text, **_: note(text))  # nobody can answer
    try:
        with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            Preferences(url=url).save(Path(folder) / "preferences.json")
            app = App(source, Path(folder))
            _follow(app, _steps(app, target, note))
            app.run()
            errors = Path(folder) / "errors.log"
            if errors.exists():
                note(errors.read_text(encoding="utf-8"))
                return 1
    except Exception:
        note(traceback.format_exc())
        return 1
    return 0 if target.exists() else 1


def _steps(app: App, target: Path, note: Callable[..., None]) -> Iterator[Callable[[], object]]:
    yield lambda: app.tab.pages
    app.start_or_pause()
    yield lambda: not app.tab.running and len(app.tab.finished) == len(app.tab.frames)
    note("translated", len(app.tab.finished), "pages, drop of files:", bool(app.can_drop))
    app.export(target)
    yield lambda: app.tab.exported is None


def _follow(app: App, steps: Iterator[Callable[[], object]]) -> None:
    """Take the next step as soon as its condition is met, and close the app after the last."""

    def look(ready: Callable[[], object]) -> None:
        if not ready():
            app.root.after(50, look, ready)
        elif step := next(steps, None):
            app.root.after(50, look, step)
        else:
            app.quit()

    app.root.after(50, look, next(steps))
