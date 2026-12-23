"""Colours, letters, sizes and icons. A new Look is made when the theme or the scale changes."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from math import cos, pi, sin
from pathlib import Path
from tkinter import font

from PIL import Image, ImageColor, ImageDraw, ImageTk

from .screen import FAMILIES


@dataclass(frozen=True)
class Colours:
    bar: str
    side: str
    centre: str
    line: str
    text: str
    quiet: str
    hover: str
    accent: str
    on_accent: str
    link: str
    changed: str
    warn: str
    field: str
    edge: str
    thumb: str
    done: str
    found: str


LIGHT = Colours(
    bar="#eff1f4", side="#f8f9fb", centre="#e3e6eb", line="#d2d6dd", text="#1e2329",
    quiet="#555e6a", hover="#e2e6ec", accent="#1766c2", on_accent="#ffffff", link="#155cb0",
    changed="#7434b8", warn="#8a3c05", field="#ffffff", edge="#b9bfc9", thumb="#b9bfc9",
    done="#1f8a4c", found="#ffe27a",
)  # fmt: skip
DARK = Colours(
    bar="#17191d", side="#1e2126", centre="#292d33", line="#383d45", text="#e4e7ec",
    quiet="#a7afbb", hover="#31363e", accent="#2a72c8", on_accent="#ffffff", link="#82b8fa",
    changed="#cba8ff", warn="#ffb978", field="#2a2e35", edge="#4b525d", thumb="#525a66",
    done="#4cc38a", found="#75601a",
)  # fmt: skip

# Marks on the pages, which are white in both themes
SELECTED, FAILED, KEPT, CHANGED, TRANSLATED = "#c26a08", "#b45309", "#616975", "#7434b8", "#1766c2"
FOUND, FOUND_NOW = "#ffe566", "#ffa93d"  # words, all of them and the one in question
FOCUS, BADGE = "#e08a1e", "#a34a08"
ICON = Path(__file__).with_name("pdfglot.ico")
RADIUS = 6  # of all controls
KEPT_PICTURES = 500
SIGN, SIGN_STEPS = 18, 24  # size of the sign for the state of a page, steps of its movement


def mix(colour: str, other: str, share: float) -> str:
    """A colour between two others."""
    pairs = zip(ImageColor.getrgb(colour), ImageColor.getrgb(other), strict=True)
    return "#" + "".join(f"{round(a + (b - a) * share):02x}" for a, b in pairs)


def round_mask(width: int, height: int, radius: int) -> Image.Image:
    """A rectangle with smooth round corners. Only the corners have to be drawn."""
    mask = Image.new("L", (width, height), 255)
    radius = min(radius, width // 2, height // 2)
    if radius > 0:
        corner = Image.new("L", (8 * radius, 8 * radius))
        ImageDraw.Draw(corner).ellipse((0, 0, 16 * radius - 1, 16 * radius - 1), fill=255)
        corner = corner.resize((radius, radius), Image.Resampling.LANCZOS)
        right, bottom = width - radius, height - radius
        mask.paste(corner, (0, 0))
        mask.paste(corner.transpose(Image.Transpose.FLIP_LEFT_RIGHT), (right, 0))
        mask.paste(corner.transpose(Image.Transpose.FLIP_TOP_BOTTOM), (0, bottom))
        mask.paste(corner.transpose(Image.Transpose.ROTATE_180), (right, bottom))
    return mask


def _arc(x: float, y: float, r: float, start: float, end: float) -> list[tuple[float, float]]:
    steps = [start + (end - start) * i / 12 for i in range(13)]
    return [(x + r * cos(a * pi / 180), y + r * sin(a * pi / 180)) for a in steps]


# Lines on a field of 24 × 24
ICONS: dict[str, list[list[tuple[float, float]]]] = {
    "files": [
        [(14, 3), (6, 3), (6, 21), (18, 21), (18, 7), (14, 3), (14, 7), (18, 7)],
        [(9, 12), (15, 12)],
        [(9, 16), (15, 16)],
    ],
    "review": [
        [(12, 4), (21, 20), (3, 20), (12, 4)],
        [(12, 10), (12, 15)],
        [(12, 17.5), (12, 18)],
    ],
    "search": [_arc(10.5, 10.5, 6, 0, 360), [(15, 15), (20.5, 20.5)]],
    "glossary": [
        [(12, 20), (10.5, 18.5), (4, 18.5), (4, 4), (10.5, 4), (12, 5.5), (12, 20)],
        [(12, 5.5), (13.5, 4), (20, 4), (20, 18.5), (13.5, 18.5), (12, 20)],
    ],
    "translation": [
        [(4, 6), (13, 6)],
        [(8.5, 3), (8.5, 6)],
        [(6, 6), (7.2, 9), (9.5, 11.8), (13, 14)],
        [(11.5, 6), (10, 10), (7.5, 12.5), (4, 14)],
        [(12, 21), (16, 11), (20, 21)],
        [(13.5, 18), (18.5, 18)],
    ],
    "settings": [
        part
        for y, x in ((6, 15), (12, 9), (18, 15))
        for part in ([(4, y), (x - 2.2, y)], [(x + 2.2, y), (20, y)], _arc(x, y, 2.2, 0, 360))
    ],
    "close": [[(7, 7), (17, 17)], [(17, 7), (7, 17)]],
    "plus": [[(12, 5), (12, 19)], [(5, 12), (19, 12)]],
    "down": [[(7, 10), (12, 15), (17, 10)]],
}


def draw_icon(name: str, pixels: int, thickness: float = 1.6) -> Image.Image:
    """The lines of an icon as a mask, drawn larger first to get smooth edges."""
    image = Image.new("L", (4 * pixels, 4 * pixels))
    draw = ImageDraw.Draw(image)
    unit = 4 * pixels / 24
    width = round(thickness * unit)
    for line in ICONS[name]:
        points = [(x * unit, y * unit) for x, y in line]
        draw.line(points, fill=255, width=width, joint="curve")
        for x, y in (points[0], points[-1]):
            r = width / 2
            draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
    return image.resize((pixels, pixels), Image.Resampling.LANCZOS)


def draw_sign(name: str, share: float, pixels: int) -> Image.Image:
    """The state of a page as a mask. ``share`` is how far its movement has come, 0 to 1."""
    unit = 4 * pixels / 24
    image = Image.new("L", (4 * pixels, 4 * pixels))
    draw = ImageDraw.Draw(image)
    ring, width = [4 * unit, 4 * unit, 20 * unit, 20 * unit], round(2.4 * unit)
    if name == "waiting":
        draw.ellipse([6 * unit, 6 * unit, 18 * unit, 18 * unit], outline=255, width=width)
    elif name == "working":  # part of a ring that turns
        draw.ellipse(ring, outline=70, width=width)
        draw.arc(ring, 360 * share - 90, 360 * share + 10, fill=255, width=width)
    elif name == "done":  # a tick that is written from left to right
        a, b, c = (5, 12.5), (10, 17.5), (19.5, 7)
        first = min(share / 0.35, 1)
        second = max((share - 0.35) / 0.65, 0)
        points = [a, (a[0] + (b[0] - a[0]) * first, a[1] + (b[1] - a[1]) * first)]
        if second:
            points.append((b[0] + (c[0] - b[0]) * second, b[1] + (c[1] - b[1]) * second))
        points = [(x * unit, y * unit) for x, y in points]
        draw.line(points, fill=255, width=round(2.8 * unit), joint="curve")
        for x, y in points:
            r = 1.4 * unit
            draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
    elif name == "review":  # an exclamation mark cut out of a disc
        draw.ellipse([3 * unit, 3 * unit, 21 * unit, 21 * unit], fill=255)
        draw.rounded_rectangle([10.8 * unit, 7 * unit, 13.2 * unit, 13.6 * unit], unit, fill=0)
        draw.ellipse([10.6 * unit, 15.2 * unit, 13.4 * unit, 18 * unit], fill=0)
    return image.resize((pixels, pixels), Image.Resampling.LANCZOS)


def app_icons(root: tk.Misc) -> list[ImageTk.PhotoImage]:
    """All sizes, because the small ones are drawn differently."""
    icons = []
    with Image.open(ICON) as file:
        for size in sorted(file.info["sizes"]):
            file.size = size
            icons.append(ImageTk.PhotoImage(file.convert("RGBA"), master=root))
    return icons


class Look:
    """``monitor`` is the scale of the monitor, ``zoom`` what the person chose on top of it."""

    def __init__(self, root: tk.Misc, dark: bool, monitor: float, zoom: float = 1):
        self.root, self.dark, self.monitor, self.scale = root, dark, monitor, monitor * zoom
        self.colours = DARK if dark else LIGHT
        known = set(font.families(root))
        self.family = next((name for name in FAMILIES if name in known), "TkDefaultFont")
        self.text = self._font(14)
        self.bold = self._font(14, "bold")
        self.small = self._font(12)
        self.input = self._font(15)
        self.title = self._font(26, "bold")
        self._pictures: dict[tuple, ImageTk.PhotoImage] = {}

    def _font(self, size: int, weight: str = "normal") -> font.Font:
        return font.Font(self.root, family=self.family, size=-self.px(size), weight=weight)

    def px(self, size: float) -> int:
        """A size of the design in real pixels of this monitor."""
        return round(size * self.scale)

    def _picture(self, key: tuple, draw: Callable[[], Image.Image]) -> ImageTk.PhotoImage:
        """Tk does not keep pictures alive, so whoever shows one must hold it too."""
        if key not in self._pictures:
            if len(self._pictures) >= KEPT_PICTURES:
                del self._pictures[next(iter(self._pictures))]
            self._pictures[key] = ImageTk.PhotoImage(draw(), master=self.root)
        return self._pictures[key]

    def _coloured(self, key: tuple, colour: str, draw: Callable) -> ImageTk.PhotoImage:
        def paint() -> Image.Image:
            mask = draw()
            picture = Image.new("RGBA", mask.size, colour)
            picture.putalpha(mask)
            return picture

        return self._picture((*key, colour), paint)

    def icon(self, name: str, colour: str, size: int = 25) -> ImageTk.PhotoImage:
        return self._coloured((name, size), colour, lambda: draw_icon(name, self.px(size)))

    def sign(self, name: str, share: float = 1) -> ImageTk.PhotoImage:
        """The state of a page. There are few steps, so that they are drawn only once."""
        c, share = self.colours, round(share * SIGN_STEPS) / SIGN_STEPS
        colour = {"waiting": c.quiet, "working": c.link, "done": c.done, "review": FOCUS}[name]
        key = "sign", name, share
        return self._coloured(key, colour, lambda: draw_sign(name, share, self.px(SIGN)))

    def rounded(
        self,
        width: int,
        height: int,
        fill: str,
        background: str,
        edge: str = "",
        radius: float = RADIUS,
        thickness: int = 1,
    ) -> ImageTk.PhotoImage:
        """A filled shape with round corners. ``width`` and ``height`` are real pixels."""
        width, height, r = max(width, 1), max(height, 1), self.px(radius)

        def draw() -> Image.Image:
            picture = Image.new("RGB", (width, height), background)
            picture.paste(edge or fill, mask=round_mask(width, height, r))
            if edge and min(width, height) > 2 * thickness:
                inner = round_mask(width - 2 * thickness, height - 2 * thickness, r - thickness)
                picture.paste(fill, (thickness, thickness), inner)
            return picture

        return self._picture((width, height, fill, background, edge, r, thickness), draw)
