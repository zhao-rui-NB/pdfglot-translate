"""Divide a page into columns by its white space, and find the running text in them.

Two columns can stand so close together that a row of both looks like one line. The empty strip
between them shows what the row alone does not: it goes down through many rows, and the text on
one of its sides starts or ends exactly there.
"""

from __future__ import annotations

import re
import statistics
from bisect import bisect_right
from collections import defaultdict
from itertools import pairwise
from math import isfinite
from typing import NamedTuple

from .geometry import union
from .lines import BULLETS, end_with_next_word, readable, runs_on
from .model import Box, Glyph, Line

STRIP = 0.5  # smallest width of an empty strip, in letter sizes
WIDE = 8  # letter sizes; narrower text can be a list marker, a label or a number
ALIGNED = 4  # rows that must start or end at the strip
CLEAR = 0.8  # smallest gap in a row above or below the columns, in letter sizes
LABEL = re.compile(  # stands before the text of its own column
    rf"[{BULLETS}>]|\(?\w{{1,3}}[.)]|\[\w+\]|[A-Z]?\d+(?:\.\d+)*|(?:Note|Figure|Table)[ \w]*[.:]",
    re.I,
)
EQUATION = re.compile(r"\(\d+(?:\.\d+)*\w?\)")  # its number stands at the end of the column


class _Piece(NamedTuple):
    """Text of one row without a gap that could be a strip."""

    text: str
    box: Box
    size: float
    row: int
    mono: bool


def find_strips(glyphs: list[Glyph]) -> list[Box]:
    """Empty strips with a column of text on both sides."""
    pieces = _find_pieces(glyphs)
    found: list[Box] = []
    for side in (0, 2):  # the text behind a strip starts there, the text before it ends there
        for place, size in _find_edges(pieces, side):
            start, end = (
                (place - STRIP * size, place) if side == 0 else (place, place + STRIP * size)
            )
            for part in _open_parts(pieces, start, end):
                if strip := _between_columns(pieces, part, side):
                    found.append(_extend(pieces, strip))
    # Next to a longer strip there is no room for a column, only for the ends of some words
    size = statistics.median(piece.size for piece in pieces) if pieces else 0
    kept: list[Box] = []
    for strip in sorted(found, key=lambda s: s[1] - s[3]):
        for number, s in enumerate(kept):
            if s[1] < strip[3] and s[3] > strip[1] and abs(s[0] - strip[0]) < WIDE * size:
                if abs(s[0] - strip[0]) < size:  # the same one, found from its other side
                    kept[number] = s[0], min(s[1], strip[1]), s[2], max(s[3], strip[3])
                break
        else:
            kept.append(strip)
    return kept


def side_of(box: Box, baseline: float, strips: list[Box]) -> tuple[int, ...]:
    """On which side of every strip something stands, 0 if it is above or below the strip."""
    x = (box[0] + box[2]) / 2
    return tuple(
        0 if not s[1] < baseline < s[3] else 1 if x < (s[0] + s[2]) / 2 else 2 for s in strips
    )


def divide(glyphs: list[Glyph], strips: list[Box]) -> list[list[Glyph]]:
    """Sort glyphs by the sides of the strips on which they stand."""
    if not strips:
        return [glyphs]
    parts: dict[tuple[int, ...], list[Glyph]] = defaultdict(list)
    for glyph in glyphs:
        parts[side_of(glyph.bbox, glyph.origin[1], strips)].append(glyph)
    return list(parts.values())


def find_running_text(lines: list[Line]) -> list[list[Line]]:
    """Groups of lines in which sentences go on from one line to the next.

    Rows of a table or a list stand below each other as well, but each of them ends by itself.
    """
    runs: list[list[Line]] = []
    for line in lines:
        for run in reversed(runs):
            last, size = run[-1], line.size
            level = min(abs(line.box[0] - x.box[0]) for x in (last, run[0])) < 3 * size
            near = 0.9 * size < line.baseline - last.baseline < 1.7 * size
            if level and near and abs(last.size - size) < 0.6:
                run.append(line)
                break
        else:
            runs.append([line])
    return [part for run in runs for part in _find_sentences(run)]


