"""Look for faults on translated pages, by comparing them with the original page.

Only the two PDFs are needed, so a fault is found whichever version made the translation, and
also if the program was wrong about the page in the same way before. Nothing here uses the rules
of ``pdfglot``: a rule that overlooks something would overlook it here as well.

    python tools/find_faults.py original.pdf translated.pdf --pages 8-10 --pictures folder
"""

from __future__ import annotations

import argparse
import ctypes
import json
import multiprocessing
import os
import re
import statistics
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from itertools import groupby, pairwise, zip_longest
from math import ceil, hypot
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw
from PIL import Image, ImageChops, ImageDraw

Box = tuple[float, float, float, float]  # x0, top, x1, bottom on the displayed page
Point = tuple[float, float]
Matrix = tuple[float, float, float, float, float, float]

SCALE = 2.0
FINE = 1000  # parts of a point
GRID = 2  # points, to find letters by their place
SAME_PLACE = 0.4  # a letter this close to its old place has not moved
OVERLAP = 0.25  # share of the smaller letter that may be covered by another one
INK = 50  # difference from the background, of 255
UNSEEN = (255, 0, 254)  # a colour that no page uses
CROSSED = 0.04  # share of a letter's area that may be covered by lines or pictures
BEYOND = 6  # how far text may reach over the outermost letters of the original
NEAR = 15  # faults of one kind that are closer than this are one fault
CHUNK = 8


class Kind(StrEnum):
    OVERLAP = "文字重疊"
    CROSSED = "壓到線條或圖"
    BEYOND = "超出版面"
    FORMULA = "公式被改動"
    LEVEL = "上下標不見"
    SPLIT = "字被拆開"
    NUMBER = "數字不見"
    NAME = "名稱不見"
    GONE = "原文移走但沒有譯文"


@dataclass
class Fault:
    page: int  # of the original
    kind: Kind
    box: Box
    text: str


@dataclass(eq=False, slots=True)
class Letter:
    text: str
    box: Box  # around the ink
    x: float
    y: float  # of the baseline
    end: float  # where the next letter would start
    size: float
    font: str


@dataclass
class Word:
    """Letters that touch each other. ``levels`` are 0, -1 for a subscript, 1 for a superscript."""

    letters: list[Letter]
    levels: list[int] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(letter.text for letter in self.letters)


@dataclass
class Part:
    """A name or a number inside a word."""

    text: str
    letters: list[Letter]
    levels: tuple[int, ...]


# ---------------------------------------------------------------- reading


def displayed(page: pdfium.PdfPage) -> Callable[[float, float], Point]:
    """From page coordinates to the displayed page with the origin at the top left."""
    # PDFium knows about turned pages and inherited boxes, but it answers in whole pixels
    width, height = page.get_size()
    column, row = ctypes.c_int(), ctypes.c_int()

    def ask(x: float, y: float) -> Point:
        size = round(width * FINE), round(height * FINE)
        raw.FPDF_PageToDevice(page, 0, 0, *size, 0, x, y, column, row)
        return column.value / FINE, row.value / FINE

    (e, f), (ax, ay), (bx, by) = ask(0, 0), ask(1000, 0), ask(0, 1000)
    a, b, c, d = ((v - w) / 1000 for v, w in ((ax, e), (ay, f), (bx, e), (by, f)))
    return lambda x, y: (a * x + c * y + e, b * x + d * y + f)


def around(points: Iterable[Point]) -> Box:
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def union(boxes: Iterable[Box]) -> Box:
    lefts, tops, rights, bottoms = zip(*boxes, strict=True)
    return min(lefts), min(tops), max(rights), max(bottoms)


