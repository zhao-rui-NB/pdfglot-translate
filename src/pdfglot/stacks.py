"""Find small formulas inside a sentence, such as a fraction, a root or a word with a bar above.

Their parts stand above each other, so a translation can only move them as one piece.
"""

from __future__ import annotations

import re
from dataclasses import replace
from itertools import groupby, pairwise

from .formulas import goes_on, is_prose
from .geometry import union
from .lines import HANGING, ROOT, ink_of, is_lowered, make_line
from .model import Box, Glyph, Line, Shape, Stack

THICK = 1.6  # of a bar, at most
NEAR = 1.2  # widest gap between a fraction and the text beside it, in letter sizes
SHORT = 12  # letters of an exponent or an index, at most
SIGN = re.compile(r"[=<>≤≥≈∈×·∗/+−-]?")


def join_stacks(lines: list[Line], shapes: list[Shape]) -> list[Line]:
    """Put the parts of such formulas into the line of their sentence."""
    thin = [s for s in shapes if s.bbox[3] - s.bbox[1] < THICK and s.bbox[2] - s.bbox[0] > 2]
    boxes = [s.bbox for s in thin]
    bars = [s for s in thin if not goes_on(s.bbox, boxes)]
    used: set[Shape] = set()
    for bar in sorted(bars, key=lambda s: s.bbox[0] - s.bbox[2]):  # the widest first
        if bar not in used:
            lines, shapes_of_stack = _add_fraction(lines, bar, bars) or (lines, [])
            used.update(shapes_of_stack)
    for bar in bars:
        if bar not in used:
            lines = _add_overline(lines, bar) or lines
    lines = _add_small_lines(lines)
    lines = [_join_neighbours(_join_overlapping(line)) for line in lines]
    return sorted(lines, key=lambda line: (line.baseline, line.box[0]))


def shapes_in(lines: list[Line]) -> set[Shape]:
    """The bars that belong to a formula in these lines."""
    return {shape for line in lines for g in line.glyphs if g.stack for shape in g.stack.shapes}


def _add_fraction(
    lines: list[Line], bar: Shape, bars: list[Shape]
) -> tuple[list[Line], list[Shape]] | None:
    x0, top, x1, bottom = bar.bbox
    y = (top + bottom) / 2
    parts = [
        line
        for line in lines
        if x0 - 2 < line.box[0]
        and line.box[2] < x1 + 2
        and -1.1 * line.size < line.baseline - y < 1.6 * line.size
    ]
    if not any(line.baseline < y + 0.1 * line.size for line in parts) or not any(
        line.baseline > y + 0.5 * line.size for line in parts
    ):
        return None
    hosts = _hosts(lines, parts, bar.bbox)
    if not hosts or not _in_sentence(hosts, lines):
        return None
    glyphs = [g for line in sorted(parts, key=lambda x: x.baseline) for g in ink_of(line)]
    box = union([bar.bbox, *(g.bbox for g in glyphs)])
    shapes = [bar]
    for other in bars:
        if other is not bar and x0 - 2 < other.bbox[0] and other.bbox[2] < x1 + 2:
            if box[1] - 2 < other.bbox[1] and other.bbox[3] < box[3] + 2:
                shapes.append(other)
    joined = _with_stack(hosts, glyphs, shapes)
    return [x for x in lines if x not in parts and x not in hosts] + [joined], shapes


def _hosts(lines: list[Line], parts: list[Line], bar: Box) -> list[Line]:
    """The text of the line in which a fraction stands: around it, or only on one side."""
    x0, top, x1, _ = bar
    level = [
        line
        for line in lines
        if line not in parts and 0.1 < (line.baseline - top) / line.size < 0.5
    ]
    for line in level:
        ink = ink_of(line)
        if line.box[0] < x0 and line.box[2] > x1:
            free = all(g.bbox[2] < x0 + 1 or g.bbox[0] > x1 - 1 for g in ink)
            return [line] if free else []
    left = [x for x in level if x.box[2] < x0 + 1 and x0 - x.box[2] < NEAR * x.size]
    right = [x for x in level if x.box[0] > x1 - 1 and x.box[0] - x1 < NEAR * x.size]
    hosts = [*left[-1:], *right[:1]]
    if len(hosts) == 2 and abs(hosts[0].baseline - hosts[1].baseline) > 0.1 * hosts[0].size:
        return hosts[:1]
    return hosts


