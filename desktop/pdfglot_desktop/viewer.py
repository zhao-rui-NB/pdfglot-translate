"""The pages, original and translation side by side.

Joined, every original and its translation are one wide sheet in one canvas, and moving it leads
from one to the other. In step, each side has a canvas of its own that shows the same place.
"""

from __future__ import annotations

import tkinter as tk
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path
from time import perf_counter

from PIL import Image, ImageChops, ImageStat, ImageTk

from pdfglot.session import BlockView

from .find import Rect
from .look import (
    CHANGED,
    FAILED,
    FOUND,
    FOUND_NOW,
    KEPT,
    SELECTED,
    TRANSLATED,
    Look,
    mix,
)
from .render import Job, Renderer
from .search import Hit
from .widgets import ScrollBar

ORIGINAL, TRANSLATION = "original", "translation"
JOINED, IN_STEP = "joined", "step"
BOTH = ORIGINAL, TRANSLATION
SIDES = {JOINED: BOTH, IN_STEP: BOTH, ORIGINAL: (ORIGINAL,), TRANSLATION: (TRANSLATION,)}
ZOOMS = (0.25, 0.33, 0.5, 0.67, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0)
POINT = 96 / 72  # pixels at 100 %
SMALLEST, LARGEST = 0.25, 4.0  # zoom
# Tk takes pictures only in one piece, and a large one stops the window for a tenth of a second.
# So pages are shown in tiles, and only as many are made at a time as nobody notices.
TILE = 512, 256
BUDGET = 0.010  # seconds
WIDEST = 900  # a page that fits the window does not get wider than this


@dataclass
class PageData:
    version: int = 0
    data: bytes | None = None  # the translated page as a PDF, None: nothing translated yet
    views: list[BlockView] = field(default_factory=list)


@dataclass
class Position:
    """What is shown. It survives when the window is built again."""

    mode: str = JOINED
    zoom: float | None = None  # None: as wide as the window
    page: int = 1
    share: float = 0.0  # how much of the page is above the window
    across: float = 0.5  # what is in the middle of the window, 0 is the left end, 1 the right
    selected: tuple[int, str] | None = None