def read_letters(page: pdfium.PdfPage) -> list[Letter]:
    """All letters in the order of the file. A space is a letter without a text."""
    place, letters = displayed(page), []
    text_page = page.get_textpage()
    matrix, x, y = raw.FS_MATRIX(), ctypes.c_double(), ctypes.c_double()
    name = ctypes.create_string_buffer(200)
    for index in range(text_page.count_chars()):
        if raw.FPDFText_IsGenerated(text_page, index) == 1:
            continue
        code = raw.FPDFText_GetUnicode(text_page, index)
        if 0xDC00 <= code < 0xE000:  # the second half of a sign, which was read with the first
            continue
        if 0xD800 <= code < 0xDC00:
            half = raw.FPDFText_GetUnicode(text_page, index + 1)
            code = 0x10000 + (code - 0xD800) * 0x400 + (half - 0xDC00) % 0x400
        text = chr(code)
        if "\ufe00" <= text <= "\ufe0f":  # only chooses the look of the sign before it
            continue
        raw.FPDFText_GetMatrix(text_page, index, matrix)
        raw.FPDFText_GetCharOrigin(text_page, index, x, y)
        size = raw.FPDFText_GetFontSize(text_page, index) * hypot(matrix.c, matrix.d)
        x0, y0, x1, y1 = text_page.get_charbox(index)
        origin = place(x.value, y.value)
        box = around([place(x0, y0), place(x1, y1)])
        x0, y0, x1, y1 = text_page.get_charbox(index, loose=True)
        end = around([place(x0, y0), place(x1, y1)])[2]
        raw.FPDFText_GetFontInfo(text_page, index, name, len(name), None)
        font = name.value.decode(errors="replace").rpartition("+")[2]
        last = letters[-1] if letters else None
        if last and last.text and text.strip() and (last.box, last.x) == (box, origin[0]):
            letters[-1] = replace(last, text=last.text + text)  # a ligature such as "fi"
            continue
        letters.append(Letter(text.strip() and text, box, *origin, end, size, font))
    text_page.close()
    return letters


def make_words(letters: list[Letter]) -> list[Word]:
    """Letters are joined by their place, because a file may draw them in any order."""
    letters = _printed_once(letters)
    starts = defaultdict(list)
    for last, letter in zip([None, *letters], letters, strict=False):
        after_space = last and not last.text and _follows(last, letter)
        if letter.text and not after_space:
            starts[round(letter.x / GRID)].append(letter)
    follower, joined = {}, set()
    for letter, after in zip_longest(letters, letters[1:]):
        if not letter.text:
            continue
        if after and _follows(letter, after):  # usually the next one in the file
            if after.text and after not in joined:
                follower[letter] = after
                joined.add(after)
            continue
        cell, reach = round(letter.end / GRID), ceil(0.3 * letter.size / GRID)
        near = [x for at in range(cell - reach, cell + reach + 1) for x in starts.get(at, ())]
        near = [x for x in near if x is not letter and x not in joined]
        near = [x for x in near if _follows(letter, x, 0.3)]
        if near:
            follower[letter] = min(near, key=lambda x: _distance(letter, x))
            joined.add(follower[letter])
    words = []
    for letter in letters:
        if letter.text and letter not in joined:
            chain = [letter]
            while chain[-1] in follower:
                chain.append(follower[chain[-1]])
            words.append(Word(chain, _levels(chain)))
    return words


def _printed_once(letters: list[Letter]) -> list[Letter]:
    """Some programs print a text twice, a little beside itself, to make it look bold."""
    seen, once = defaultdict(list), []
    for letter in letters:
        others = seen[letter.text]
        near = 0.12 * letter.size
        if not letter.text or not any(
            abs(x.x - letter.x) < near and abs(x.y - letter.y) < near for x in others[-200:]
        ):
            once.append(letter)
            others.append(letter)
    return once


def _distance(last: Letter, letter: Letter) -> float:
    return abs(letter.x - last.end) + abs(letter.y - last.y)


def _follows(last: Letter, letter: Letter, most: float = 0.5) -> bool:
    """Whether a letter starts where the last one ends. Tight text overlaps a little."""
    size = max(last.size, letter.size)
    gap = (letter.x - last.end) / size
    return -most < gap < 0.15 and letter.x > last.x and abs(letter.y - last.y) < 0.7 * size


def _levels(letters: list[Letter]) -> list[int]:
    size = max(letter.size for letter in letters)
    y = next(letter.y for letter in letters if letter.size > 0.95 * size)
    levels = []
    for letter in letters:
        shift = (letter.y - y) / size
        small = letter.size < 0.85 * size
        if shift > (0.04 if small else 0.12):
            levels.append(-1)
        else:
            levels.append(int(shift < -0.15))
    return levels