def _find_sentences(run: list[Line]) -> list[list[Line]]:
    """The parts of a column in which every line is full or clearly goes on in the next one."""
    end = max(line.box[2] for line in run)
    parts = [[run[0]]]
    for last, line in pairwise(run):
        full = not re.search(r"[.:;]$", last.text) and end_with_next_word(last, line) > end
        if not full and not runs_on(last, line):
            parts.append([])
        parts[-1].append(line)
    parts = [part for part in parts if len(part) > 1 and _is_text(part)]
    return parts if any(len(part) > 2 for part in parts) else []


def _is_text(lines: list[Line]) -> bool:
    width = statistics.median((line.box[2] - line.box[0]) / line.size for line in lines)
    words = statistics.median(len(line.text.split()) for line in lines)
    going = sum(runs_on(*two) for two in pairwise(lines))
    return width >= WIDE and words >= 4 and going >= (len(lines) - 1) / 2


def _find_pieces(glyphs: list[Glyph]) -> list[_Piece]:
    rows: dict[int, list[Glyph]] = defaultdict(list)
    for glyph in glyphs:
        if glyph.text.strip():
            rows[round(glyph.origin[1])].append(glyph)
    pieces = []
    for row, ink in sorted(rows.items()):
        parts: list[list[Glyph]] = []
        end = float("-inf")
        for glyph in sorted(ink, key=lambda g: g.bbox[0]):
            last = parts[-1][-1] if parts else glyph
            dots = last.text == glyph.text == "."  # the dots of a table of contents
            if glyph.bbox[0] - end > (2 if dots else STRIP) * max(last.size, glyph.size):
                parts.append([])
            parts[-1].append(glyph)
            end = max(end, glyph.bbox[2])
        for part in parts:
            size = statistics.median(g.size for g in part)
            text, mono = "".join(map(readable, part)), all(g.mono for g in part)
            pieces.append(_Piece(text, union(g.bbox for g in part), size, row, mono))
    return pieces


def _find_edges(pieces: list[_Piece], side: int) -> list[tuple[float, float]]:
    """Places where pieces of several rows start (side 0) or end (side 2), and their size."""
    # The letters of code stand below each other everywhere
    ordered = sorted((x for x in pieces if not x.mono), key=lambda piece: piece.box[side])
    places = [piece.box[side] for piece in ordered]
    found = []
    number = 0
    while number < len(ordered):
        end = bisect_right(places, places[number] + 1)
        same = ordered[number:end]
        if len({piece.row for piece in same}) >= ALIGNED:
            place = places[number] if side == 0 else places[end - 1]
            found.append((place, statistics.median(piece.size for piece in same)))
            number = end
        else:
            number += 1
    return found


def _open_parts(pieces: list[_Piece], start: float, end: float) -> list[Box]:
    """The parts of a strip through which no word runs."""
    across = sorted(
        (piece.box[1], piece.box[3])
        for piece in pieces
        if piece.box[0] < end - 0.1 and piece.box[2] > start + 0.1
    )
    stops, bottom = [], float("-inf")
    for top, low in [*across, (float("inf"), float("inf"))]:
        if top > bottom:
            stops.append((start, bottom, end, top))
        bottom = max(bottom, low)
    return stops


def _between_columns(pieces: list[_Piece], part: Box, side: int) -> Box | None:
    """The height in which a strip divides two columns.

    There must be running text on both sides, and one of them is aligned at the strip.
    """
    x0, top, x1, bottom = part
    rows: tuple[dict[int, list[_Piece]], ...] = defaultdict(list), defaultdict(list)
    for piece in pieces:
        if top <= piece.box[1] and piece.box[3] <= bottom:
            rows[piece.box[0] > x0][piece.row].append(piece)
    place, near = (x1, rows[1]) if side == 0 else (x0, rows[0])
    aligned = [w for row in near.values() for w in row if abs(w.box[side] - place) <= 1]
    if len({piece.row for piece in aligned}) < ALIGNED:
        return None
    first, end = min(w.box[1] for w in aligned), max(w.box[3] for w in aligned)
    size = (x1 - x0) / STRIP
    before, behind = (
        [y for y, row in half.items() if _length(row, last) >= WIDE]
        for half, last in zip(rows, (True, False), strict=True)
    )
    if not before or not behind:
        return None
    # The rows of two columns are not always on the same height, and the last one can be short
    start, stop = max(before[0], behind[0]) - 1.5 * size, min(before[-1], behind[-1]) + 1.5 * size
    if any(sum(start <= y <= stop for y in half) < 2 for half in (before, behind)):
        return None
    text = [piece for row in rows[0].values() for piece in row if first < piece.row < end + size]
    labels = [x for x in text if x0 - x.box[2] < 3 * size and LABEL.fullmatch(x.text)]
    ends = [row[0].box[2] for y, row in rows[0].items() if y in before]  # sorted by _length
    if any(not _is_raised(x, text) and not _is_equation(x, ends) for x in labels):
        return None
    return x0, first, x1, end + 0.35 * size  # with the low letters of the last row


