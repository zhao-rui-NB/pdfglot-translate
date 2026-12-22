"""Colours, letters, sizes and icons. A new Look is made when the theme or the scale changes."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from math import cos, pi, sin
from tkinter import font

from PIL import Image, ImageColor, ImageDraw, ImageTk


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
    status: str = "#0b5d63"


LIGHT = Colours(
    bar="#ececea", side="#f6f6f4", centre="#e3e4e2", line="#cfd1ce", text="#1d2324",
    quiet="#505a5b", hover="#dddfdc", accent="#0b5d63", on_accent="#ffffff", link="#0b5d63",
    changed="#1d4fb8", warn="#8a3c05", field="#ffffff", edge="#b4bbb9", thumb="#b9bebc",
)  # fmt: skip
DARK = Colours(
    bar="#181a1b", side="#1f2223", centre="#2b2f30", line="#3a3f40", text="#e4e8e7",
    quiet="#a9b3b2", hover="#33393a", accent="#1b7d83", on_accent="#ffffff", link="#79ccd0",
    changed="#9dbcff", warn="#ffb978", field="#2b2f30", edge="#4d5657", thumb="#525b5c",
)  # fmt: skip

# Marks on the pages, which are white in both themes
SELECTED, FAILED, KEPT, CHANGED, TRANSLATED = "#c26a08", "#b45309", "#5d6868", "#1d4fb8", "#0b7a70"
FOCUS, BADGE = "#e08a1e", "#a34a08"
FAMILY = "Microsoft JhengHei UI"
RADIUS = 6  # of all controls
KEPT_PICTURES = 500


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


def app_icon(root: tk.Misc) -> ImageTk.PhotoImage:
    mask = Image.new("L", (256, 256))
    ImageDraw.Draw(mask).rounded_rectangle((8, 8, 247, 247), 48, fill=255)
    picture = Image.new("RGBA", (256, 256), LIGHT.accent)
    picture.putalpha(mask)
    signs = draw_icon("translation", 190, 2)
    picture.paste("white", (33, 33), signs)
    return ImageTk.PhotoImage(picture.resize((64, 64), Image.Resampling.LANCZOS), master=root)


class Look:
    """``monitor`` is the scale of the monitor, ``zoom`` what the person chose on top of it."""

    def __init__(self, root: tk.Misc, dark: bool, monitor: float, zoom: float = 1):
        self.root, self.dark, self.monitor, self.scale = root, dark, monitor, monitor * zoom
        self.colours = DARK if dark else LIGHT
        self.text = self._font(14)
        self.bold = self._font(14, "bold")
        self.small = self._font(12)
        self.input = self._font(15)
        self.title = self._font(26, "bold")
        self._pictures: dict[tuple, ImageTk.PhotoImage] = {}

    def _font(self, size: int, weight: str = "normal") -> font.Font:
        return font.Font(self.root, family=FAMILY, size=-self.px(size), weight=weight)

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

    def icon(self, name: str, colour: str, size: int = 25) -> ImageTk.PhotoImage:
        def draw() -> Image.Image:
            mask = draw_icon(name, self.px(size))
            picture = Image.new("RGBA", mask.size, colour)
            picture.putalpha(mask)
            return picture

        return self._picture((name, colour, size), draw)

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