def parts_of(words: Iterable[Word], pattern: str) -> Iterator[Part]:
    for word in words:
        # A ligature is one letter with several signs
        owners = [i for i, letter in enumerate(word.letters) for _ in letter.text]
        for match in re.finditer(pattern, word.text):
            at = slice(owners[match.start()], owners[match.end() - 1] + 1)
            yield Part(match[0], word.letters[at], tuple(word.levels[at]))


def read_bars(page: pdfium.PdfPage) -> list[Box]:
    """Level lines, also those that are drawn as thin boxes or belong to a large drawing."""
    place, bars = displayed(page), []

    def visit(owner, count, get, outer: Matrix) -> None:
        for index in range(count(owner)):
            item = get(owner, index)
            matrix = raw.FS_MATRIX()
            raw.FPDFPageObj_GetMatrix(item, matrix)
            own = matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f
            inner = _multiply(own, outer)
            kind = raw.FPDFPageObj_GetType(item)
            if kind == raw.FPDF_PAGEOBJ_FORM:
                visit(item, raw.FPDFFormObj_CountObjects, raw.FPDFFormObj_GetObject, inner)
            elif kind == raw.FPDF_PAGEOBJ_PATH:
                corners = [place(*_apply(point, inner)) for point in _points(item)]
                if len(corners) > 1:
                    boxes = [around(corners)]
                    if boxes[0][3] - boxes[0][1] > 1.6 and len(corners) < 400:
                        boxes = [around(pair) for pair in pairwise(corners)]
                    bars.extend(b for b in boxes if b[3] - b[1] < 1.6 and b[2] - b[0] > 5)

    visit(page, raw.FPDFPage_CountObjects, raw.FPDFPage_GetObject, (1, 0, 0, 1, 0, 0))
    return bars


def _points(path) -> Iterator[Point]:
    x, y = ctypes.c_float(), ctypes.c_float()
    for index in range(raw.FPDFPath_CountSegments(path)):
        raw.FPDFPathSegment_GetPoint(raw.FPDFPath_GetPathSegment(path, index), x, y)
        yield x.value, y.value


def _multiply(m: Matrix, n: Matrix) -> Matrix:
    return (
        m[0] * n[0] + m[1] * n[2],
        m[0] * n[1] + m[1] * n[3],
        m[2] * n[0] + m[3] * n[2],
        m[2] * n[1] + m[3] * n[3],
        m[4] * n[0] + m[5] * n[2] + n[4],
        m[4] * n[1] + m[5] * n[3] + n[5],
    )


def _apply(point: Point, m: Matrix) -> Point:
    x, y = point
    return x * m[0] + y * m[2] + m[4], x * m[1] + y * m[3] + m[5]


class Page:
    """An original page and its translation, and which letters are new, gone or unchanged."""

    def __init__(self, before: pdfium.PdfPage, after: pdfium.PdfPage):
        self.width, self.height = before.get_size()
        self.old = read_letters(before)
        new = read_letters(after)
        # A page with both languages is twice as wide, with the translation on the right
        self.shift = self.width if after.get_width() > 1.9 * self.width else 0
        if self.shift:
            new = [_moved(x, -self.shift) for x in new if x.x >= self.shift - 1]
        self.new = new
        self.stayed = _unchanged(self.old, self.new)  # and the same letters in the new page
        # No sets, so that the same page always gives the same report
        self.removed = {x: None for x in self.old if x.text and x not in self.stayed}
        still = set(self.stayed.values())
        self.added = {x: None for x in self.new if x.text and x not in still}
        self.kept = [x for x in self.new if x.text and x not in self.added]
        self.old_words, self.new_words = make_words(self.old), make_words(self.new)
        self.before, self.after = before, after

    def pictures(self) -> tuple[Image.Image, Image.Image]:
        before, after = (
            page.render(scale=SCALE).to_pil().convert("RGB") for page in (self.before, self.after)
        )
        if self.shift:
            left = round(self.shift * SCALE)
            after = after.crop((left, 0, left + before.width, before.height))
        return before, after


