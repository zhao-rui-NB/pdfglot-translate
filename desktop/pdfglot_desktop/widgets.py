"""Flat controls with round corners, drawn in the colours of a Look."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from math import pi, sin
from time import monotonic

from . import screen
from .look import FOCUS, SIGN, Look, mix

SETTLED = 100  # milliseconds without a change, after which a column has its height
TIP_CHECK, TIP_TIME = 60, 4000  # milliseconds
LONGEST_LIST = 12  # lines, a longer one scrolls, also when the screen has less room
TURN = 1.1  # seconds for one turn of the ring
MOVES = {"done": 0.45, "review": 0.4}  # signs that move once when they appear, in seconds


class Rounded(tk.Canvas):
    """A shape with round corners. It can hold other widgets, or draw by itself."""

    def __init__(self, parent: tk.Misc, look: Look, fill: str, edge: str = "", **options):
        self.look, self.fill, self.edge = look, fill, edge
        self.behind = str(parent["background"])
        super().__init__(
            parent, background=self.behind, highlightthickness=0, borderwidth=0, **options
        )
        self.bind("<Configure>", lambda event: self.draw())

    def draw(self) -> None:
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width > 1:
            self.shape = self.look.rounded(width, height, self.fill, self.behind, self.edge)
            self.create_image(0, 0, image=self.shape, anchor="nw")

    def paint(self, fill: str, edge: str) -> None:
        if (fill, edge) != (self.fill, self.edge):
            self.fill, self.edge = fill, edge
            self.draw()


def follow_keyboard(widget: tk.Widget, change: Callable[[bool], object]) -> None:
    """Tell when to show a focus ring: only if the Tab key led here, not after a click."""
    widget.bind("<<TraverseIn>>", lambda event: change(True), add=True)
    widget.bind("<FocusOut>", lambda event: change(False), add=True)


class Button(Rounded):
    """``primary`` is filled, ``quiet`` has no outline. Works with Tab and the space key."""

    def __init__(
        self,
        parent: tk.Misc,
        look: Look,
        text: str,
        command: Callable[[], object],
        primary: bool = False,
        quiet: bool = False,
        colour: str | None = None,
        height: int = 36,
        padding: int = 14,
        room: str = "",
    ):
        """``room``: a text that must fit too, so that the button never changes its width."""
        c = look.colours
        self.room = room
        self.text, self.command, self.primary, self.quiet = text, command, primary, quiet
        self.ink, self.font = colour or c.text, look.bold if primary else look.text
        self.enabled, self.over, self.down, self.ring = True, False, False, False
        self.padding = look.px(padding)
        width = self.font_width(look, text)
        super().__init__(
            parent, look, c.accent, width=width, height=look.px(height), takefocus=True,
            cursor="hand2",
        )  # fmt: skip
        self.bind("<Button-1>", lambda event: self._change(down=True))
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Enter>", lambda event: self._change(over=True))
        self.bind("<Leave>", lambda event: self._change(over=False))
        for key in ("<space>", "<Return>"):
            self.bind(key, lambda event: self.press())
        follow_keyboard(self, lambda ring: self._change(ring=ring))

    def font_width(self, look: Look, text: str) -> int:
        return max(map(self.font.measure, (text, self.room))) + 2 * self.padding

    def _change(self, **states: bool) -> None:
        for name, value in states.items():
            setattr(self, name, value)
        self.draw()

    def _release(self, event: tk.Event) -> None:
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self._change(down=False)
        if inside:
            self.press()

    def press(self) -> None:
        if self.enabled:
            self.command()

    def enable(self, enabled: bool) -> None:
        if enabled != self.enabled:
            self["cursor"] = "hand2" if enabled else ""
            self._change(enabled=enabled)

    def say(self, text: str) -> None:
        if text != self.text:
            self.text = text
            self["width"] = self.font_width(self.look, text)
            self.draw()

    def colours(self) -> tuple[str, str, str]:
        """Fill, edge and letters in the present state."""
        c = self.look.colours
        if not self.enabled:
            return c.hover, "", c.quiet
        if self.primary:
            strength = 0.18 if self.down else 0.1 if self.over else 0
            return mix(c.accent, "#000000" if self.down else "#ffffff", strength), "", c.on_accent
        plain = self.behind if self.quiet else mix(self.behind, c.field, 0.7)
        fill = mix(c.hover, c.edge, 0.3) if self.down else c.hover if self.over else plain
        return fill, "" if self.quiet else c.edge, self.ink

    def draw(self) -> None:
        self.fill, self.edge, ink = self.colours()
        if self.ring:
            self.edge = FOCUS
        super().draw()
        self.draw_text(ink)

    def draw_text(self, ink: str) -> None:
        middle = self.winfo_width() // 2, self.winfo_height() // 2
        self.create_text(*middle, text=self.text, font=self.font, fill=ink)


class Segments(Rounded):
    """A few choices side by side, of which one is on."""

    def __init__(
        self,
        parent: tk.Misc,
        look: Look,
        choices: Sequence[tuple[str, str]],
        current: str,
        command: Callable[[str], object],
        height: int = 36,
    ):
        c = look.colours
        self.names = dict(choices)
        self.current, self.command, self.over, self.ring = current, command, "", False
        self.needs = [look.text.measure(text) + look.px(22) for text in self.names.values()]
        super().__init__(
            parent, look, mix(str(parent["background"]), c.hover, 0.8), c.edge,
            width=sum(self.needs), height=look.px(height), takefocus=True, cursor="hand2",
        )  # fmt: skip
        self.bind("<Button-1>", lambda event: self._pick(self._at(event.x)))
        self.bind("<Motion>", lambda event: self._hover(self._at(event.x)))
        self.bind("<Leave>", lambda event: self._hover(""))
        for key, step in (("<Left>", -1), ("<Right>", 1)):
            self.bind(key, lambda event, s=step: self._move(s))
        follow_keyboard(self, self._focus)

    def _spans(self) -> dict[str, tuple[int, int]]:
        """Where each choice is. Room that is left is shared equally."""
        extra = (self.winfo_width() - sum(self.needs)) / len(self.needs)
        spans, x = {}, 0.0
        for name, need in zip(self.names, self.needs, strict=True):
            spans[name] = round(x), round(x + need + extra)
            x += need + extra
        return spans

    def _at(self, x: int) -> str:
        return next((name for name, (a, b) in self._spans().items() if a <= x < b), "")

    def _pick(self, name: str) -> None:
        if name:
            self.show(name)
            self.command(name)

    def _move(self, step: int) -> None:
        names = list(self.names)
        index = names.index(self.current) + step if self.current in names else 0
        if 0 <= index < len(names):
            self._pick(names[index])

    def _hover(self, name: str) -> None:
        if name != self.over:
            self.over = name
            self.draw()

    def _focus(self, ring: bool) -> None:
        self.ring = ring
        self.draw()

    def show(self, current: str) -> None:
        self.current = current
        self.draw()

    def rename(self, name: str, text: str) -> None:
        self.names[name] = text
        self.draw()

    def draw(self) -> None:
        look, c = self.look, self.look.colours
        self.edge = FOCUS if self.ring else c.edge
        super().draw()
        gap, height = look.px(3), self.winfo_height()
        for name, (left, right) in self._spans().items():
            on = name == self.current
            if on:
                size = right - left - 2 * gap, height - 2 * gap
                self.pill = look.rounded(*size, c.accent, self.fill, radius=4)
                self.create_image(left + gap, gap, image=self.pill, anchor="nw")
            ink = c.on_accent if on else c.text if name == self.over else mix(c.text, c.quiet, 0.5)
            middle = (left + right) // 2, height // 2
            self.create_text(*middle, text=self.names[name], font=look.text, fill=ink)


class Slider(tk.Canvas):
    """A handle on a line, from 0 to 1."""

    def __init__(self, parent: tk.Misc, look: Look, command: Callable[[float], object]):
        super().__init__(
            parent, background=str(parent["background"]), width=look.px(120), height=look.px(32),
            highlightthickness=0, cursor="hand2", takefocus=True,
        )  # fmt: skip
        self.look, self.command = look, command
        self.value, self.over = 0.0, False
        self.bind("<Configure>", lambda event: self.draw())
        self.bind("<Button-1>", self._pull)
        self.bind("<B1-Motion>", self._pull)
        self.bind("<Enter>", lambda event: self._change(True))
        self.bind("<Leave>", lambda event: self._change(False))
        for key, step in (("<Left>", -0.04), ("<Right>", 0.04)):
            self.bind(key, lambda event, s=step: self._set(self.value + s))

    def _change(self, over: bool) -> None:
        self.over = over
        self.draw()

    def _pull(self, event: tk.Event) -> None:
        side = self.look.px(8)
        self._set((event.x - side) / max(self.winfo_width() - 2 * side, 1))

    def _set(self, value: float) -> None:
        self.show(value)
        self.command(self.value)

    def show(self, value: float) -> None:
        value = min(max(value, 0), 1)
        if value != self.value:
            self.value = value
            self.draw()

    def draw(self) -> None:
        look, c, px = self.look, self.look.colours, self.look.px
        side, middle, ground = px(8), self.winfo_height() // 2, str(self["background"])
        length = self.winfo_width() - 2 * side
        if length < 1:
            return
        x = side + round(length * self.value)
        size, colour = px(14), mix(c.accent, "#ffffff", 0.15) if self.over else c.accent
        self.pictures = [
            look.rounded(length, px(4), c.edge, ground, radius=2),
            look.rounded(max(x - side, 1), px(4), c.accent, ground, radius=2),
            look.rounded(size, size, colour, ground, radius=7),
        ]
        self.delete("all")
        for at, picture in ((side, self.pictures[0]), (side, self.pictures[1])):
            self.create_image(at, middle, image=picture, anchor="w")
        self.create_image(x, middle, image=self.pictures[2])


class Field(Rounded):
    """A line of text. ``done`` gets the text after Return or when the focus leaves."""

    def __init__(self, parent: tk.Misc, look: Look, value: str, done: Callable, show: str = ""):
        c = look.colours
        super().__init__(parent, look, c.field, c.edge, height=look.px(36), width=1)
        self.value, self.done = value, done
        self.entry = tk.Entry(
            self, font=look.text, background=c.field, foreground=c.text, relief="flat", width=1,
            insertbackground=c.text, highlightthickness=0, borderwidth=0, show=show,
            selectbackground=c.accent, selectforeground=c.on_accent,
        )  # fmt: skip
        self.entry.insert(0, value)
        self.pack_propagate(False)
        self.entry.pack(fill="x", expand=True, padx=look.px(10))
        self.bind("<Button-1>", lambda event: self.entry.focus_set())
        self.entry.bind("<FocusIn>", lambda event: self.paint(c.field, c.accent))
        self.entry.bind("<FocusOut>", lambda event: (self.paint(c.field, c.edge), self.finish()))
        self.entry.bind("<Return>", lambda event: self.finish())

    def finish(self) -> None:
        """Hand over what was typed, if it is new."""
        if self.winfo_exists() and self.entry.get() != self.value:
            self.value = self.entry.get()
            self.done(self.value)


class Choice(Button):
    """A field that opens a list to choose from."""

    def __init__(
        self,
        parent: tk.Misc,
        look: Look,
        choices: Sequence[tuple[str, str]],
        current: str,
        command: Callable[[str], object],
    ):
        self.choices, self.current, self.chosen = choices, current, command
        self.popup: tk.Toplevel | None = None
        super().__init__(parent, look, dict(choices).get(current, current), self._open)
        self["width"] = 1  # it gets the width of the column

    def font_width(self, look: Look, text: str) -> int:
        return 1

    def draw_text(self, ink: str) -> None:
        look, middle = self.look, self.winfo_height() // 2
        room = self.winfo_width() - look.px(10 + 28)
        text = shorten(self.text, self.font, room)
        self.create_text(look.px(10), middle, text=text, font=self.font, fill=ink, anchor="w")
        self.arrow = look.icon("down", look.colours.quiet, 18)
        self.create_image(self.winfo_width() - look.px(8), middle, image=self.arrow, anchor="e")

    def _open(self) -> None:
        if self.popup:
            self._close()
            return
        look, c = self.look, self.look.colours
        self.popup = popup = tk.Toplevel(self, background=c.field)
        screen.make_borderless(popup)
        rows = RowList(popup, look, self._choose, background=c.field)
        rows.show([Row(value, text) for value, text in self.choices], self.current)
        rows.pack(fill="both", expand=True, pady=look.px(4))
        needed = max(look.text.measure(text) for _, text in self.choices) + look.px(64)
        width = max(self.winfo_width(), needed)
        first, last = screen.room_of(self)
        gap, box = look.px(4), self.winfo_rooty()
        below, above = last - (box + self.winfo_height() + gap), box - gap - first
        wanted = 2 * gap + min(len(self.choices), LONGEST_LIST) * rows.height
        up = below < wanted and above > below
        height = min(wanted, max(above if up else below, 2 * gap + 3 * rows.height))
        x, y = self.winfo_rootx(), box - gap - height if up else last - below
        popup.geometry(f"{width}x{height}+{x}+{y}")
        popup.update_idletasks()
        screen.round_corners(popup)
        popup.bind("<Escape>", lambda event: self._close())
        if screen.MAC:  # a window without a border never gets the focus there
            popup.after_idle(self._watch_window, popup)  # not for the click that opened it
        else:
            popup.focus_force()
            popup.bind("<FocusOut>", lambda event: self.after(120, self._close))

    def _watch_window(self, popup: tk.Toplevel) -> None:
        """Close the list with a click elsewhere in the window, or with a change to another app."""
        window = self.winfo_toplevel()
        events = "<Button-1>", "<Deactivate>"

        def leave(event: tk.Event) -> None:
            if event.widget is not self:  # a click on the box itself closes the list anyway
                self._close()

        names = [window.bind(event, leave, add="+") for event in events]

        def forget(event: tk.Event) -> None:
            if event.widget is popup:  # it hears of the parts of the list too
                for watched, name in zip(events, names, strict=True):
                    window.unbind(watched, name)

        popup.bind("<Destroy>", forget)

    def _choose(self, value: str) -> None:
        self._close()
        self.command_done(value)

    def command_done(self, value: str) -> None:
        self.say(dict(self.choices)[value])
        self.current = value
        self.chosen(value)

    def _close(self) -> None:
        if self.popup:
            self.popup.destroy()
            self.popup = None


class ScrollBar(tk.Canvas):
    """A plain bar without arrows. Hidden while everything is visible."""

    def __init__(
        self, parent: tk.Misc, look: Look, command: Callable, across: bool = False, ground: str = ""
    ):
        self.look, self.command, self.across = look, command, across
        size = {"height" if across else "width": look.px(11)}
        ground = ground or str(parent["background"])
        super().__init__(parent, background=ground, highlightthickness=0, **size)
        self.first, self.last, self.held = 0.0, 1.0, None
        self.over = False
        self.bind("<Configure>", lambda event: self._draw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<Enter>", lambda event: self._hover(True))
        self.bind("<Leave>", lambda event: self._hover(False))

    def _hover(self, over: bool) -> None:
        self.over = over
        self._draw()

    def set(self, first: str, last: str) -> None:
        self.first, self.last = float(first), float(last)
        self._draw()

    def _length(self) -> int:
        return self.winfo_width() if self.across else self.winfo_height()

    def _draw(self) -> None:
        length, thick = self._length(), self.look.px(11)
        hidden = self.last - self.first >= 0.9999
        size = max((self.last - self.first) * length, self.look.px(30))
        start = self.first / max(1 - (self.last - self.first), 1e-9) * (length - size)
        self.delete("all")
        if not hidden:
            c, gap = self.look.colours, self.look.px(2 if self.over else 3)
            broad = thick - 2 * gap
            shape = (round(size), broad) if self.across else (broad, round(size))
            at = (round(start), gap) if self.across else (gap, round(start))
            fill = mix(c.thumb, c.quiet, 0.4) if self.over else c.thumb
            self.thumb = self.look.rounded(*shape, fill, str(self["background"]), radius=9)
            self.create_image(*at, image=self.thumb, anchor="nw")
        self.start, self.size = start, size

    def _press(self, event: tk.Event) -> None:
        at = event.x if self.across else event.y
        inside = self.start <= at <= self.start + self.size
        self.held = at - self.start if inside else self.size / 2
        self._drag(event)

    def _drag(self, event: tk.Event) -> None:
        room = self._length() - self.size
        if room > 0:
            at = (event.x if self.across else event.y) - self.held
            share = min(max(at / room, 0), 1)
            self.command("moveto", share * (1 - (self.last - self.first)))


class ScrollArea(tk.Frame):
    """A column of controls that scrolls if the window is too low. Put them into ``inside``.

    New controls get their height little by little. The column does not become shorter before
    that is over, or else it would move away from the place that somebody is reading.
    """

    def __init__(self, parent: tk.Misc, look: Look, background: str):
        super().__init__(parent, background=background)
        self.look = look
        self.hold: float | None = None  # where to stay until all heights are known
        self.timer: str | None = None
        self.canvas = tk.Canvas(
            self, background=background, highlightthickness=0, width=1, yscrollincrement=1
        )
        self.bar = ScrollBar(self, look, self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inside = tk.Frame(self.canvas, background=background)
        item = self.canvas.create_window(0, 0, window=self.inside, anchor="nw")

        def fit(event: tk.Event) -> None:
            self.canvas.itemconfigure(item, width=event.width)
            self._changed()

        self.canvas.bind("<Configure>", fit)
        self.inside.bind("<Configure>", lambda event: self._changed())

    def scrolled(self) -> float:
        """How far it is scrolled, in a unit that is the same for every size of the interface."""
        top = self.canvas.canvasy(0) if self.hold is None else self.hold
        return top / self.look.px(100)

    def go_back(self, place: float) -> None:
        """Scroll a new column to the ``place`` of the one before."""
        self.hold = place * self.look.px(100)
        self._changed()

    def _changed(self) -> None:
        if self.timer:
            self.after_cancel(self.timer)
        # Count only from a moment with nothing to do, a slow computer may still be building
        self.timer = self.after_idle(self._wait)
        top = self.canvas.canvasy(0) if self.hold is None else self.hold
        self._set_height(max(self.inside.winfo_height(), top + self.canvas.winfo_height()))
        if self.hold is not None:
            self.canvas.yview_scroll(round(self.hold - self.canvas.canvasy(0)), "units")

    def _wait(self) -> None:
        self.timer = self.after(SETTLED, self._settle)

    def _settle(self) -> None:
        self.timer = self.hold = None
        self._set_height(self.inside.winfo_height())

    def _set_height(self, height: float) -> None:
        self.canvas.configure(scrollregion=(0, 0, self.inside.winfo_width(), round(height)))

    def destroy(self) -> None:
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        super().destroy()

    def on_wheel(self, steps: float) -> None:
        self.hold = None
        if self.canvas.yview() != (0.0, 1.0):
            self.canvas.yview_scroll(round(steps * 60), "units")


class Tip:
    """A few words about a thing, shown while the mouse rests on it."""

    def __init__(self, widget: tk.Widget, look: Look, text: str = ""):
        self.widget, self.look, self.text = widget, look, text
        self.at: tuple[int, int] | None = None  # in the widget, or else to the right of it
        self.window: tk.Toplevel | None = None
        self.timer: str | None = None
        widget.bind("<Enter>", lambda event: self._wait(), add=True)
        for event in ("<Leave>", "<Button-1>", "<Destroy>"):
            widget.bind(event, lambda event: self._hide(), add=True)

    def change(self, text: str, at: tuple[int, int]) -> None:
        """For a widget that has many things to explain."""
        if (text, at) != (self.text, self.at):
            self._hide()
            self.text, self.at = text, at
            self._wait()

    def _wait(self) -> None:
        if self.text and not self.timer and not self.window:
            self.timer = self.widget.after(500, self._show)

    def _show(self) -> None:
        self.timer = None
        c, px, widget = self.look.colours, self.look.px, self.widget
        self.window = tk.Toplevel(widget)
        screen.make_borderless(self.window)
        tk.Label(
            self.window, text=self.text, font=self.look.text, background=c.field,
            foreground=c.text, padx=px(8), pady=px(4), highlightthickness=1,
            highlightbackground=c.field,
        ).pack()  # fmt: skip
        x, y = self.at or (widget.winfo_width() + px(4), px(10))
        self.window.geometry(f"+{widget.winfo_rootx() + x}+{widget.winfo_rooty() + y}")
        self.window.update_idletasks()
        screen.round_corners(self.window)
        self.timer = widget.after(TIP_CHECK, self._check, TIP_TIME // TIP_CHECK)

    def _check(self, left: int) -> None:
        """Do not rely on <Leave>: Windows does not always tell when the mouse is gone."""
        widget = self.widget
        x, y = widget.winfo_pointerx() - widget.winfo_rootx(), widget.winfo_pointery()
        y -= widget.winfo_rooty()
        inside = 0 <= x < widget.winfo_width() and 0 <= y < widget.winfo_height()
        self.timer = None
        if inside and left > 0:
            self.timer = widget.after(TIP_CHECK, self._check, left - 1)
        else:
            self._hide()

    def _hide(self) -> None:
        if self.timer:
            self.widget.after_cancel(self.timer)
            self.timer = None
        if self.window:
            self.window.destroy()
            self.window = None


@dataclass(frozen=True)
class Row:
    key: object
    text: str
    note: str = ""
    note_colour: str = ""
    heading: bool = False
    sign: str = ""  # see Look.sign
    hint: str = ""  # what the sign means
    marked: tuple[int, int] = (0, 0)  # letters of the text on another colour


class RowList(tk.Frame):
    """A list of any length. Only the visible rows are drawn."""

    def __init__(
        self,
        parent: tk.Misc,
        look: Look,
        pick: Callable[[object], object] | None = None,
        two_lines: bool = False,
        columns: bool = False,
        background: str = "",
    ):
        self.ground = background or look.colours.side
        super().__init__(parent, background=self.ground)
        self.look, self.pick, self.two_lines, self.columns = look, pick, two_lines, columns
        self.rows: Sequence[Row] = ()
        self.current: object = None
        self.top, self.over = 0, -1
        self.changed: dict[object, float] = {}  # when a row got its new sign
        self.signs: list[tuple[int, Row, int, int]] = []  # the visible ones on the canvas
        self.timer: str | None = None
        self.height = look.px(50 if two_lines else 32)
        self.canvas = tk.Canvas(
            self, background=self.ground, highlightthickness=0, width=1, height=1
        )
        self.bar = ScrollBar(self, look, self._yview)
        self.bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", self._first_size)
        self.tip = Tip(self.canvas, look)
        if pick:
            self.canvas.bind("<Button-1>", self._press)
            self.canvas.bind("<Motion>", self._move)
            self.canvas.bind("<Leave>", lambda event: self._hover(-1))

    def show(self, rows: Sequence[Row], current: object = None) -> None:
        before = {row.key: row.sign for row in self.rows}
        for row in rows:
            if row.sign in MOVES and before.get(row.key, row.sign) != row.sign:
                self.changed[row.key] = monotonic()
        first = self.top // self.height
        seen = [row.key for row in self.rows[first:] if row.key is not None]
        if self.top and seen:  # rows that come above must not push away what is being read
            now = {row.key: index for index, row in enumerate(rows)}
            index = next(i for i, row in enumerate(self.rows) if row.key == seen[0])
            self.top += (now.get(seen[0], index) - index) * self.height
        self.rows, self.current = rows, current
        self.draw()

    def scrolled(self) -> float:
        """How far it is scrolled, in rows."""
        return self.top / self.height

    def go_back(self, place: float) -> None:
        """Scroll a new list to the ``place`` of the one before, not to the current row."""
        self.top = round(place * self.height)
        self.canvas.bind("<Configure>", lambda event: self.draw())

    def reveal(self, key: object) -> None:
        """Mark a row and scroll only as far as needed to see it."""
        self.current = key
        for index, row in enumerate(self.rows):
            if row.key == key:
                y, room = index * self.height, self.canvas.winfo_height()
                self.top = min(max(self.top, y + self.height - room), y)
                break
        self.draw()

    def _first_size(self, event: tk.Event) -> None:
        """A new list starts at the current row. Later sizes only have to be drawn."""
        self.canvas.bind("<Configure>", lambda event: self.draw())
        self.reveal(self.current)

    def _limit(self) -> int:
        return max(len(self.rows) * self.height - self.canvas.winfo_height(), 0)

    def _yview(self, action: str, share: float) -> None:
        self.top = round(share * len(self.rows) * self.height)
        self.draw()

    def on_wheel(self, steps: float) -> None:
        self.top += round(steps * 3 * self.height)
        self.draw()

    def _row_at(self, y: int) -> int:
        index = (y + self.top) // self.height
        return index if 0 <= index < len(self.rows) and not self.rows[index].heading else -1

    def _press(self, event: tk.Event) -> None:
        index = self._row_at(event.y)
        if index >= 0:
            self.pick(self.rows[index].key)

    def _move(self, event: tk.Event) -> None:
        index = self._row_at(event.y)
        self._hover(index)
        x = self.canvas.winfo_width() - self.look.px(14 + SIGN)
        on_sign = index >= 0 and event.x >= x
        y = (index + 1) * self.height - self.top
        self.tip.change(self.rows[index].hint if on_sign else "", (x, y))

    def _hover(self, index: int) -> None:
        if index != self.over:
            self.over = index
            self.draw()

    def draw(self) -> None:
        c, px, canvas = self.look.colours, self.look.px, self.canvas
        self.top = min(max(self.top, 0), self._limit())
        canvas.delete("all")
        canvas["cursor"] = "hand2" if self.over >= 0 else ""
        width, height, side = canvas.winfo_width(), canvas.winfo_height(), px(6)
        self.shapes, self.signs = [], []
        for index in range(self.top // self.height, len(self.rows)):
            y = index * self.height - self.top
            if y >= height:
                break
            row, middle = self.rows[index], y + self.height // 2
            on = row.key == self.current and row.key is not None
            if on or index == self.over:
                fill = mix(self.ground, c.accent, 0.2) if on else c.hover
                size = width - 2 * side, self.height - px(2)
                shape = self.look.rounded(*size, fill, self.ground)
                self.shapes.append(shape)
                canvas.create_image(side, y + px(1), image=shape, anchor="nw")
            font, left = self.look.bold if row.heading else self.look.text, px(14)
            note_colour = row.note_colour or c.quiet
            if self.two_lines and not row.heading:
                text = shorten(row.text, font, width - 2 * left)
                if row.marked[1]:
                    a, b = (left + font.measure(text[:end]) for end in row.marked)
                    canvas.create_rectangle(a, y + px(6), b, y + px(26), width=0, fill=c.found)
                canvas.create_text(left, y + px(16), text=text, font=font, fill=c.text, anchor="w")
                note = shorten(row.note, self.look.small, width - 2 * left)
                canvas.create_text(
                    left, y + px(36), text=note, font=self.look.small, fill=note_colour, anchor="w"
                )
            elif self.columns:
                half = width // 2
                text = shorten(row.text, font, half - left - px(4))
                canvas.create_text(left, middle, text=text, font=font, fill=c.text, anchor="w")
                note = shorten(row.note, font, half - left)
                canvas.create_text(half, middle, text=note, font=font, fill=c.text, anchor="w")
                canvas.create_line(left, y + self.height - 1, width - left, y + self.height - 1,
                                   fill=c.line)  # fmt: skip
            else:
                right = width - left
                if row.sign:
                    item = canvas.create_image(right - px(SIGN) // 2, middle)
                    self.signs.append((item, row, right - px(SIGN) // 2, middle))
                    right -= px(SIGN + 7)
                note = shorten(row.note, font, width // 2)
                canvas.create_text(
                    right, middle, text=note, font=font, fill=note_colour, anchor="e"
                )
                text = shorten(row.text, font, right - left - font.measure(note) - px(8))
                canvas.create_text(left, middle, text=text, font=font, fill=c.text, anchor="w")
        whole = max(len(self.rows) * self.height, 1)
        self.bar.set(str(self.top / whole), str(min((self.top + height) / whole, 1)))
        self._draw_signs()

    def _draw_signs(self) -> None:
        """Only the signs are drawn again while one moves, and nothing when all are at rest."""
        now, moving, self.pictures = monotonic(), False, []
        for item, row, x, y in self.signs:
            share = 1.0
            if row.sign == "working":
                share = now / TURN % 1
                moving = True
            elif row.key in self.changed:
                share = (now - self.changed[row.key]) / MOVES.get(row.sign, 1)
                if share >= 1:
                    share = 1.0
                    del self.changed[row.key]
                else:
                    moving = True
            if row.sign == "review":  # one small jump
                y -= round(self.look.px(5) * sin(pi * share))
            picture = self.look.sign(row.sign, 1 if row.sign == "review" else share)
            self.pictures.append(picture)
            self.canvas.itemconfigure(item, image=picture)
            self.canvas.coords(item, x, y)
        if self.timer:
            self.after_cancel(self.timer)
        self.timer = self.after(40, self._draw_signs) if moving else None

    def destroy(self) -> None:
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        super().destroy()


def shorten(text: str, font, width: int) -> str:
    if font.measure(text) <= width:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if font.measure(text[:middle] + "…") <= width:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip() + "…" if low else ""


class Paragraph(tk.Label):
    """Text that wraps at the width it gets."""

    def __init__(self, parent: tk.Misc, look: Look, text: str = "", colour: str = "", **options):
        super().__init__(
            parent, text=text, font=options.pop("font", look.text), justify="left", anchor="w",
            background=options.pop("background", str(parent["background"])),
            foreground=colour or look.colours.text, **options,
        )  # fmt: skip
        inner = 2 * int(options.get("padx", 0)) + 4
        self.bind("<Configure>", lambda event: self._wrap(event.width - inner))

    def _wrap(self, width: int) -> None:
        if width > 1 and abs(int(str(self["wraplength"])) - width) > 1:
            self["wraplength"] = width


class Card(Rounded):
    """A paragraph on a ground of its own. With ``pick`` it can be chosen."""

    def __init__(self, parent: tk.Misc, look: Look, text: str, pick: Callable | None = None):
        c = look.colours
        super().__init__(parent, look, c.hover, c.edge if pick else "", width=1, height=1)
        label = Paragraph(self, look, text, background=c.hover)
        label.pack(fill="x", padx=look.px(11), pady=look.px(9))
        if pick:
            self.configure(cursor="hand2", takefocus=True)
            for widget in (self, label):
                widget.bind("<Button-1>", lambda event: pick())
            for event in ("<Return>", "<space>"):
                self.bind(event, lambda event: pick())
            self.bind("<Enter>", lambda event: self.paint(c.hover, c.accent))
            self.bind("<Leave>", lambda event: self.paint(c.hover, c.edge))
            follow_keyboard(self, lambda on: self.paint(c.hover, FOCUS if on else c.edge))


class Progress(tk.Canvas):
    """A thin bar for work that takes a while. ``show(None)`` hides it."""

    def __init__(self, parent: tk.Misc, look: Look):
        self.look, self.share = look, None
        self.size = look.px(120), look.px(5)
        super().__init__(
            parent, width=self.size[0], height=self.size[1], highlightthickness=0,
            background=str(parent["background"]),
        )  # fmt: skip

    def show(self, share: float | None) -> None:
        if share == self.share:
            return
        self.share = share
        self.delete("all")
        if share is not None:
            c, (width, height), ground = self.look.colours, self.size, str(self["background"])
            self.track = self.look.rounded(width, height, c.edge, ground, radius=3)
            self.create_image(0, 0, image=self.track, anchor="nw")
            done = max(round(width * share), height)
            self.bar = self.look.rounded(done, height, c.accent, c.edge, radius=3)
            self.create_image(0, 0, image=self.bar, anchor="nw")


class Grip(tk.Frame):
    """The edge of a column. ``on_pull`` gets the distance of the mouse since the start."""

    def __init__(self, parent: tk.Misc, look: Look, side: str):
        c = look.colours
        super().__init__(parent, background=c.side, width=look.px(6), cursor="sb_h_double_arrow")
        self.look, self.side, self.from_x = look, side, 0
        self.on_press: Callable[[], object]
        self.on_pull: Callable[[int], object]
        self.on_release: Callable[[], object]
        self.on_double: Callable[[], object]
        self.edge = tk.Frame(self, background=c.line, cursor="sb_h_double_arrow")
        self._draw(False)
        for widget in (self, self.edge):
            widget.bind("<Enter>", lambda event: self._draw(True))
            widget.bind("<Leave>", lambda event: self._draw(False))
            widget.bind("<Button-1>", self._press)
            widget.bind("<B1-Motion>", lambda event: self.on_pull(event.x_root - self.from_x))
            widget.bind("<ButtonRelease-1>", lambda event: self.on_release())
            widget.bind("<Double-Button-1>", lambda event: self.on_double())

    def _press(self, event: tk.Event) -> None:
        self.from_x = event.x_root
        self.on_press()

    def _draw(self, over: bool) -> None:
        self.edge.configure(background=self.look.colours.accent if over else self.look.colours.line)
        right = self.side == "right"
        self.edge.place(
            relx=int(right), anchor="ne" if right else "nw", relheight=1,
            width=self.look.px(3) if over else 1,
        )  # fmt: skip


class TabBar(tk.Canvas):
    """The open documents. The middle button or the cross closes one, the plus opens another."""

    def __init__(
        self, parent: tk.Misc, look: Look, pick: Callable, close: Callable, more: Callable
    ):
        super().__init__(
            parent, background=look.colours.bar, height=look.px(36), width=1, highlightthickness=0
        )
        self.look, self.pick, self.close, self.more = look, pick, close, more
        self.tabs: Sequence = ()
        self.current: object = None
        self.over: tuple[int, bool] = -1, False  # which tab, and whether on its cross
        self.first = 0  # tabs that are hidden at the left
        self.timer: str | None = None
        self.tip = Tip(self, look)
        self.bind("<Configure>", lambda event: self.draw())
        self.bind("<Button-1>", self._press)
        self.bind("<ButtonRelease-2>", lambda event: self._close(self._at(event.x)[0]))
        self.bind("<Motion>", self._move)
        self.bind("<Leave>", lambda event: self._hover((-1, False)))

    def show(self, tabs: Sequence, current: object) -> None:
        shown = [tab for tab in tabs if tab.path]
        moved = current is not self.current or len(shown) != len(self.tabs)
        self.tabs, self.current = shown, current
        if moved and current in self.tabs:
            index = self.tabs.index(current)
            self.first = min(max(self.first, index + 1 - self._room()), index)
        self.draw()

    def on_wheel(self, steps: float) -> None:
        self.first += 1 if steps > 0 else -1
        self.draw()

    def _room(self) -> int:
        """How many tabs fit without getting narrower than they may."""
        return max((self.winfo_width() - self.look.px(40)) // self.look.px(120), 1)

    def _spans(self) -> dict[int, tuple[int, int]]:
        """From where to where each visible tab goes: as wide as its name, if there is room."""
        px, font = self.look.px, self.look.text
        last = min(len(self.tabs), self.first + self._room())
        needs = {
            index: max(font.measure(self.tabs[index].path.name) + px(14 + 24 + 40), px(120))
            for index in range(self.first, last)
        }
        room, widest = self.winfo_width() - px(40), 0
        for done, need in enumerate(sorted(needs.values())):  # the long ones share what is left
            widest = need
            if need * (len(needs) - done) > room:
                widest = room // (len(needs) - done)
                break
            room -= need
        spans, x = {}, 0
        for index, need in needs.items():
            spans[index] = x, x + max(min(need, widest), px(80))
            x = spans[index][1]
        return spans

    def _at(self, x: int) -> tuple[int, bool]:
        for index, (start, end) in self._spans().items():
            if start <= x < end:
                return index, x >= end - self.look.px(32)
        return -1, False

    def _is_more(self, x: int) -> bool:
        start = max((end for _, end in self._spans().values()), default=0)
        return start <= x < start + self.look.px(40)

    def _press(self, event: tk.Event) -> None:
        index, on_cross = self._at(event.x)
        if self._is_more(event.x):
            self.more()
        elif on_cross:
            self._close(index)
        elif index >= 0 and self.tabs[index] is not self.current:
            self.pick(self.tabs[index])

    def _close(self, index: int) -> None:
        if index >= 0:
            self.close(self.tabs[index])

    def _move(self, event: tk.Event) -> None:
        index, on_cross = self._at(event.x)
        more = self._is_more(event.x)
        self["cursor"] = "hand2" if index >= 0 or more else ""
        self._hover((-2 if more else index, on_cross))
        text, x = "開啟另一份 PDF" if more else "", event.x // self.look.px(40) * self.look.px(40)
        if index >= 0:
            text = "關閉" if on_cross else str(self.tabs[index].path)
            start, end = self._spans()[index]
            x = end - self.look.px(32) if on_cross else start
        self.tip.change(text, (x, self.look.px(40)))

    def _hover(self, over: tuple[int, bool]) -> None:
        if over != self.over:
            self.over = over
            self.draw()

    def draw(self) -> None:
        look, c, px = self.look, self.look.colours, self.look.px
        self.delete("all")
        self.pictures = []
        self.first = min(max(self.first, 0), max(len(self.tabs) - self._room(), 0))
        height, middle, x = px(36), px(19), 0

        def put(where: int, picture: tk.PhotoImage) -> None:
            self.pictures.append(picture)
            self.create_image(where, middle, image=picture)

        moving = False
        for index, (x, end) in self._spans().items():
            tab, width = self.tabs[index], end - x
            on, over = tab is self.current, index == self.over[0]
            ground = c.centre if on else c.hover if over else c.bar
            self.create_rectangle(x, 0, x + width, height, width=0, fill=ground)
            if on:
                self.create_rectangle(x, 0, x + width, px(2), width=0, fill=c.accent)
            self.create_line(x + width - 1, 0, x + width - 1, height, fill=c.line)
            left = x + px(14)
            if tab.running:
                put(left + px(8), look.sign("working", monotonic() / TURN % 1))
                left += px(24)
                moving = True
            if on or over:
                if over and self.over[1]:
                    fill = mix(ground, c.quiet, 0.2)
                    put(x + width - px(18), look.rounded(px(24), px(24), fill, ground, radius=5))
                put(x + width - px(18), look.icon("close", c.text if over else c.quiet, 18))
            ink = c.text if on else c.quiet
            name = shorten(tab.path.name, look.text, x + width - px(34) - left)
            self.create_text(left, middle, text=name, font=look.text, fill=ink, anchor="w")
            x = end
        if self.over[0] == -2:
            put(x + px(20), look.rounded(px(28), px(28), c.hover, c.bar, radius=5))
        put(x + px(20), look.icon("plus", c.quiet, 20))
        if self.timer:
            self.after_cancel(self.timer)
        self.timer = self.after(50, self.draw) if moving else None

    def destroy(self) -> None:
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        super().destroy()


def line(parent: tk.Misc, look: Look, side: str) -> tk.Frame:
    across = side in ("top", "bottom")
    rule = tk.Frame(parent, background=look.colours.line, **{"height" if across else "width": 1})
    rule.pack(side=side, fill="x" if across else "y")
    return rule