def _extend(pieces: list[_Piece], strip: Box) -> Box:
    """Let a strip go on up and down until text runs across the middle of the gap.

    Above and below there may be too few rows to find it, such as a caption in each column.
    """
    x0, top, x1, bottom = strip
    beside = [piece.box for piece in pieces if top <= piece.row <= bottom]
    left = max((box[2] for box in beside if box[2] <= x0 + 1), default=x0)
    right = min((box[0] for box in beside if box[0] >= x1 - 1), default=x1)
    middle, half = (left + right) / 2, (x1 - x0) / 2
    rows: dict[int, list[_Piece]] = defaultdict(list)
    for piece in pieces:
        rows[piece.row].append(piece)
    first, last = float("-inf"), float("inf")
    beside_text = [top, bottom]  # heights where there is text on both sides
    for row, texts in rows.items():
        size = max(x.size for x in texts)
        start = max((x.box[2] for x in texts if x.box[0] < middle), default=float("-inf"))
        end = min((x.box[0] for x in texts if x.box[0] >= middle), default=float("inf"))
        near = [x for x in texts if x.box[2] == start and end - start < 3 * size]
        upper, lower = min(x.box[1] for x in texts), max(x.box[3] for x in texts) + 0.35 * size
        if (
            start > middle - half
            or end < middle + half
            or end - start < CLEAR * size
            or any(LABEL.fullmatch(x.text) for x in near)
            or _is_row_of_table(texts, middle)
        ):
            if row < top:
                first = max(first, lower)
            elif row > bottom:
                last = min(last, upper)
        elif isfinite(start) and isfinite(end):
            beside_text += [upper, lower]
    beside_text = [y for y in beside_text if first <= y <= last] or [top, bottom]
    return (
        middle - half,
        min(top, *beside_text),
        middle + half,
        max(bottom, *beside_text),
    )


def _is_row_of_table(texts: list[_Piece], middle: float) -> bool:
    """Whether there is another wide gap than the one between the columns."""
    ordered = sorted(texts, key=lambda piece: piece.box[0])
    return any(
        b.box[0] - a.box[2] > 1.8 * a.size and not a.box[2] <= middle <= b.box[0]
        for a, b in pairwise(ordered)
    )


def _is_equation(piece: _Piece, ends: list[float]) -> bool:
    """Whether it is the number of an equation, which ends with the lines of its column."""
    level = sum(abs(piece.box[2] - end) < 1 for end in ends)
    return level >= 2 and bool(EQUATION.fullmatch(piece.text))


def _is_raised(piece: _Piece, pieces: list[_Piece]) -> bool:
    """Whether it stands right behind a word of another row, as the number of a footnote."""
    left, top, _, bottom = piece.box
    return any(
        other.row != piece.row
        and other.box[1] < bottom
        and other.box[3] > top
        and abs(left - other.box[2]) < STRIP * other.size
        for other in pieces
    )


def _length(pieces: list[_Piece], last: bool) -> float:
    """How long the text next to a strip is, up to a very wide gap, in letter sizes."""
    if not pieces:
        return 0
    pieces.sort(key=lambda piece: piece.box[0], reverse=last)
    first = end = pieces[0]
    if not re.search(r"[^\W\d_]", first.text):
        return 0  # numbers, or the dots of a table of contents
    for a, b in pairwise(pieces):
        gap = a.box[0] - b.box[2] if last else b.box[0] - a.box[2]
        if gap > 1.8 * first.size:
            break
        end = b
    left, right = (end, first) if last else (first, end)
    return (right.box[2] - left.box[0]) / first.size
