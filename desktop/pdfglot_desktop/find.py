"""Finds words in texts and on pages, whatever lines, spaces and letter forms they are set in."""

from __future__ import annotations

import ctypes
import re
from collections.abc import Iterator
from functools import lru_cache
from unicodedata import normalize

import pypdfium2 as pdfium
from pypdfium2 import raw

Rect = tuple[float, float, float, float]  # from the top left corner of the shown page, in points
HYPHEN = "\xad"  # stands for one at the end of a line, which may or may not belong to the word
FINE = 100  # steps of a point


class Pattern:
    """What somebody is looking for."""

    def __init__(self, query: str):
        letters, _ = simplify(query)
        parts = [f"[-{HYPHEN}]" if c == "-" else re.escape(c) for c in letters.strip()]
        self.expression = re.compile(f"{HYPHEN}?".join(parts)) if parts else None

    def spans(self, text: str) -> Iterator[tuple[int, int]]:
        """Start and end of each place in the text."""
        if self.expression:
            letters, places = simplify(text)
            for match in self.expression.finditer(letters):
                yield places[match.start()], places[match.end() - 1] + 1


@lru_cache(4096)
def _forms(letter: str) -> str:
    """The same for large and small, wide and narrow letters, and for ligatures."""
    return normalize("NFKC", letter).lower()


def _is_chinese(letter: str) -> bool:
    return "\u2e80" <= letter <= "\u9fff" or "\uf900" <= letter <= "\uffef"


def simplify(text: str) -> tuple[str, list[int]]:
    """The letters that are compared, and where each of them is in the text.

    Spaces and new lines are one space, and none next to a Chinese character.
    """
    letters: list[str] = []
    places: list[int] = []
    before, gap = "", -1  # the last letter, and where a space began after it
    for index, letter in enumerate(text):
        if letter in "\x02\ufffe\xad":  # PDFium writes the first two for a hyphen
            letters.append(HYPHEN)
            places.append(index)
            before, gap = HYPHEN, -1
        elif letter.isspace() or letter == "\0":
            gap = index if gap < 0 else gap
        else:
            if (
                gap >= 0
                and before not in ("", HYPHEN)
                and not (_is_chinese(before) or _is_chinese(letter))
            ):
                letters.append(" ")
                places.append(gap)
            for form in _forms(letter):
                letters.append(form)
                places.append(index)
            before, gap = letter, -1
    return "".join(letters), places


# ---------------------------------------------------------------- pages


def text_of(document: pdfium.PdfDocument, index: int) -> str:
    """The text of a page, in which every character has the same number as in PDFium."""
    page = document[index]
    text = page.get_textpage()
    try:
        return _characters(text)
    finally:
        text.close()
        page.close()


def _characters(text: pdfium.PdfTextPage) -> str:
    return "".join([chr(raw.FPDFText_GetUnicode(text, n) or 32) for n in range(text.count_chars())])


def find_on_page(document: pdfium.PdfDocument, index: int, query: str) -> list[list[Rect]]:
    """For each place on the page the boxes to mark, one for each line it is on."""
    page = document[index]
    text = page.get_textpage()
    try:
        return [
            _boxes(page, text, start, end) for start, end in Pattern(query).spans(_characters(text))
        ]
    finally:
        text.close()
        page.close()


def _boxes(page: pdfium.PdfPage, text: pdfium.PdfTextPage, start: int, end: int) -> list[Rect]:
    boxes: list[Rect] = []
    for number in range(start, end):
        box = _on_screen(page, text.get_charbox(number, loose=True))
        if box[2] - box[0] < 0.1 or box[3] - box[1] < 0.1:
            continue  # a space that PDFium has added
        if boxes and _same_line(boxes[-1], box):
            a = boxes[-1]
            box = min(a[0], box[0]), min(a[1], box[1]), max(a[2], box[2]), max(a[3], box[3])
            boxes[-1] = box
        else:
            boxes.append(box)
    return boxes


def _same_line(a: Rect, b: Rect) -> bool:
    if abs(a[0] - b[0]) < 0.2 and abs(a[2] - b[2]) < 0.2:  # letters of a line that is turned
        return max(a[1], b[1]) - min(a[3], b[3]) < a[2] - a[0]
    size = min(a[3] - a[1], b[3] - b[1])
    return min(a[3], b[3]) - max(a[1], b[1]) > size / 2 and b[0] - a[2] < 3 * size


def _on_screen(page: pdfium.PdfPage, box: Rect) -> Rect:
    """Also right for pages that are turned or cut."""
    width, height = page.get_size()
    corners = []
    for x, y in ((box[0], box[1]), (box[2], box[3])):
        a, b = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(page, 0, 0, round(width * FINE), round(height * FINE), 0, x, y, a, b)
        corners.append((a.value / FINE, b.value / FINE))
    (x0, y0), (x1, y1) = corners
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