def _in_sentence(hosts: list[Line], lines: list[Line]) -> bool:
    if is_prose(" ".join(line.text for line in hosts)):
        return True
    first = hosts[0]
    return any(  # the last words of a paragraph
        abs(x.box[0] - first.box[0]) < 1
        and abs(x.size - first.size) < 0.6
        and 0 < first.baseline - x.baseline < 1.9 * first.size
        and is_prose(x.text)
        for x in lines
    )


def _add_overline(lines: list[Line], bar: Shape) -> list[Line] | None:
    """The bar above a word, or the one that belongs to a root."""
    x0, top, x1, bottom = bar.bbox
    y = (top + bottom) / 2
    for line in lines:
        if not 0.55 < (line.baseline - y) / line.size < 1.25 or not _is_text(line.text):
            continue
        ink = ink_of(line)
        near = 0.35 * line.size
        below = _as_wide_as(bar.bbox, line)
        if not below:
            continue
        roots = [
            (other, g)
            for other in lines
            for g in ink_of(other)
            if g.text == ROOT and abs(g.bbox[2] - x0) < near and abs(g.origin[1] - y) < 2 * g.size
        ]
        if not roots and (
            any(_stands_on(other, bar.bbox) for other in lines) or not _is_word(below, ink)
        ):
            continue  # it may as well be the line under a word, or a border
        rest = [other for other, _ in roots[:1] if other is not line and len(ink_of(other)) == 1]
        if roots and roots[0][0] is not line and not rest:
            continue
        joined = _with_stack([line], [*(g for _, g in roots[:1]), *below], [bar])
        return [x for x in lines if x is not line and x not in rest] + [joined]
    return None


def _is_text(text: str) -> bool:
    """Whether a line is more than a name or a label. The end of a sentence may be short."""
    several = len(re.findall(r"[A-Za-z]{2,}", text)) > 4 and re.search(r"\b[a-z]{4}", text)
    return bool(several) or is_prose(text)


def _as_wide_as(bar: Box, line: Line) -> list[Glyph]:
    """The letters of a line above or below a bar, if they are as wide as the bar."""
    x0, _, x1, _ = bar
    found = [g for g in ink_of(line) if x0 - 1 < (g.bbox[0] + g.bbox[2]) / 2 < x1 + 1]
    while found and found[0].text in "([{":
        del found[0]
    while found and found[-1].text in ")]}.,:;":
        del found[-1]
    if not found:
        return []
    start, end = min(g.bbox[0] for g in found), max(g.bbox[2] for g in found)
    return found if max(abs(start - x0), abs(end - x1)) <= 0.35 * line.size else []


def _is_word(part: list[Glyph], ink: list[Glyph], several: bool = False) -> bool:
    """Whether the letters are one word, or several, and all of it."""
    ordered = sorted(ink, key=lambda g: g.bbox[0])
    first, last = ordered.index(part[0]), ordered.index(part[-1])
    for left, right in pairwise(ordered[max(0, first - 1) : last + 2]):
        apart = right.bbox[0] - left.bbox[2] > 0.15 * right.size
        both = left in part and right in part
        if both and several:
            continue
        if apart == both and (both or (left.text.isalnum() and right.text.isalnum())):
            return False
    return True


def _stands_on(line: Line, bar: Box) -> bool:
    """Whether it may be the line under a word."""
    word = _as_wide_as(bar, line)
    near = -0.05 < (bar[1] - line.baseline) / line.size < 0.4
    return near and bool(word) and _is_word(word, ink_of(line), several=True)


def _add_small_lines(lines: list[Line]) -> list[Line]:
    """Indices and exponents that stand above each other could not all be sorted into a line."""
    short = [x for x in lines if len(ink_of(x)) <= SHORT]
    for small in sorted(short, key=lambda x: x.box[0]):
        for line in lines:
            rise = (line.baseline - small.baseline) / line.size
            if small.size > 0.85 * line.size or not 0.05 < abs(rise) < 0.7:
                continue
            longer = len(ink_of(line)) > len(ink_of(small)) or small.size < 0.75 * line.size
            if not longer or not _touches(small, line):
                continue
            box = small.box
            word = _word_at(line, box)
            after = [  # what follows an exponent was cut off by the space for it
                x
                for x in lines
                if x is not small
                and abs(x.baseline - line.baseline) < 0.1 * line.size
                and -1 < x.box[0] - max(box[2], line.box[2]) < 0.3 * line.size
            ][:1]
            joined = _with_stack([line, *after], [*word, *ink_of(small)], [])
            lines = [x for x in lines if x not in (line, small, *after)] + [joined]
            break
    return lines