def _moved(letter: Letter, by: float) -> Letter:
    x0, top, x1, bottom = letter.box
    return replace(
        letter, box=(x0 + by, top, x1 + by, bottom), x=letter.x + by, end=letter.end + by
    )


def _unchanged(old: list[Letter], new: list[Letter]) -> dict[Letter, Letter]:
    """The letters of the original that are still in their place."""
    places = defaultdict(list)
    for letter in old:
        if letter.text:
            places[letter.text, letter.font].append(letter)
    stayed = {}
    for letter in new:
        for other in places[letter.text, letter.font]:
            near = abs(other.x - letter.x) < SAME_PLACE and abs(other.y - letter.y) < SAME_PLACE
            if near and other not in stayed:
                stayed[other] = letter
                break
    return stayed


# ---------------------------------------------------------------- checks

Found = Iterator[tuple[Kind, Box, str]]


def find_overlaps(page: Page) -> Found:
    """New letters on top of others. Letters that overlap in the original may do so again."""
    usual = {_pair(a, b) for a, b in _overlapping(page.old)}
    for a, b in _overlapping([x for x in page.new if x.text]):
        if (a in page.added or b in page.added) and _pair(a, b) not in usual:
            yield Kind.OVERLAP, union([a.box, b.box]), a.text + b.text


def _overlapping(letters: list[Letter]) -> Iterator[tuple[Letter, Letter]]:
    letters = sorted((x for x in letters if x.text), key=lambda x: x.box[0])
    for number, a in enumerate(letters):
        for b in letters[number + 1 :]:
            if b.box[0] >= a.box[2]:
                break
            smaller = min(_area(a.box), _area(b.box))
            if smaller > 0.5 and _area(_common(a.box, b.box)) > OVERLAP * smaller:
                yield a, b


def _pair(a: Letter, b: Letter) -> tuple[str, str, int, int]:
    size = max(a.size, b.size) or 1
    return a.text, b.text, round(4 * (a.x - b.x) / size), round(4 * (a.y - b.y) / size)


def _common(a: Box, b: Box) -> Box:
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _area(box: Box) -> float:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def find_crossed(page: Page) -> Found:
    """New letters on lines and pictures, where the original had no text."""
    if not page.added:
        return
    before, after = page.pictures()
    unseen = Image.new("L", before.size)  # white is not looked at
    draw = ImageDraw.Draw(unseen)
    for letter in (*page.removed, *page.kept):
        around_ink = _grown(letter.box, max(0.75, 0.1 * letter.size))
        draw.rectangle([v * SCALE for v in around_ink], fill=255)
    for letter in page.added:
        x0, top, x1, bottom = _grown(letter.box, -0.25)
        area = [round(v * SCALE) for v in (x0, top, x1, min(bottom, letter.y))]  # no underlines
        area = (
            max(0, area[0]),
            max(0, area[1]),
            min(before.width, area[2]),
            min(before.height, area[3]),
        )
        if area[2] - area[0] < 3 or area[3] - area[1] < 3:
            continue
        old, new, known = before.crop(area), after.crop(area), unseen.crop(area)
        count = old.width * old.height
        looked_at = Image.composite(Image.new("RGB", old.size, UNSEEN), old, known)
        colours = [x for x in looked_at.getcolors(count) if x[1] != UNSEEN]
        if not colours:
            continue
        background = max(colours)[1]
        flat = Image.new("RGB", old.size, background)
        # What is no longer there in the translation was removed, such as an underline
        ink = ImageChops.darker(_ink(old, flat), _ink(new, flat))
        ink.paste(0, mask=known)
        if ink.histogram()[255] > max(5, CROSSED * count):
            yield Kind.CROSSED, letter.box, letter.text


def _ink(picture: Image.Image, background: Image.Image) -> Image.Image:
    """White where something is drawn."""
    difference = ImageChops.difference(picture, background).convert("L")
    return difference.point(lambda v: 255 * (v > INK))


def _grown(box: Box, by: float) -> Box:
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def find_beyond(page: Page) -> Found:
    """New letters outside of the page, or further out than all letters of the original."""
    inside = [x for x in page.old if x.text]
    if not inside:
        return
    x0, top, x1, bottom = _grown(union(x.box for x in inside), BEYOND)
    for letter in page.added:
        box = letter.box
        if box[0] < x0 or box[1] < top or box[2] > x1 or box[3] > bottom:
            yield Kind.BEYOND, box, letter.text


