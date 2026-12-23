"""Compare a processed PDF with the original."""

from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .model import INVISIBLE_DIFFERENCE, Box, Glyph, PageCheck

SCALE = 2.0
SECOND_SCALE = 2.7


def render(document: pdfium.PdfDocument, index: int, scale: float = SCALE) -> Image.Image:
    page = document[index]
    image = page.render(scale=scale).to_pil().convert("RGB")
    page.close()
    return image


def compare_images(before: Image.Image, after: Image.Image) -> tuple[int, int]:
    """Return the number of differing pixels and the largest channel difference."""
    if before.size != after.size:
        return before.width * before.height, 255
    red, green, blue = ImageChops.difference(before, after).split()
    worst = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    histogram = worst.histogram()
    return sum(histogram[1:]), max(v for v in range(256) if histogram[v])


def is_drawn(change: Image.Image, glyph: Glyph, scale: float, corner: tuple[float, float]) -> bool:
    """Whether removing the glyph changed the picture. ``corner`` is its top left point."""
    x0, top, x1, bottom = glyph.bbox
    left, upper = corner
    box = (
        max(0, int((x0 - left) * scale) - 1),
        max(0, int((top - upper) * scale) - 1),
        min(change.width, int((x1 - left) * scale) + 2),
        min(change.height, int((bottom - upper) * scale) + 2),
    )
    return box[0] < box[2] and box[1] < box[3] and change.crop(box).getbbox() is not None


def _text(document: pdfium.PdfDocument, index: int) -> list[str]:
    """Characters in sorted order, because the drawing order may change."""
    page = document[index]
    text_page = page.get_textpage()
    text = text_page.get_text_range()
    text_page.close()
    page.close()
    # Variation selectors have no picture of their own and are extracted unreliably
    return sorted(c for c in text if not c.isspace() and not "\ufe00" <= c <= "\ufe0f")


def compare_pages(before: Path, after: Path, checks: list[PageCheck]) -> int:
    """Fill in the comparison of each page. Returns the page count of the result."""
    old, new = pdfium.PdfDocument(before), pdfium.PdfDocument(after)
    try:
        for check in checks:
            index = check.number - 1
            pixels, largest = compare_images(render(old, index), render(new, index))
            if largest > INVISIBLE_DIFFERENCE:
                # The renderer rounds letter positions to whole pixels, so a letter can
                # jump by one pixel at a certain zoom. Real changes show at every zoom.
                images = render(old, index, SECOND_SCALE), render(new, index, SECOND_SCALE)
                largest = min(largest, compare_images(*images)[1])
            check.changed_pixels, check.max_difference = pixels, largest
            check.text_matches = _text(old, index) == _text(new, index)
        return len(new)
    finally:
        old.close()
        new.close()


def changed_outside(
    pages: list[tuple[int, list[Box], tuple[float, float]]], before: Path, after: Path
) -> list[bool]:
    """Whether pages changed anywhere except in the given boxes.

    A page is given as its index, its boxes and its top left corner.
    """
    with pdfium.PdfDocument(before) as old, pdfium.PdfDocument(after) as new:
        if len(old) != len(new):
            return [True] * len(pages)
        return [_changed_outside(old, new, *page) for page in pages]


def _changed_outside(
    old: pdfium.PdfDocument,
    new: pdfium.PdfDocument,
    index: int,
    boxes: list[Box],
    corner: tuple[float, float],
) -> bool:
    before: Image.Image | None = None
    for scale in (SCALE, SECOND_SCALE):
        images = [render(document, index, scale) for document in (old, new)]
        for image in images:
            draw = ImageDraw.Draw(image)
            for x0, top, x1, bottom in boxes:
                area = (x0 - corner[0] - 4, top - corner[1] - 4)
                area += (x1 - corner[0] + 4, bottom - corner[1] + 4)
                draw.rectangle([v * scale for v in area], fill="white")
        if compare_images(*images)[1] <= INVISIBLE_DIFFERENCE:
            return False
        # One letter can jump by a pixel at one zoom, and another one at the other zoom
        found = _visible(*images)
        if before and not ImageChops.multiply(found.resize(before.size), before).getbbox():
            return False
        before = found
    return True


def _visible(before: Image.Image, after: Image.Image) -> Image.Image:
    """White where the pictures differ, and a little around it."""
    red, green, blue = ImageChops.difference(before, after).split()
    worst = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    return worst.point(lambda v: 255 * (v > INVISIBLE_DIFFERENCE)).filter(ImageFilter.MaxFilter(7))