class Viewer(tk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        look: Look,
        source: Path,
        frames: list[tuple[float, float, float, float]],
        pages: dict[int, PageData],
        position: Position,
        marks: bool,
        renderer: Renderer,
        on_pick: Callable[[int, str], object],
        on_move: Callable[[], object],
    ):
        super().__init__(parent, background=look.colours.line)
        self.look, self.source, self.frames, self.pages = look, source, frames, pages
        self.position, self.marks, self.renderer = position, marks, renderer
        self.on_pick, self.on_move = on_pick, on_move
        self.images: dict[tuple, Image.Image] = {}  # whole pages from the renderer
        self.latest: dict[tuple[str, int], tuple] = {}  # last image of a page, until a new one
        self.tiles: dict[tuple, ImageTk.PhotoImage] = {}
        self.shown: dict[tuple, tuple] = {}  # last tile at a place, until a new one is made
        self.tiler: str | None = None
        self.query, self.hit = "", None  # words to mark, and the one place that matters now
        self.found: dict[tuple, list[list[Rect]]] = {}  # places of the words on a page
        self.to_reveal = False  # the page of the hit has to be read first
        self.over: tuple[int, str] | None = None
        self.tops: list[int] = []
        self.canvases: list[tk.Canvas] = []
        self.resizing: str | None = None
        self.pulling = False
        self.down = ScrollBar(self, look, self._yview, ground=look.colours.centre)
        self.across = ScrollBar(self, look, self._xview, True, look.colours.centre)
        self.down.grid(row=0, column=2, sticky="ns")
        self.across.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.rowconfigure(0, weight=1)
        self._make_canvases()
        self.bind("<Configure>", self._resized)

    def _make_canvases(self) -> None:
        for canvas in self.canvases:
            canvas.destroy()
        self.canvases = []
        count = 1 if self.joined else len(self.sides)
        for column in (0, 1):
            used = column < count
            self.columnconfigure(column, weight=int(used), uniform="side" if used else "")
        for column in range(count):
            canvas = tk.Canvas(
                self, background=self.look.colours.centre, highlightthickness=0, width=1, height=1,
                xscrollincrement=1, yscrollincrement=1, takefocus=True,
            )  # fmt: skip
            canvas.grid(row=0, column=column, sticky="nsew", padx=(column, 0))  # a line between
            canvas.bind("<Button-1>", self._press)
            canvas.bind("<Button-2>", self._press)
            canvas.bind("<B1-Motion>", self._drag)
            canvas.bind("<B2-Motion>", self._drag)
            canvas.bind("<ButtonRelease-1>", lambda event: self._release(event, True))
            canvas.bind("<ButtonRelease-2>", lambda event: self._release(event, False))
            canvas.bind("<Motion>", lambda event: self._set_over(self._find(event)))
            canvas.bind("<Leave>", lambda event: self._set_over(None))
            for key, share in (("Next", 0.9), ("space", 0.9), ("Prior", -0.9), ("Down", 0.1),
                               ("Up", -0.1)):  # fmt: skip
                canvas.bind(f"<{key}>", lambda event, s=share: self.scroll(s))
            canvas.bind("<Home>", lambda event: self.go_to(1))
            canvas.bind("<End>", lambda event: self.go_to(len(self.frames)))
            self.canvases.append(canvas)
        self.canvas = self.canvases[0]  # to ask where things are
        self.canvas.configure(xscrollcommand=self._scrolled_across, yscrollcommand=self.down.set)

    # ------------------------------------------------------------ geometry

    @property
    def sides(self) -> tuple[str, ...]:
        return SIDES[self.position.mode]

    @property
    def joined(self) -> bool:
        return self.position.mode == JOINED

    def _canvas(self, side: str) -> tk.Canvas:
        return self.canvas if self.joined else self.canvases[self.sides.index(side)]

    def _side(self, event: tk.Event, number: int) -> str:
        """The side of the page that the mouse is on."""
        if self.joined:
            seam = self._left(number, TRANSLATION)
            return TRANSLATION if self.canvas.canvasx(event.x) >= seam else ORIGINAL
        return self.sides[self.canvases.index(event.widget)]

    def _size(self, number: int) -> tuple[int, int]:
        x0, top, x1, bottom = self.frames[number - 1]
        return round((x1 - x0) * self.scale), round((bottom - top) * self.scale)

    def _resized(self, event: tk.Event) -> None:
        """While an edge is being pulled, wait until it rests."""
        if self.resizing:
            self.after_cancel(self.resizing)
        self.resizing = self.after(80 if self.tops else 1, self.arrange)

    def destroy(self) -> None:
        if self.resizing:
            self.after_cancel(self.resizing)
            self.resizing = None
        if self.tiler:
            self.after_cancel(self.tiler)
            self.tiler = None
        super().destroy()

    def arrange(self) -> None:
        """Work out where every page is, and stay at the same place of the document."""
        self.resizing = None
        self.update_idletasks()
        px, width = self.look.px, self.canvas.winfo_width()
        if width < px(50):
            return
        self.pad, self.label = px(16), px(26)
        usual = Counter(round(x1 - x0) for x0, _, x1, _ in self.frames).most_common(1)[0][0]
        if self.position.zoom:
            self.scale = self.position.zoom * POINT * self.look.monitor
        else:
            room = (width - 2 * self.pad) / self._halves()
            self.scale = max(min(room, px(WIDEST)), px(120)) / usual
        self.tops, y, widest = [], self.pad, 0
        for number in range(1, len(self.frames) + 1):
            self.tops.append(y)
            page_width, height = self._size(number)
            widest = max(widest, page_width * self._halves())
            y += self.label + height + self.pad
        self.whole, self.height = max(widest + 2 * self.pad, width), y
        for canvas in self.canvases:
            canvas.configure(scrollregion=(0, 0, self.whole, y))
        self._xview("moveto", str(max(self.position.across - width / self.whole / 2, 0)))
        self._move_to(self.position.page, self.position.share)

    def _scrolled_across(self, first: str, last: str) -> None:
        self.across.set(first, last)
        if float(last) - float(first) < 0.9999:
            self.across.grid()
        else:
            self.across.grid_remove()

    def _halves(self) -> int:
        """How many pages lie side by side in one canvas."""
        return 2 if self.joined else 1

    def _left(self, number: int, side: str = ORIGINAL) -> int:
        width = self._size(number)[0]
        left = (self.whole - width * self._halves()) // 2
        return left + width if self.joined and side == TRANSLATION else left

    def _move_to(self, number: int, share: float) -> None:
        y = self.tops[number - 1] + share * (self.label + self._size(number)[1])
        self._yview("moveto", str((y - self.pad / 2) / self.height))

    def _moved(self) -> None:
        y = self.canvas.canvasy(0) + self.pad / 2
        number = max(bisect_right(self.tops, y), 1)
        whole = self.label + self._size(number)[1]
        self.position.page = number
        self.position.share = min(max((y - self.tops[number - 1]) / whole, 0), 1)
        self.draw()
        self.on_move()

    def _yview(self, *where: str) -> None:
        for canvas in self.canvases:
            canvas.yview(*where)
        self._moved()

    def _xview(self, *where: str) -> None:
        for canvas in self.canvases:
            canvas.xview(*where)
        self.position.across = sum(self.canvas.xview()) / 2

    def visible(self) -> list[int]:
        """The numbers of the pages in the window, the one in the middle first."""
        if not self.tops:
            return []
        top, height = self.canvas.canvasy(0), self.canvas.winfo_height()
        first = max(bisect_right(self.tops, top), 1)
        last = max(bisect_right(self.tops, top + height), first)
        middle = max(bisect_right(self.tops, top + height / 2), 1)
        return sorted(range(first, last + 1), key=lambda n: abs(n - middle))

    # ------------------------------------------------------------ moving around

    def on_wheel(self, steps: float) -> None:
        self.to_reveal = False
        self._yview("scroll", str(round(steps * self.look.px(100))), "units")

    def on_side_wheel(self, steps: float) -> None:
        self._xview("scroll", str(round(steps * self.look.px(100))), "units")

    def scroll(self, share: float) -> None:
        self._yview("scroll", str(round(share * self.canvas.winfo_height())), "units")

    def go_to(self, number: int) -> None:
        self._move_to(number, 0)

    def set_mode(self, mode: str) -> None:
        """Change what is shown, and stay at the same place of the page."""
        was_joined, self.position.mode = self.joined, mode
        if was_joined and not self.joined:
            self.position.across = self.position.across * 2 % 1
        elif self.joined and not was_joined:
            self.position.across /= 2
        self._make_canvases()
        self.arrange()

    def zoom(self, direction: int, at: tuple[int, int] | None = None) -> None:
        """One step larger or smaller, 0 fits the pages to the window again.

        The point ``at`` of the canvas stays where it is, or else the middle.
        """
        if not self.tops:
            return
        now = self.percent / 100
        if direction > 0:
            self.zoom_to(next((z for z in ZOOMS if z > now * 1.01), ZOOMS[-1]), at)
        elif direction < 0:
            self.zoom_to(next((z for z in reversed(ZOOMS) if z < now * 0.99), now), at)
        else:
            self.position.zoom = None
            self.arrange()

    def zoom_to(self, zoom: float, at: tuple[int, int] | None = None) -> None:
        if not self.tops:
            return
        before = self.scale
        # A page that fits into a small window may be smaller than the smallest zoom
        self.position.zoom = min(max(zoom, min(SMALLEST, before)), LARGEST)
        x, y = at or (self.canvas.winfo_width() // 2, self.canvas.winfo_height() // 2)
        # The point on the page, in units of the PDF
        whole_x, whole_y = self.canvas.canvasx(x), self.canvas.canvasy(y)
        number = max(bisect_right(self.tops, whole_y), 1)
        a = (whole_x - self._left(number)) / before
        b = (whole_y - self.tops[number - 1] - self.label) / before
        self.arrange()
        left = self._left(number) + a * self.scale - x
        top = self.tops[number - 1] + self.label + b * self.scale - y
        self._xview("moveto", str(max(left, 0) / self.whole))
        self._yview("moveto", str(max(top, 0) / self.height))

    @property
    def percent(self) -> int:
        return round(100 * self.scale / POINT / self.look.monitor) if self.tops else 100

    def select(self, number: int, name: str, reveal: bool = False) -> None:
        self.position.selected = number, name
        view = self._view(number, name)
        if reveal and view and self.tops:
            self._reveal_down(number, view.box[1] - self.frames[number - 1][1])
            self._reveal_across(number, view)
        self.draw()

    def _reveal_down(self, number: int, y: float) -> None:
        """Scroll if a height on the page, in points, is not well inside the window."""
        y = self.tops[number - 1] + self.label + round(y * self.scale)
        top, height = self.canvas.canvasy(0), self.canvas.winfo_height()
        if not top + self.label < y < top + 0.8 * height:
            whole = self.label + self._size(number)[1]
            self._move_to(number, (y - 0.3 * height - self.tops[number - 1]) / whole)

    def _reveal_across(self, number: int, view: BlockView) -> None:
        """Move sideways if the start of the block is not visible on any side."""
        first, width = self.canvas.canvasx(0), self.canvas.winfo_width()
        for side in self.sides:
            offset = (self._box(view, side)[0] - self.frames[number - 1][0]) * self.scale
            x = self._left(number, side) + offset
            if first <= x < first + 0.8 * width:
                return
        self._xview("moveto", str(max(x - 0.2 * width, 0) / self.whole))

    # ------------------------------------------------------------ words that were searched

    def mark(self, query: str, hit: Hit | None, reveal: bool = False) -> None:
        """Give words another colour on all pages, and go to one of the places."""
        if query != self.query:
            self.found.clear()
        self.query, self.hit, self.to_reveal = query, hit, reveal and hit is not None
        if self.to_reveal and self.tops and not self._reveal_hit():
            if hit.page not in self.visible():
                self.go_to(hit.page)
        self.draw()

    def _reveal_hit(self) -> bool:
        """Return whether the place is known already."""
        hit = self.hit
        boxes = [box for box, now in self._marks(hit.page, hit.side) if now]
        if not boxes:
            return False
        self.to_reveal = False
        self._reveal_down(hit.page, boxes[0][1])
        left = self._left(hit.page, hit.side) + boxes[0][0] * self.scale
        right = left + (boxes[0][2] - boxes[0][0]) * self.scale
        first, width = self.canvas.canvasx(0), self.canvas.winfo_width()
        if not first <= left <= right <= first + width:
            self._xview("moveto", str(max(left - 0.3 * width, 0) / self.whole))
        return True

    def _shown(self, number: int, side: str) -> tuple[str, int, int]:
        """What is on this side: an untranslated page shows the original."""
        page = self.pages.get(number)
        if side == TRANSLATION and page and page.data:
            return TRANSLATION, number, page.version
        return ORIGINAL, number, 0

    def _marks(self, number: int, side: str) -> list[tuple[Rect, bool]]:
        """The boxes to colour on a page, and whether each belongs to the current place."""
        shown = self._shown(number, side)
        places = self.found.get(shown)
        if not self.query or places is None:
            return []
        now = self._current(number, side, places) if shown[0] == side else []
        marks = [(box, False) for place in places if place not in now for box in place]
        return marks + [(box, True) for place in now for box in place]

    def _current(self, number: int, side: str, places: list[list[Rect]]) -> list[list[Rect]]:
        hit = self.hit
        if not hit or (hit.page, hit.side) != (number, side):
            return []
        if side == TRANSLATION:  # it was counted in its block
            view = self._view(number, hit.block)
            if not view or not view.placed:
                return []
            left, top = self.frames[number - 1][:2]
            x0, y0, x1, y1 = view.placed
            block = x0 - left - 2, y0 - top - 2, x1 - left + 2, y1 - top + 2
            places = [place for place in places if place and _is_in(place[0], block)]
            if hit.index >= len(places):  # set in a way that cannot be read from the page
                return [[block]]
        return places[hit.index : hit.index + 1]

    # ------------------------------------------------------------ blocks

    def _view(self, number: int, name: str) -> BlockView | None:
        page = self.pages.get(number)
        return next((v for v in page.views if v.id == name), None) if page else None

    def _find(self, event: tk.Event) -> tuple[int, str] | None:
        """The smallest block at the mouse, so that a cell is found before its table."""
        if not self.tops:
            return None
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        number = max(bisect_right(self.tops, y), 1)
        page, frame = self.pages.get(number), self.frames[number - 1]
        side = self._side(event, number)
        a = (x - self._left(number, side)) / self.scale + frame[0]
        b = (y - self.tops[number - 1] - self.label) / self.scale + frame[1]
        found = []
        for view in page.views if page else ():
            box = self._box(view, side)
            if box[0] - 3 <= a <= box[2] + 3 and box[1] - 2 <= b <= box[3] + 2:
                found.append(((box[2] - box[0]) * (box[3] - box[1]), view.id))
        return (number, min(found)[1]) if found else None

    @staticmethod
    def _box(view: BlockView, side: str) -> tuple[float, float, float, float]:
        return view.placed if side == TRANSLATION and view.placed else view.box

    def _press(self, event: tk.Event) -> None:
        event.widget.focus_set()
        self.pulling, self.to_reveal = True, False
        self.held = event.x, event.y, self.canvas.canvasx(0), self.canvas.canvasy(0)
        self.dragged = False

    def _drag(self, event: tk.Event) -> None:
        """Move the pages with the mouse, like a sheet of paper."""
        x, y, left, top = self.held
        far = max(abs(event.x - x), abs(event.y - y)) > self.look.px(4)
        if far and not self.dragged:
            self.dragged = True
            event.widget["cursor"] = "fleur"
        if self.dragged:
            self._xview("moveto", str(max(left + x - event.x, 0) / self.whole))
            self._yview("moveto", str(max(top + y - event.y, 0) / self.height))

    def _release(self, event: tk.Event, choose: bool) -> None:
        """A press without a movement chooses a block."""
        self.pulling = False
        event.widget["cursor"] = "hand2" if self.over else ""
        found = choose and not self.dragged and self._find(event)
        if found:
            self.on_pick(*found)

    def _set_over(self, found: tuple[int, str] | None) -> None:
        if found != self.over:
            self.over = found
            for canvas in self.canvases:
                canvas["cursor"] = "hand2" if found else ""
            self.draw()

    # ------------------------------------------------------------ drawing

    def draw(self) -> None:
        if not self.tops:
            return
        for canvas in self.canvases:
            canvas.delete("all")
        self.deadline, self.late = perf_counter() + BUDGET, False
        self.marked: dict[tuple[int, str], list[tuple[Rect, bool]]] = {}
        if self.query:
            near = self.visible_near(self.canvas.winfo_height())
            self.marked = {(n, side): self._marks(n, side) for n in near for side in self.sides}
        jobs, visible = [], self.visible()
        for number in visible:
            for canvas in self.canvases:
                self._draw_shadow(number, canvas)
            for side in self.sides:
                self._draw_page(number, side, jobs)
        small = max(self._size(visible[0])) < 2000
        for step in (1, 2) if small else (1,):  # the next ones, to be ready
            for number in (max(visible) + step, min(visible) - step):
                if 1 <= number <= len(self.frames):
                    for side in self.sides:
                        self._image(number, side, jobs)
        margin = 3 if small else 1
        near = range(min(visible) - margin, max(visible) + margin + 1)
        for known in (self.images, self.found):
            for key in [key for key in known if key[1] not in near]:
                del known[key]
        self.renderer.want(jobs)
        self._make_tiles_later(5 if self.late else 30)

    def _image(self, number: int, side: str, jobs: list[Job]) -> tuple | None:
        """The key of the best image there is: the right one, or else the last one."""
        shown = self._shown(number, side)
        translated = shown[0] == TRANSLATION
        source = self.pages[number].data if translated else self.source
        index = 0 if translated else number - 1
        if self.query and shown not in self.found:
            key = *shown, self.query, id(self.latest)
            jobs.append(Job(key, source, index, self.scale, self.query))
        key = *shown, round(self.scale, 4), id(self.latest)  # of this viewer
        if key in self.images:
            self.latest[side, number] = key
            return key
        jobs.append(Job(key, source, index, self.scale))
        old = self.latest.get((side, number))
        return old if old in self.images else None

    def _places(self, number: int, side: str, more: int = 0) -> Iterator[tuple[int, int]]:
        """Column and row of the tiles in the window, and ``more`` pixels above and below it."""
        canvas, (width, height) = self._canvas(side), self._size(number)
        left = canvas.canvasx(0) - self._left(number, side)
        top = canvas.canvasy(0) - self.tops[number - 1] - self.label
        right = min(left + canvas.winfo_width(), width)
        bottom = min(top + canvas.winfo_height() + more, height)
        left, top = max(left, 0), max(top - more, 0)
        if left < right and top < bottom:
            for row in range(int(top // TILE[1]), ceil(bottom / TILE[1])):
                for column in range(int(left // TILE[0]), ceil(right / TILE[0])):
                    yield column, row

    def _tile(self, number: int, side: str, image: tuple, at: tuple[int, int]) -> tuple:
        """The key of a tile, which is made if there is still time for it."""
        marks = tuple(self._marks_at(number, side, at))
        key = image, round(self.scale, 4), at, marks
        place = side, number, round(self.scale, 4), at
        if key not in self.tiles:
            if perf_counter() > self.deadline:
                self.late = True
                return self.shown.get(place, key)
            picture = _coloured(self._cut(number, image, at), marks)
            self.tiles[key] = ImageTk.PhotoImage(picture, master=self)
        self.shown[place] = key
        return key

    def _marks_at(self, number: int, side: str, at: tuple[int, int]) -> Iterator[tuple]:
        """The marks on a tile, in its pixels."""
        for box, now in self.marked.get((number, side), ()):
            a, b, c, d = (round(value * self.scale) for value in box)
            x, y = at[0] * TILE[0], at[1] * TILE[1]
            left, top = max(a - 1 - x, 0), max(b - y, 0)
            right, bottom = min(c + 1 - x, TILE[0]), min(d - y, TILE[1])
            if left < right and top < bottom:
                yield left, top, right, bottom, now

    def _cut(self, number: int, key: tuple, at: tuple[int, int]) -> Image.Image:
        """Part of an image. One with another scale is stretched, until the sharp one is there."""
        (width, height), image = self._size(number), self.images[key]
        x0, y0 = at[0] * TILE[0], at[1] * TILE[1]
        x1, y1 = min(x0 + TILE[0], width), min(y0 + TILE[1], height)
        if key[3] == round(self.scale, 4):
            return image.crop((x0, y0, x1, y1))
        a, b = image.width / width, image.height / height
        box = x0 * a, y0 * b, min(x1 * a, image.width), min(y1 * b, image.height)
        return image.resize((x1 - x0, y1 - y0), Image.Resampling.BILINEAR, box)

    def _make_tiles_later(self, wait: int) -> None:
        if self.tiler:
            self.after_cancel(self.tiler)
        self.tiler = self.after(wait, self._make_tiles)

    def _make_tiles(self) -> None:
        """Finish what was too much for one drawing, then get ready above and below the window."""
        self.tiler = None
        if self.late:
            self.draw()
            return
        more, wanted = self.canvas.winfo_height(), set()
        self.deadline = perf_counter() + BUDGET / 2
        for number in self.visible_near(more):
            for side in self.sides:
                image = self.latest.get((side, number))
                if image in self.images:
                    for at in self._places(number, side, more):
                        wanted.add(self._tile(number, side, image, at))
        if self.late:
            self.late = False
            self._make_tiles_later(10)
        else:  # everything is there, so the rest can go
            self.tiles = {key: tile for key, tile in self.tiles.items() if key in wanted}
            self.shown = {place: key for place, key in self.shown.items() if key in wanted}

    def visible_near(self, more: int) -> list[int]:
        top, height = self.canvas.canvasy(0), self.canvas.winfo_height()
        first = max(bisect_right(self.tops, top - more), 1)
        last = max(bisect_right(self.tops, top + height + more), first)
        return sorted(range(first, last + 1), key=lambda n: abs(n - self.position.page))

    def _draw_shadow(self, number: int, canvas: tk.Canvas) -> None:
        left, top = self._left(number), self.tops[number - 1] + self.label
        width, height = self._size(number)
        width *= self._halves()
        for grow, share in ((3, 0.05), (2, 0.1), (1, 0.2)):
            canvas.create_rectangle(
                left - grow, top - grow + 1, left + width + grow, top + height + grow + 1, width=0,
                fill=mix(self.look.colours.centre, "#000000", share),
            )  # fmt: skip

    def _draw_page(self, number: int, side: str, jobs: list[Job]) -> None:
        look, canvas = self.look, self._canvas(side)
        left, top = self._left(number, side), self.tops[number - 1]
        width, height = self._size(number)
        title = "原文" if side == ORIGINAL else "譯文"
        page = self.pages.get(number)
        if side == TRANSLATION and not (page and page.data):
            title += "，還沒翻譯"
        canvas.create_text(left, top + self.label / 2, text=f"第 {number} 頁　{title}",
                           font=look.text, fill=look.colours.quiet, anchor="w")  # fmt: skip
        top += self.label
        canvas.create_rectangle(left, top, left + width, top + height, width=0, fill="white")
        image = self._image(number, side, jobs)
        for at in self._places(number, side) if image else ():
            tile = self.tiles.get(self._tile(number, side, image, at))
            if tile:
                x, y = left + at[0] * TILE[0], top + at[1] * TILE[1]
                canvas.create_image(x, y, image=tile, anchor="nw")
        if self.joined and side == TRANSLATION:
            canvas.create_line(left, top, left, top + height, fill="#d5d8dd")
        for view in page.views if page else ():
            self._draw_mark(view, side, left, top)
        for (x0, y0, x1, y1), now in self.marked.get((number, side), ()):
            if now:  # a small page needs more than a colour
                canvas.create_rectangle(
                    left + x0 * self.scale - 3, top + y0 * self.scale - 2,
                    left + x1 * self.scale + 3, top + y1 * self.scale + 2,
                    outline=SELECTED, width=look.px(2),
                )  # fmt: skip

    def _draw_mark(self, view: BlockView, side: str, left: int, top: int) -> None:
        key = view.page, view.id
        colours = {"failed": FAILED, "changed": CHANGED, "translated": TRANSLATED}
        if key == self.position.selected:
            colour, width, dash = SELECTED, 2, ()
        elif key == self.over:
            colour, width, dash = TRANSLATED, 1, ()
        elif view.state == "failed":
            colour, width, dash = FAILED, 1.5, (5, 3)
        elif self.marks and not (view.state == "kept" and view.is_part):
            colour, width = colours.get(view.state, KEPT), 1
            dash = (4, 3) if view.state in ("kept", "original", "waiting") else ()
        else:
            return
        frame, box = self.frames[view.page - 1], self._box(view, side)
        x0, y0 = (
            left + (box[0] - frame[0] - 3) * self.scale,
            top + (box[1] - frame[1] - 2) * self.scale,
        )
        x1, y1 = (
            left + (box[2] - frame[0] + 3) * self.scale,
            top + (box[3] - frame[1] + 2) * self.scale,
        )
        self._canvas(side).create_rectangle(
            x0, y0, x1, y1, outline=colour, width=self.look.px(width), dash=dash
        )

    def take_pictures(self) -> None:
        """Show what the renderer has finished."""
        new = False
        while not self.renderer.finished.empty():
            key, result = self.renderer.finished.get()
            if key[-1] != id(self.latest):
                continue
            if isinstance(key[3], str):
                if key[3] == self.query:
                    self.found[key[:3]] = result or []
                    new = True
            elif result:
                self.images[key] = result
                new = True
        if new:
            if self.to_reveal:
                self._reveal_hit()
            self.draw()


def _is_in(box: Rect, block: Rect) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return block[0] <= x <= block[2] and block[1] <= y <= block[3]


def _coloured(picture: Image.Image, marks: tuple) -> Image.Image:
    """Colour the paper behind words like a text marker. The letters stay readable."""
    for *box, now in marks:
        part = picture.crop(box)
        if not (part.width and part.height):
            continue
        paint = Image.new("RGB", part.size, FOUND_NOW if now else FOUND)
        if ImageStat.Stat(part.convert("L")).median[0] < 110:  # light letters on dark paper
            part = Image.blend(part, paint, 0.45)
        else:
            part = ImageChops.multiply(part, paint)
        picture.paste(part, box[:2])
    return picture