def find_changed_formulas(page: Page) -> Found:
    """Fractions of which a part was removed."""
    letters = [x for x in page.old if x.text]
    bars = read_bars(page.before)
    for x0, top, x1, bottom in bars:
        border = any(
            abs(y - top) < 0.5 and (abs(u - x1) < 3 or abs(v - x0) < 3) for u, y, v, _ in bars
        )  # a piece of a longer line
        if border or x1 - x0 > 0.6 * page.width:
            continue
        near = [x for x in letters if x0 - 2 < (x.box[0] + x.box[2]) / 2 < x1 + 2]
        above = _row([x for x in near if x.box[3] < top + 1], lambda x, y=top: y - x.box[3])
        below = _row([x for x in near if x.box[1] > bottom - 1], lambda x, y=bottom: x.box[1] - y)
        if not above or not below or not _is_fraction((x0, x1), above, below, letters):
            continue
        size = max(x.size for x in above + below)
        middle = (top + bottom) / 2
        beside = [
            x
            for x in letters
            if x.box[1] - 1 < middle < x.box[3] + 1
            and (0 <= x0 - x.box[2] < 2 * size or 0 <= x.box[0] - x1 < 2 * size)
        ]
        whole = above + below + beside
        if any(x.text in "=<>≤≥" for x in above + below):  # conditions in rows of a table
            continue
        if not _looks_like_mathematics([above, below], beside):
            continue
        if any(x in page.removed for x in whole):
            area = union([(x0, top, x1, bottom), *(x.box for x in whole)])
            rows = (_join(sorted(part, key=lambda x: x.x)) for part in (above, below))
            yield Kind.FORMULA, area, " / ".join(rows)


def _looks_like_mathematics(rows: list[list[Letter]], beside: list[Letter]) -> bool:
    """Whether there is a sign or a subscript, and hardly any ordinary words."""
    letters = [x for row in rows for x in row] + beside
    words = make_words(sorted(letters, key=lambda x: (round(x.y / x.size), x.x)))
    if sum(bool(re.search("[a-z]{4}", word.text)) for word in words) > 6:
        return False
    if any(re.search(r"[=<>≤≥≈×∗∙·∑√+−\uf000-\uf0ff]", x.text) for x in letters):
        return True
    for row in rows:
        size = max(x.size for x in row)
        line = statistics.median(x.y for x in row if x.size > 0.95 * size)
        if any(x.size < 0.85 * size and 0.04 * size < x.y - line < 0.5 * size for x in row):
            return True
    return False


def _row(letters: list[Letter], distance: Callable[[Letter], float]) -> list[Letter]:
    """The letters next to a bar, and the subscripts and brackets in the same line."""
    close = [x for x in letters if distance(x) < 0.6 * x.size]
    if not close:
        return []
    size = max(x.size for x in close)
    return [x for x in letters if distance(x) < 1.2 * size]


def _is_fraction(
    bar: Point, above: list[Letter], below: list[Letter], letters: list[Letter]
) -> bool:
    size = max(x.size for x in above + below)
    middle, widest = sum(bar) / 2, 0.0
    for part in (above, below):
        x0, _, x1, _ = union(x.box for x in part)
        widest = max(widest, x1 - x0)
        if abs((x0 + x1) / 2 - middle) > size:
            return False
        # The line does not go on beside the bar, as it does with an underlined word
        y = statistics.median(x.y for x in part)
        for other in letters:
            if abs(other.y - y) < 0.2 * size and other not in part:
                if 0 <= x0 - other.box[2] < 0.6 * size or 0 <= other.box[0] - x1 < 0.6 * size:
                    return False
    return bar[1] - bar[0] < widest + 2 * size


NAME = r"[A-Za-z0-9_]+"
ORDINAL = re.compile(r"\d+(?:st|nd|rd|th)")


