"""Divide a page into columns by its white space, before any line is read.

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
from typing import NamedTuple

from .geometry import union
from .lines import BULLETS, readable
from .model import Box, Glyph

STRIP = 0.5  # smallest width of an empty strip, in letter sizes
WIDE = 8  # letter sizes; narrower text can be a list marker, a label or a number
ALIGNED = 4  # rows that must start or end at the strip
LABEL = re.compile(  # stands before the text of its own column
    rf"[{BULLETS}>]|\(?\w{{1,3}}[.)]|\[\w+\]|[A-Z]?\d+(?:\.\d+)*|(?:Note|Figure|Table)[ \w]*[.:]",
    re.I,
)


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
                    found.append(strip)
    return found


def divide(glyphs: list[Glyph], strips: list[Box]) -> list[list[Glyph]]:
    """Sort glyphs by the sides of the strips on which they stand."""
    if not strips:
        return [glyphs]
    parts: dict[tuple[int, ...], list[Glyph]] = defaultdict(list)
    for glyph in glyphs:
        x, y = (glyph.bbox[0] + glyph.bbox[2]) / 2, glyph.origin[1]
        sides = (0 if not s[1] < y < s[3] else 1 if x < (s[0] + s[2]) / 2 else 2 for s in strips)
        parts[tuple(sides)].append(glyph)
    return list(parts.values())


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
    if any(not _is_raised(label, text) for label in labels):
        return None
    return x0, first, x1, end + 0.35 * size  # with the low letters of the last row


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
