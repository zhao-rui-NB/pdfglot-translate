"""The columns left and right of the pages, which can be pulled wider or closed.

Every control of Tk is a window of its own, and moving all of them takes about a tenth of a
second. So only a line follows the mouse, and the columns follow when it rests.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable

from .look import Look
from .preferences import Preferences
from .widgets import Grip

# At 100 %
ICONS, LEAST_CENTRE = 62, 260
LEAST = {"left": 210, "right": 250}
REST = 120  # milliseconds


class Columns:
    """``show`` is told when a column is pulled so narrow that it closes, or opened again."""

    def __init__(
        self,
        root: tk.Tk,
        look: Look,
        preferences: Preferences,
        show: Callable[[str, bool], object],
    ):
        self.root, self.look, self.preferences, self.show = root, look, preferences, show
        self.holders: dict[str, tk.Frame] = {}  # of the open columns
        self.guide: tk.Frame | None = None
        self.start = self.wanted = 0.0
        self.timer: str | None = None

    def grip(self, parent: tk.Misc, name: str) -> Grip:
        # The line belongs on the side of the pages
        side = "right" if name == "left" else "left"
        grip = Grip(parent, self.look, side)
        grip.on_press = lambda: self._press(name, grip)
        grip.on_pull = lambda distance: self._pull(name, distance)
        grip.on_release = lambda: self._release(name)
        grip.on_double = lambda: self.set(name, getattr(Preferences, name))
        return grip

    # ------------------------------------------------------------ pulling

    def _press(self, name: str, grip: Grip) -> None:
        self.start = self.wanted = self._widths().get(name, 0)
        self.guide = tk.Frame(self.root, background=self.look.colours.accent)
        self.place = {
            "width": self.look.px(3),
            "y": grip.winfo_rooty() - self.root.winfo_rooty(),
            "height": grip.winfo_height(),
        }

    def _pull(self, name: str, distance: int) -> None:
        if not self.guide:
            return
        self.wanted = self.start + (distance if name == "left" else -distance) / self.look.scale
        width = self._allowed(name, self.wanted)
        shown = self.look.px(width) if width else 0
        icons = self.look.px(ICONS - 11)
        x = icons + shown
        if name == "right":
            x = self.root.winfo_width() - shown - self.place["width"]
        self.guide.place(x=x, **self.place)
        self.guide.lift()
        if self.timer:
            self.root.after_cancel(self.timer)
        self.timer = self.root.after(REST, self._rest, name)

    def _rest(self, name: str) -> None:
        self.timer = None
        if self._allowed(name, self.wanted) and name in self.holders:
            self.set(name, self.wanted)
            self.guide.lift()

    def _release(self, name: str) -> None:
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.guide:
            self.guide.destroy()
            self.guide = None
            if self.wanted != self.start:
                self.set(name, self.wanted)

    def _allowed(self, name: str, width: float) -> int:
        """The next possible width, 0 if the column should close."""
        if width < LEAST[name] / 2:
            return 0
        others = sum(getattr(self.preferences, n) for n in self.holders if n != name)
        room = self.root.winfo_width() / self.look.scale - ICONS - LEAST_CENTRE - others
        return round(max(min(width, room), LEAST[name]))

    def set(self, name: str, width: float) -> None:
        width = self._allowed(name, width)
        if width:
            setattr(self.preferences, name, width)
        if bool(width) != (name in self.holders):
            self.show(name, bool(width))
        self.fit()

    # ------------------------------------------------------------ widths

    def _widths(self) -> dict[str, float]:
        """The chosen widths, or less if the window is too small for them."""
        widths = {name: getattr(self.preferences, name) for name in self.holders}
        room = self.root.winfo_width() / self.look.scale - ICONS - LEAST_CENTRE
        missing = sum(widths.values()) - room
        for name in ("right", "left"):
            if name in widths and missing > 0:
                less = min(missing, max(widths[name] - LEAST[name], 0))
                widths[name] -= less
                missing -= less
        return widths

    def fit(self) -> None:
        for name, width in self._widths().items():
            self.holders[name].configure(width=self.look.px(width))