def find_lost_levels(page: Page) -> Found:
    """Names with a subscript, or numbers with an exponent, that are now written flat."""
    old = [p for p in parts_of(page.old_words, NAME) if any(x in page.removed for x in p.letters)]
    new = [p for p in parts_of(page.new_words, NAME) if any(x in page.added for x in p.letters)]
    levelled = {p.text for p in old if len(set(p.levels)) > 1 and not ORDINAL.fullmatch(p.text)}
    # A document may write some of its names flat, and then the translation does so, too
    was_flat = [p for p in old if p.text in levelled and len(set(p.levels)) == 1]
    is_flat = [p for p in new if p.text in levelled and len(set(p.levels)) == 1]
    for part in _without_partner(is_flat, was_flat):
        yield Kind.LEVEL, union(x.box for x in part.letters), part.text


def find_split_words(page: Page) -> Found:
    """Names and words of which one part stayed in its old place while the rest is gone."""
    drawn_again = {
        letter
        for part in parts_of(page.new_words, NAME)
        if any(x in page.added for x in part.letters)
        for letter in part.letters
    }
    for part in parts_of(page.old_words, NAME):
        # A letter of a new text can be in an old place by chance
        left = [x for x in part.letters if x in page.stayed and page.stayed[x] not in drawn_again]
        if left and any(x in page.removed for x in part.letters):
            yield Kind.SPLIT, union(x.box for x in left), f"{part.text} → {_join(left)}"


def _join(letters: Iterable[Letter]) -> str:
    return "".join(x.text for x in letters)


DIGITS = dict(zip("0123456789", ("零", "一", "二兩", *"三四五六七八九"), strict=True)) | {
    "10": "十"
}
NUMBER = r"\d+(?:[.,]\d+)*"
# Names that a translation has to keep: with a digit, an underscore or a capital in the middle,
# but not two words without a space, such as ofResearch
FIXED = re.compile(
    r"(?!(?:of|the|in|on|and|for|to|by|if|is)[A-Z])(?=.*[A-Za-z]).*(?:\d|\w_\w|[a-z][A-Z])"
)


def find_lost_numbers(page: Page) -> Found:
    old = [p for p in _numbers(page.old_words) if any(x in page.removed for x in p.letters)]
    new = [p for p in _numbers(page.new_words) if any(x in page.added for x in p.letters)]
    # Numbers in a name that has lost its levels are another kind of fault
    flat = {text for _, _, text in find_lost_levels(page)}
    signs = [x for x in page.added if x.text in "零一二兩三四五六七八九十"]
    for part in _without_partner(old, new):
        first = part.letters[0]
        written = DIGITS.get(part.text, ())
        near = any(x.text in written and abs(x.y - first.y) < 6 * first.size for x in signs)
        if not near and not any(part.text in text for text in flat):
            yield Kind.NUMBER, union(x.box for x in part.letters), part.text


def _without_partner(parts: list[Part], others: list[Part]) -> list[Part]:
    """Parts that have no other part with the same text. The nearest ones belong together."""
    places = defaultdict(lambda: ([], []))
    for index, group in enumerate((parts, others)):
        for part in group:
            x, y = part.letters[0].x, part.letters[0].y
            places[part.text][index].append(((x, y), part))
    alone = []
    for mine, theirs in places.values():
        pairs = sorted(
            (abs(x - u) / 3 + abs(y - v), a, b)  # text moves more within a line
            for a, ((x, y), _) in enumerate(mine)
            for b, ((u, v), _) in enumerate(theirs)
        )
        paired, used = set(), set()
        for _, a, b in pairs:
            if a not in paired and b not in used:
                paired.add(a)
                used.add(b)
        alone += [part for a, (_, part) in enumerate(mine) if a not in paired]
    return alone


def _numbers(words: list[Word]) -> Iterator[Part]:
    """Numbers, where an exponent is one of its own."""
    for part in parts_of(words, NUMBER):
        at = 0
        for _, same in groupby(part.levels):
            end = at + len(list(same))
            text = part.text[at:end].strip(".,")
            if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", text):
                text = text.replace(",", "")
            text = re.sub(r"^0+(?=\d)", "", text)  # 03 July becomes 7 月 3 日
            if text:
                yield Part(text, part.letters[at:end], part.levels[at:end])
            at = end