def _word_at(line: Line, box: Box) -> list[Glyph]:
    """What stands above or below a small line, and the letters it belongs to."""
    word: list[Glyph] = []
    for glyph in sorted(ink_of(line), key=lambda g: -g.bbox[0]):
        if glyph.stack or glyph.bbox[0] >= box[2]:
            continue
        end = min([box[0], *(g.bbox[0] for g in word)])
        near = glyph.bbox[2] > end - 0.1 * line.size
        if not near or not (glyph.text.isalnum() or glyph.bbox[2] > box[0]):
            break
        word.append(glyph)
    word.reverse()
    end = box[2]
    for glyph in ink_of(line):  # a longer index goes on behind the exponent
        near = -0.1 * line.size < glyph.bbox[0] - end < 0.1 * line.size
        if near and is_lowered(glyph) and not glyph.stack:
            word.append(glyph)
            end = glyph.bbox[2]
    return word


def _touches(small: Line, line: Line) -> bool:
    near = 0.2 * line.size
    return any(
        -near < small.box[0] - g.bbox[2] < near or g.bbox[0] < small.box[0] < g.bbox[2]
        for g in ink_of(line)
        if not g.stack
    )


def _join_overlapping(line: Line) -> Line:
    """An index right below an exponent. Both follow the same letter."""
    ink = sorted((g for g in ink_of(line) if not g.stack), key=lambda g: g.bbox[0])
    groups: list[list[Glyph]] = []
    for glyph in ink:
        if groups and glyph.bbox[0] < max(g.bbox[2] for g in groups[-1]) + 0.1 * line.size:
            groups[-1].append(glyph)
        else:
            groups.append([glyph])
    for group in groups:
        moved = [g for g in group if abs(g.rise) > 0.08 * g.size]
        if any(
            a.rise * b.rise < 0 and a.bbox[0] < b.bbox[2] - 0.5 and b.bbox[0] < a.bbox[2] - 0.5
            for a in moved
            for b in moved
        ):
            line = _with_stack([line], group, [])
    return line


def _join_neighbours(line: Line) -> Line:
    """Several formulas with only a sign between them are one, so that a model has less to keep."""
    parts = [(stack, list(part)) for stack, part in groupby(line.glyphs, key=lambda g: g.stack)]
    for number, (stack, _) in enumerate(parts):
        for last in (number + 1, number + 2):
            between = "".join(g.text for _, part in parts[number + 1 : last] for g in part)
            if last < len(parts) and stack and parts[last][0] and SIGN.fullmatch(between.strip()):
                joined = [g for _, part in parts[number : last + 1] for g in part if g.text.strip()]
                shapes = [*stack.shapes, *parts[last][0].shapes]
                return _join_neighbours(_with_stack([line], joined, shapes))
    return line


def _ink_box(glyph: Glyph) -> Box:
    x0, top, x1, bottom = glyph.bbox
    if HANGING.search(glyph.font_name) and glyph.text == ROOT:
        top, bottom = glyph.origin[1], glyph.origin[1] + glyph.size
    return x0, top, x1, bottom


def _with_stack(hosts: list[Line], glyphs: list[Glyph], shapes: list[Shape]) -> Line:
    """One line from the text on both sides and the formula between."""
    base = max(hosts, key=lambda line: len(line.glyphs))
    boxes = [_ink_box(g) for g in glyphs]
    stack = Stack(union([*boxes, *(s.bbox for s in shapes)]), tuple(shapes))
    inside = [replace(g, stack=stack, rise=base.baseline - g.origin[1]) for g in glyphs]
    text = [g for line in hosts for g in line.glyphs if g not in glyphs]
    items = [(g.stack.box[0] if g.stack else g.bbox[0], g) for g in [*text, *inside]]
    items.sort(key=lambda item: item[0])

    pieces: list[tuple[str, Glyph | None]] = []
    end = None
    for key, group in groupby((g for _, g in items), key=lambda g: g.stack):
        part = list(group)
        if not any(g.text.strip() for g in part):
            continue
        if key:
            start, new, right = key.box[0], [(g.text, g) for g in part], key.box[2]
        else:
            line = make_line(part)
            start, new, right = line.box[0], line.pieces, line.box[2]
        if end is not None and start - end > 0.17 * base.size:
            pieces.append((" ", None))
        pieces += new
        end = right
    ordered = [g for _, g in items]
    box = union([*(line.box for line in hosts), stack.box])
    return replace(base, glyphs=ordered, box=box, pieces=pieces)
