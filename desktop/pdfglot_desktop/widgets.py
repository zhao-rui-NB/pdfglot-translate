"""Flat controls drawn in the colours of a Look."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .look import Look


class Button(tk.Label):
    """``primary`` is filled, all others have an outline. Works with Tab and the space key."""

    def __init__(
        self,
        parent: tk.Misc,
        look: Look,
        text: str,
        command: Callable[[], object],
        primary: bool = False,
        colour: str | None = None,
        height: int = 38,
    ):
        c = look.colours
        self.look, self.command, self.primary = look, command, primary
        self.enabled = True
        self.base = c.accent if primary else str(parent["background"])
        self.ink = c.on_accent if primary else colour or c.text
        blank = tk.PhotoImage(master=parent)  # makes the height count in pixels
        super().__init__(
            parent, text=text, font=look.bold if primary else look.text, image=blank,
            compound="center", height=look.px(height), padx=look.px(12), background=self.base,
            foreground=self.ink, borderwidth=0, highlightthickness=1, takefocus=True,
            highlightbackground=c.accent if primary else c.edge, highlightcolor="#e08a1e",
        )  # fmt: skip
        self.blank = blank
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Button-1>", lambda event: self.focus_set())
        for key in ("<space>", "<Return>"):
            self.bind(key, lambda event: self.press())
        self.bind("<Enter>", lambda event: self._colour(over=True))
        self.bind("<Leave>", lambda event: self._colour(over=False))

    def _release(self, event: tk.Event) -> None:
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.press()

    def press(self) -> None:
        if self.enabled:
            self.command()

    def _colour(self, over: bool) -> None:
        over = over and self.enabled and not self.primary
        self["background"] = self.look.colours.hover if over else self.base

    def enable(self, enabled: bool) -> None:
        self.enabled = enabled
        c = self.look.colours
        quiet = str(self.master["background"])
        self.configure(
            background=self.base if enabled else quiet,
            foreground=self.ink if enabled else c.quiet,
            highlightbackground=c.accent if self.primary and enabled else c.edge,
        )


class Segments(tk.Frame):
    """A few choices side by side, of which one is on."""

    def __init__(
        self,
        parent: tk.Misc,
        look: Look,
        choices: Sequence[tuple[str, str]],
        current: str,
        command: Callable[[str], object],
        height: int = 34,
    ):
        super().__init__(parent, background=look.colours.edge)
        self.look, self.command = look, command
        self.labels: dict[str, Button] = {}
        base = str(parent["background"])
        for column, (value, text) in enumerate(choices):
            holder = tk.Frame(self, background=base)
            button = Button(holder, look, text, lambda v=value: self._pick(v), height=height)
            button.configure(highlightbackground=base, padx=look.px(8))
            button.pack(fill="both", expand=True)
            last = column == len(choices) - 1
            holder.grid(row=0, column=column, sticky="nsew", pady=1, padx=(1, int(last)))
            self.columnconfigure(column, weight=1)
            self.labels[value] = button
        self.show(current)

    def _pick(self, value: str) -> None:
        self.show(value)
        self.command(value)

    def show(self, current: str) -> None:
        c = self.look.colours
        for value, button in self.labels.items():
            on = value == current
            button.primary = on
            button.base = c.accent if on else str(button.master["background"])
            button.configure(background=button.base, foreground=c.on_accent if on else c.text)


class Field(tk.Entry):
    def __init__(self, parent: tk.Misc, look: Look, value: str, done: Callable, **options):
        c = look.colours
        super().__init__(
            parent, font=look.text, background=c.field, foreground=c.text, relief="flat",
            insertbackground=c.text, highlightthickness=1, highlightbackground=c.edge,
            highlightcolor=c.accent, borderwidth=look.px(7), selectbackground=c.accent,
            selectforeground=c.on_accent, **options,
        )  # fmt: skip
        self.insert(0, value)
        self.value, self.done = value, done
        self.bind("<Return>", lambda event: self._done())
        self.bind("<FocusOut>", lambda event: self._done())

    def _done(self) -> None:
        if self.get() != self.value:
            self.value = self.get()
            self.done(self.value)


class Choice(Button):
    """A field that opens a menu."""

    def __init__(
        self,
        parent: tk.Misc,
        look: Look,
        choices: Sequence[tuple[str, str]],
        current: str,
        command: Callable[[str], object],
    ):
        super().__init__(parent, look, dict(choices).get(current, current), self._open)
        c = look.colours
        self.base = c.field
        self.configure(background=c.field, anchor="w", justify="left")
        arrow = tk.Label(self, image=look.icon("down", c.quiet, 16), background=c.field, bd=0)
        arrow.place(relx=1, rely=0.5, x=-look.px(4), anchor="e")
        arrow.bind("<Button-1>", lambda event: self.press())
        self.menu = tk.Menu(
            self, tearoff=False, font=look.text, background=c.field, foreground=c.text,
            activebackground=c.accent, activeforeground=c.on_accent, borderwidth=0,
        )  # fmt: skip
        for value, text in choices:
            self.menu.add_command(label=text, command=lambda v=value: command(v))

    def _open(self) -> None:
        self.menu.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())


class ScrollBar(tk.Canvas):
    """A plain bar without arrows. Hidden while everything is visible."""

    def __init__(self, parent: tk.Misc, look: Look, command: Callable, across: bool = False):
        self.look, self.command, self.across = look, command, across
        size = {"height" if across else "width": look.px(11)}
        super().__init__(parent, background=str(parent["background"]), highlightthickness=0, **size)
        self.first, self.last, self.held = 0.0, 1.0, None
        self.thumb = self.create_rectangle(0, 0, 0, 0, width=0, fill=look.colours.thumb)
        self.bind("<Configure>", lambda event: self._draw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)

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
        a, b = self.look.px(2), thick - self.look.px(2)
        box = (start, a, start + size, b) if self.across else (a, start, b, start + size)
        self.coords(self.thumb, *(0, 0, 0, 0) if hidden else box)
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
    """A column of controls that scrolls if the window is too low. Put them into ``inside``."""

    def __init__(self, parent: tk.Misc, look: Look, background: str):
        super().__init__(parent, background=background)
        self.canvas = tk.Canvas(
            self, background=background, highlightthickness=0, width=1, yscrollincrement=1
        )
        self.bar = ScrollBar(self, look, self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inside = tk.Frame(self.canvas, background=background)
        item = self.canvas.create_window(0, 0, window=self.inside, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(item, width=e.width))
        self.inside.bind(
            "<Configure>", lambda e: self.canvas.configure(scrollregion=(0, 0, e.width, e.height))
        )

    def on_wheel(self, steps: float) -> None:
        if self.canvas.yview() != (0.0, 1.0):
            self.canvas.yview_scroll(round(steps * 60), "units")


@dataclass(frozen=True)
class Row:
    key: object
    text: str
    note: str = ""
    note_colour: str = ""
    heading: bool = False


class RowList(tk.Frame):
    """A list of any length. Only the visible rows are drawn."""

    def __init__(
        self,
        parent: tk.Misc,
        look: Look,
        pick: Callable[[object], object] | None = None,
        two_lines: bool = False,
        columns: bool = False,
    ):
        c = look.colours
        super().__init__(parent, background=c.side)
        self.look, self.pick, self.two_lines, self.columns = look, pick, two_lines, columns
        self.rows: Sequence[Row] = ()
        self.current: object = None
        self.top, self.over = 0, -1
        self.height = look.px(50 if two_lines else 32)
        self.canvas = tk.Canvas(self, background=c.side, highlightthickness=0, width=1, height=1)
        self.bar = ScrollBar(self, look, self._yview)
        self.bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda event: self.draw())
        if pick:
            self.canvas.bind("<Button-1>", self._press)
            self.canvas.bind("<Motion>", lambda event: self._hover(self._row_at(event.y)))
            self.canvas.bind("<Leave>", lambda event: self._hover(-1))

    def show(self, rows: Sequence[Row], current: object = None) -> None:
        self.rows, self.current = rows, current
        self.draw()

    def reveal(self, key: object) -> None:
        """Mark a row and scroll only as far as needed to see it."""
        self.current = key
        for index, row in enumerate(self.rows):
            if row.key == key:
                y, room = index * self.height, self.canvas.winfo_height()
                self.top = min(max(self.top, y + self.height - room), y)
                break
        self.draw()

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

    def _hover(self, index: int) -> None:
        if index != self.over:
            self.over = index
            self.draw()

    def draw(self) -> None:
        c, px, canvas = self.look.colours, self.look.px, self.canvas
        self.top = min(max(self.top, 0), self._limit())
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        for index in range(self.top // self.height, len(self.rows)):
            y = index * self.height - self.top
            if y >= height:
                break
            row, middle = self.rows[index], y + self.height // 2
            if index == self.over or (row.key == self.current and row.key is not None):
                canvas.create_rectangle(0, y, width, y + self.height, width=0, fill=c.hover)
            font, left = self.look.bold if row.heading else self.look.text, px(14)
            note_colour = row.note_colour or c.quiet
            if self.two_lines and not row.heading:
                text = shorten(row.text, font, width - 2 * left)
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
                note = shorten(row.note, font, width // 2)
                canvas.create_text(
                    width - left, middle, text=note, font=font, fill=note_colour, anchor="e"
                )
                text = shorten(row.text, font, width - 2 * left - font.measure(note) - px(8))
                canvas.create_text(left, middle, text=text, font=font, fill=c.text, anchor="w")
        whole = max(len(self.rows) * self.height, 1)
        self.bar.set(str(self.top / whole), str(min((self.top + height) / whole, 1)))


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


def line(parent: tk.Misc, look: Look, side: str) -> tk.Frame:
    across = side in ("top", "bottom")
    rule = tk.Frame(parent, background=look.colours.line, **{"height" if across else "width": 1})
    rule.pack(side=side, fill="x" if across else "y")
    return rule