def find_lost_names(page: Page) -> Found:
    new = "".join(word.text for word in page.new_words)  # "1 A" may become "1A"
    seen = set()
    for part in parts_of(page.old_words, NAME):
        if part.text in seen or not any(x in page.removed for x in part.letters):
            continue
        name = part.text
        if part.levels[-1] == 1:  # with the number of a note
            name = "".join(
                x.text for x, level in zip(part.letters, part.levels, strict=True) if level < 1
            )
        name = re.sub(r"(?<=[A-Z0-9])s$", "", name)  # Chinese has no plural
        value = re.fullmatch(r"\d+[A-Za-z]{1,5}", name)  # as 98us, where only the number counts
        if FIXED.match(name) and not value and name not in new:
            seen.add(part.text)
            yield Kind.NAME, union(x.box for x in part.letters), part.text


def find_gone(page: Page) -> Found:
    """Text that was removed, and nothing was written in its place."""
    words = []
    for word in page.old_words:
        letters = [x for x in word.letters if x in page.removed]
        if letters:
            words.append((union(x.box for x in letters), max(x.size for x in letters), word.text))
    added = [x.box for x in page.added]
    for group in _groups(words):
        area = _grown(union(box for box, _, _ in group), 2)
        if _goes_on_above(page, min(group, key=lambda w: (round(w[0][1]), w[0][0]))):
            continue  # the translation needs fewer lines
        if not any(_area(_common(area, box)) > 0 for box in added):
            text = " ".join(text for _, _, text in group)
            if any(c.isalnum() for c in text):
                yield Kind.GONE, area, text


def _goes_on_above(page: Page, first: tuple[Box, float, str]) -> bool:
    """Whether the line above belongs to the same text, but starts with a name that stays."""
    (x0, top, _, _), size, _ = first
    line = [x for x in page.old if x.text and 0 < top - x.y < 1.3 * size and x.x > x0 - size]
    line.sort(key=lambda x: x.x)
    end = x0
    for letter in line:
        if letter.x - end > 1.6 * size:
            return False
        if letter in page.removed:
            return True
        end = letter.end
    return False


def _groups(words: list[tuple[Box, float, str]]) -> list[list[tuple[Box, float, str]]]:
    """Words that stand close together."""
    groups: list[list[tuple[Box, float, str]]] = []
    for word in words:
        (x0, top, x1, bottom), size, _ = word
        # Word processors leave wide gaps between lines
        box = x0 - 1.6 * size, top - 1.5 * size, x1 + 1.6 * size, bottom + 1.5 * size
        near = [g for g in groups if any(_area(_common(box, w[0])) > 0 for w in g)]
        groups = [g for g in groups if g not in near]
        groups.append([w for g in near for w in g] + [word])
    return groups


CHECKS = (
    find_overlaps,
    find_crossed,
    find_beyond,
    find_changed_formulas,
    find_lost_levels,
    find_split_words,
    find_lost_numbers,
    find_lost_names,
    find_gone,
)


def find_faults(number: int, before: pdfium.PdfPage, after: pdfium.PdfPage) -> list[Fault]:
    page = Page(before, after)
    faults: list[Fault] = []
    for check in CHECKS:
        for kind, box, text in check(page):
            for fault in faults:
                if fault.kind == kind and _area(_common(_grown(fault.box, NEAR), box)) > 0:
                    fault.box = union([fault.box, box])
                    fault.text += " " + text if len(text) > 1 else text
                    break
            else:
                faults.append(Fault(number, kind, box, text))
    return faults


# ---------------------------------------------------------------- whole files


