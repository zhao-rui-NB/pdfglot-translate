"""Find formulas with fractions, which are spread over several lines.

Their parts look like short lines of text. Nothing in them may move, so they stay as they are.
"""

from __future__ import annotations

import re
from itertools import groupby, pairwise

from .geometry import union
from .lines import PRIVATE, SENTENCE, ink_of, is_lowered
from .model import Box, Line, Shape

# Large brackets and other signs of formulas are often not readable
SIGN = re.compile(rf"[=<>≤≥≪≫≈≅≡∝×·∗{{}}{PRIVATE}]|\(cid:\d+\)")
THICK = 1.6  # of a fraction bar, at most
BESIDE = 2.5  # widest gap between two parts, as a multiple of the font size
LONGER = 1.5  # a bar is not much longer than what stands above or below it, unlike a border
FREE = 0.5  # smallest gap between a numerator and other text in its line
WORDS = 3  # a formula may have names such as "output voltage", but not more words


def find_formulas(lines: list[Line], shapes: list[Shape]) -> list[tuple[Box, list[Line]]]:
    """The area and the lines of each formula."""
    found: list[tuple[Box, list[Line]]] = []
    lines = [line for line in lines if not is_prose(line.text)]
    bars = [x.bbox for x in shapes if x.bbox[3] - x.bbox[1] < min(THICK, x.bbox[2] - x.bbox[0])]
    typed = [line for line in lines if re.fullmatch(r"[_ ]{3,}", line.text)]
    lines = [line for line in lines if line not in typed]
    bars += [(x.box[0], x.baseline + 0.1 * x.size, x.box[2], x.baseline + 1) for x in typed]
    dashed = {bar: line for line in lines for bar in _dashes(line)}
    for bar in [*bars, *dashed]:
        rest = [line for line in lines if line is not dashed.get(bar)]
        parts = [] if goes_on(bar, bars) else _fraction(bar, rest)
        if not parts:
            continue
        box = union([bar, *(line.box for line in parts)])
        parts += [x for x in typed if x.box[0] == bar[0] and x.box[2] == bar[2]]
        while beside := [x for x in lines if x not in parts and _is_beside(x, box)]:
            parts += beside
            box = union([box, *(line.box for line in beside)])
        for other in [x for x in found if any(line in parts for line in x[1])]:
            found.remove(other)
            box = union([box, other[0]])
            parts += [line for line in other[1] if line not in parts]
        found.append((box, parts))
    return [(box, parts) for box, parts in found if _has_sign(parts) or _has_subscript(parts)]


def _dashes(line: Line) -> list[Box]:
    """Fraction bars that are written as a row of dashes after a sign such as "="."""
    found = []
    last = ""
    for dash, run in groupby(ink_of(line), key=lambda glyph: glyph.text == "-"):
        glyphs = list(run)
        if dash and len(glyphs) >= 4 and last in {*"=<>≤≥"}:
            y = line.baseline - 0.3 * line.size
            found.append((glyphs[0].bbox[0], y, glyphs[-1].bbox[2], y + 1))
        last = glyphs[-1].text
    return found


def _has_sign(parts: list[Line]) -> bool:
    return any(SIGN.search(line.text) for line in parts)


def _has_subscript(parts: list[Line]) -> bool:
    """Some equals signs are only drawn, but a name with a subscript is enough as well."""
    if any(is_lowered(glyph) for line in parts for glyph in ink_of(line)):
        return True
    return any(
        0.08 < (low.baseline - line.baseline) / line.size < 0.5
        and -0.2 < (low.box[0] - line.box[2]) / line.size < 0.6
        for line in parts
        for low in parts
    )


def is_prose(text: str) -> bool:
    words = re.findall(r"(?<![\w-])[a-z]{4,}(?!\w)", text)
    return len(words) > WORDS or len(SENTENCE.findall(text)) > 1


def goes_on(bar: Box, bars: list[Box]) -> bool:
    """Whether it is only a piece of a longer line, such as the border of a table."""
    x0, top, x1, _ = bar
    return any(
        abs(other[1] - top) < 0.5 and (abs(other[0] - x1) < 1 or abs(other[2] - x0) < 1)
        for other in bars
    )


def _fraction(bar: Box, lines: list[Line]) -> list[Line]:
    """The lines right above and below a bar, if both have a part that belongs only to it."""
    x0, top, x1, bottom = bar
    middle = (top + bottom) / 2
    above, below = [], []
    for line in lines:
        depth = (middle - line.baseline) / line.size
        if -0.35 < depth < 1.1:
            above.append(line)
        elif -1.6 < depth < -0.5:
            below.append(line)
    if not all(any(_is_free(line, x0, x1) for line in part) for part in (above, below)):
        return []
    size = max(line.size for line in above + below)
    if any(_is_row(part, x0, x1) for part in (above, below)):
        return []
    parts = _extent(above, x0, x1), _extent(below, x0, x1)
    if x1 - x0 > max(part[2] - part[0] for part in parts) + LONGER * size:
        return []
    if any(abs(part[0] + part[2] - x0 - x1) > 2 * size for part in parts):
        return []  # not in the middle, so the bar belongs to a table or a heading
    return [line for line in above + below if _over(line, x0, x1)]


def _over(line: Line, x0: float, x1: float) -> list[Box]:
    return [g.bbox for g in ink_of(line) if _is_over(g.bbox, x0, x1)]


def _is_over(box: Box, x0: float, x1: float) -> bool:
    return x0 - 2 < (box[0] + box[2]) / 2 < x1 + 2


def _is_row(lines: list[Line], x0: float, x1: float) -> bool:
    """Whether it is a row of a table: with wide gaps, or a condition such as "VCC = 5 V"."""
    ink = [g for line in lines for g in ink_of(line) if _is_over(g.bbox, x0, x1)]
    ink.sort(key=lambda g: g.bbox[0])
    gaps = (b.bbox[0] - a.bbox[2] > BESIDE * a.size for a, b in pairwise(ink))
    return any(gaps) or any(g.text in "=<>≤≥" for g in ink)


def _extent(lines: list[Line], x0: float, x1: float) -> Box:
    return union(box for line in lines for box in _over(line, x0, x1))


def _is_free(line: Line, x0: float, x1: float) -> bool:
    """Whether a part of the line is above or below the bar, with a gap on both sides."""
    over = _over(line, x0, x1)
    if not over:
        return False
    left, right = over[0][0], max(box[2] for box in over)
    others = [g.bbox for g in ink_of(line) if g.text.isalnum() and g.bbox not in over]
    gap = FREE * line.size
    return all(box[2] < left - gap or box[0] > right + gap for box in others)


def _is_beside(line: Line, box: Box) -> bool:
    middle = line.baseline - 0.3 * line.size
    gap = max(line.box[0] - box[2], box[0] - line.box[2])
    return box[1] < middle < box[3] and gap < BESIDE * line.size