def compare(original: Path, translated: Path, numbers: list[int] | None = None) -> list[Fault]:
    """The faults of all pages. ``numbers`` are the pages of the original in the translation."""
    with pdfium.PdfDocument(original) as before, pdfium.PdfDocument(translated) as after:
        numbers = numbers or list(range(1, len(before) + 1))
        if len(numbers) != len(after):
            raise ValueError(f"{len(numbers)} pages expected, but the translation has {len(after)}")
    pairs = list(enumerate(numbers))
    chunks = [pairs[i : i + CHUNK] for i in range(0, len(pairs), CHUNK)]
    workers = min((os.cpu_count() or 1) // 2, 8, len(chunks))
    if workers < 2:
        return [fault for chunk in chunks for fault in compare_pages(original, translated, chunk)]
    with ProcessPoolExecutor(workers, multiprocessing.get_context("spawn")) as pool:
        jobs = [pool.submit(compare_pages, original, translated, chunk) for chunk in chunks]
        return [fault for job in jobs for fault in job.result()]


def compare_pages(original: Path, translated: Path, pairs: list[tuple[int, int]]) -> list[Fault]:
    faults = []
    with pdfium.PdfDocument(original) as before, pdfium.PdfDocument(translated) as after:
        for index, number in pairs:
            pages = before[number - 1], after[index]
            faults += find_faults(number, *pages)
            for page in pages:
                page.close()
    return faults


def parse_pages(text: str) -> list[int]:
    """Turn "8-10,21" into [8, 9, 10, 21]."""
    numbers = set()
    for part in text.split(","):
        first, _, last = part.partition("-")
        numbers.update(range(int(first), int(last or first) + 1))
    return sorted(numbers)


def make_report(faults: list[Fault], name: str, pages: int) -> str:
    bad = {fault.page for fault in faults}
    out = [
        "# 譯文檢查",
        "",
        f"- 檔案：{name}",
        f"- 檢查 {pages} 頁，{len(bad)} 頁有可疑的地方，每 100 頁 {100 * len(bad) / pages:.1f} 頁",
        "",
        "| 種類 | 處 | 頁 |",
        "| --- | --- | --- |",
    ]
    for kind in Kind:
        found = [fault for fault in faults if fault.kind == kind]
        if found:
            out.append(f"| {kind} | {len(found)} | {len({f.page for f in found})} |")
    out += ["", "| 頁 | 種類 | 位置（左, 上） | 文字 |", "| --- | --- | --- | --- |"]
    for fault in sorted(faults, key=lambda f: (f.page, f.box[1])):
        text = " ".join(fault.text.split()).replace("|", "\\|")
        text = text if len(text) <= 60 else text[:60] + "…"
        out.append(
            f"| {fault.page} | {fault.kind} | {fault.box[0]:.0f}, {fault.box[1]:.0f} | {text} |"
        )
    return "\n".join(out) + "\n"


def save_pictures(
    faults: list[Fault], original: Path, translated: Path, numbers: list[int], folder: Path
) -> None:
    """Each page with a fault: original left, translation right, faults in red boxes."""
    folder.mkdir(parents=True, exist_ok=True)
    with pdfium.PdfDocument(original) as before, pdfium.PdfDocument(translated) as after:
        for number in sorted({fault.page for fault in faults}):
            page = Page(before[number - 1], after[numbers.index(number)])
            both = page.pictures()
            sheet = Image.new("RGB", (2 * both[0].width, both[0].height), "white")
            for index, picture in enumerate(both):
                draw = ImageDraw.Draw(picture)
                for fault in (x for x in faults if x.page == number):
                    area = [v * SCALE for v in _grown(fault.box, 2)]
                    draw.rectangle(area, outline="red", width=2)
                sheet.paste(picture, (index * both[0].width, 0))
            sheet.save(folder / f"{original.stem}_{number:04}.png")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("original", type=Path)
    parser.add_argument("translated", type=Path, help="with or without the original beside it")
    parser.add_argument("--pages", help="pages of the original in the translation, as 8-10,21")
    parser.add_argument("--report", type=Path, help="write the report to this file")
    parser.add_argument("--json", type=Path, help="write the faults to this file")
    parser.add_argument("--pictures", type=Path, help="folder for pictures of pages with faults")
    args = parser.parse_args()
    with pdfium.PdfDocument(args.translated) as after:
        count = len(after)
    numbers = parse_pages(args.pages) if args.pages else list(range(1, count + 1))
    faults = compare(args.original, args.translated, numbers if args.pages else None)
    report = make_report(faults, args.translated.name, len(numbers))
    if args.report:
        args.report.write_text(report, encoding="utf-8")
    else:
        print(report)
    if args.json:
        found = [asdict(fault) for fault in faults]
        args.json.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.pictures:
        save_pictures(faults, args.original, args.translated, numbers, args.pictures)
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main())
