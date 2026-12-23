"""Find small formulas inside a sentence, such as a fraction, a root or a word with a bar above.

Their parts stand above each other, so a translation can only move them as one piece.
"""

from __future__ import annotations

import re
from dataclasses import replace
from itertools import groupby, pairwise

from .formulas import goes_on, is_prose
from .geometry import union
from .lines import hangs, ink_of, is_lowered, is_raised, make_line
from .model import Box, Glyph, Line, Shape, Stack
from .tex import NOT, ROOT

THICK = 1.6  # of a bar, at most
NEAR = 1.2  # widest gap between a fraction and the text beside it, in letter sizes
ACCENT = re.compile("[ˆ˜¯˙˘ˇ`´⃗]")
SUMS = "∑∏∫"
SHORT = 12  # letters of an exponent or an index, at most
SIGN = re.compile(r"[=<>≤≥≈∈×·∗/+−-]?")


def join_stacks(lines: list[Line], shapes: list[Shape]) -> list[Line]:
    """Put the parts of such formulas into the line of their sentence."""
    lines = _place_accents(lines)
    thin = [s for s in shapes if s.bbox[3] - s.bbox[1] < THICK and s.bbox[2] - s.bbox[0] > 2]
    boxes = [s.bbox for s in thin]
    bars = [s for s in thin if not goes_on(s.bbox, boxes)]
    slanted = [s for s in shapes if s.ends and s.bbox[3] - s.bbox[1] < 30]
    roots = {bar: root for bar in bars if (root := _drawn_root(bar, slanted))}
    used: set[Shape] = set()
    for bar in sorted(bars, key=lambda s: s.bbox[0] - s.bbox[2]):  # the widest first
        if bar not in used and bar not in roots:
            lines, shapes_of_stack = _add_fraction(lines, bar, bars, roots) or (lines, [])
            used.update(shapes_of_stack)
    for bar in bars:
        if bar not in used:
            lines = _add_overline(lines, bar, roots.get(bar, [])) or lines
    lines = _add_limits(lines)
    lines = _add_small_lines(lines)
    lines = [_join_accents(_join_strokes(line)) for line in lines]
    lines = [_join_neighbours(_join_overlapping(line)) for line in lines]
    return sorted(lines, key=lambda line: (line.baseline, line.box[0]))


def shapes_in(lines: list[Line]) -> set[Shape]:
    """The bars that belong to a formula in these lines."""
    return {shape for line in lines for g in line.glyphs if g.stack for shape in g.stack.shapes}


def _drawn_root(bar: Shape, slanted: list[Shape]) -> list[Shape]:
    """The strokes of a root sign that is drawn with lines, from the start of its bar."""
    found: list[Shape] = []
    point = bar.bbox[0], (bar.bbox[1] + bar.bbox[3]) / 2
    while len(found) < 4:
        for shape in slanted:
            away = {end: max(abs(end[0] - point[0]), abs(end[1] - point[1])) for end in shape.ends}
            ends = sorted(shape.ends, key=away.__getitem__)
            near = away[ends[0]] < 0.6
            if near and shape is not bar and shape not in found and ends[1][0] < point[0]:
                found.append(shape)
                point = ends[1]
                break
        else:
            break
    low = max((s.bbox[3] for s in found), default=0)
    return found if len(found) > 1 and low - bar.bbox[3] > 2 else []


def _add_fraction(
    lines: list[Line], bar: Shape, bars: list[Shape], roots: dict[Shape, list[Shape]]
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
    hosts, moved = _hosts(lines, parts, bar.bbox)
    if not hosts or not _in_sentence(hosts, lines):
        return None
    glyphs = [g for line in sorted(parts, key=lambda x: x.baseline) for g in ink_of(line)] + moved
    glyphs.sort(key=lambda g: g.origin[1] > y)
    if not any(g.origin[1] < y + 0.1 * g.size for g in glyphs) or not any(
        g.origin[1] > y + 0.5 * g.size for g in glyphs
    ):
        return None
    box = union([bar.bbox, *(g.bbox for g in glyphs)])
    shapes = [bar]
    for other in bars:
        if other is not bar and x0 - 2 < other.bbox[0] and other.bbox[2] < x1 + 2:
            if box[1] - 2 < other.bbox[1] and other.bbox[3] < box[3] + 2:
                shapes += [other, *roots.get(other, [])]
    joined = _with_stack(hosts, glyphs, shapes)
    return [x for x in lines if x not in parts and x not in hosts] + [joined], shapes


def _hosts(lines: list[Line], parts: list[Line], bar: Box) -> tuple[list[Line], list[Glyph]]:
    """The text of the line in which a fraction stands: around it, or only on one side.

    Small letters of the fraction were often sorted into that line. Return them as well.
    """
    x0, top, x1, _ = bar
    left, right = [], []
    for line in lines:
        highest = 0.8 if x1 - x0 < 4 * line.size else 0.6  # long ones may be borders of a table
        if line in parts or not -0.25 < (line.baseline - top) / line.size < highest:
            continue
        ink = ink_of(line)
        over = [g for g in ink if x0 - 1 < (g.bbox[0] + g.bbox[2]) / 2 < x1 + 1]
        edge = 0.35 * line.size  # the text may start above the end of the bar
        level = [g for g in over if abs(line.baseline - g.origin[1]) < 0.05 * line.size]
        if all(g.bbox[0] > x1 - edge or g.bbox[2] < x0 + edge for g in level):
            over = [g for g in over if g not in level]
            level = []
        before = [g for g in ink if g not in over and g.bbox[0] < x0]
        after = [g for g in ink if g not in over and g.bbox[0] >= x0]
        if level:
            if before and after:
                return [], []  # the line runs through the bar
            continue
        if before and after:
            return [line], over
        if before and x0 - max(g.bbox[2] for g in before) < NEAR * line.size:
            left.append((line, over))
        elif after and min(g.bbox[0] for g in after) - x1 < NEAR * line.size:
            right.append((line, over))
    chosen = [*left[-1:], *right[:1]]
    if len(chosen) == 2:
        one, other = chosen[0][0], chosen[1][0]
        if abs(one.baseline - other.baseline) > 0.1 * one.size:
            chosen = chosen[:1]
    return [line for line, _ in chosen], [g for _, over in chosen for g in over]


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


def _add_overline(lines: list[Line], bar: Shape, drawn: list[Shape]) -> list[Line] | None:
    """The bar above a word, or the one that belongs to a root."""
    x0, top, x1, bottom = bar.bbox
    y = (top + bottom) / 2
    roots = [
        (other, g)
        for other in lines
        for g in ink_of(other)
        if g.text == ROOT
        and abs(g.bbox[2] - x0) < 0.35 * g.size
        and abs(g.origin[1] - y) < 2 * g.size
    ]
    is_root = bool(roots or drawn)
    for line in lines:
        if not 0.55 < (line.baseline - y) / line.size < (2.2 if is_root else 1.25):
            continue
        if not _is_text(line.text) and not (is_root and _in_sentence([line], lines)):
            continue
        ink = ink_of(line)
        below = _as_wide_as(bar.bbox, line, all_of_it=is_root)
        if not below:
            continue
        if not is_root and (
            any(_stands_on(other, bar.bbox) for other in lines) or not _is_word(below, ink)
        ):
            continue  # it may as well be the line under a word, or a border
        rest = [other for other, _ in roots[:1] if other is not line and len(ink_of(other)) == 1]
        if roots and roots[0][0] is not line and not rest:
            continue
        joined = _with_stack([line], [*(g for _, g in roots[:1]), *below], [bar, *drawn])
        return [x for x in lines if x is not line and x not in rest] + [joined]
    return None


def _is_text(text: str) -> bool:
    """Whether a line is more than a name or a label. The end of a sentence may be short."""
    several = len(re.findall(r"[A-Za-z]{2,}", text)) > 4 and re.search(r"\b[a-z]{4}", text)
    return bool(several) or is_prose(text)


def _as_wide_as(bar: Box, line: Line, all_of_it: bool = False) -> list[Glyph]:
    """The letters of a line above or below a bar, if they are as wide as the bar.

    Signs around a word do not belong to it, but everything under a root does.
    """
    x0, _, x1, _ = bar
    found = [g for g in ink_of(line) if x0 - 1 < (g.bbox[0] + g.bbox[2]) / 2 < x1 + 1]
    while found and found[0].text in "([{" and not all_of_it:
        del found[0]
    while found and found[-1].text in ")]}.,:;" and not all_of_it:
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


def _add_limits(lines: list[Line]) -> list[Line]:
    """What stands beside a sum or an integral in a sentence, above and below each other."""
    for line in [x for x in lines if any(g.text in SUMS for g in ink_of(x))]:
        if not _is_text(line.text) and not _in_sentence([line], lines):
            continue
        for sign in [g for g in ink_of(line) if g.text in SUMS]:
            low, high = [x for x in lines if _is_beside(x, sign)], []
            limits = [g for x in low for g in ink_of(x)]
            end = sign.bbox[2]
            for glyph in sorted(ink_of(line), key=lambda g: g.bbox[0]):
                small = glyph.rise and glyph.size < 0.85 * line.size
                if small and -0.35 * line.size < glyph.bbox[0] - end < 1:
                    high.append(glyph)
                    end = max(end, glyph.bbox[2])
            if limits or high:
                now = next(g for g in ink_of(line) if g.source == sign.source)
                whole = [g for g in ink_of(line) if g is now or (g.stack and g.stack is now.stack)]
                rest = [g for g in high if g not in whole]
                joined = _with_stack([line], [*whole, *rest, *limits], [])
                lines = [x for x in lines if x is not line and x not in low] + [joined]
                line = joined
    return lines


def _is_beside(small: Line, sign: Glyph) -> bool:
    """Whether a line may be a limit of a large sign."""
    near = 0.35 * sign.size
    if small.size > 0.85 * sign.size or len(ink_of(small)) > SHORT:
        return False
    level = (small.box[1] + small.box[3]) / 2
    beside = -near < small.box[0] - sign.bbox[2] < near
    return beside and sign.bbox[1] - near < level < sign.bbox[3] + near


def _add_small_lines(lines: list[Line]) -> list[Line]:
    """Indices and exponents that stand above each other could not all be sorted into a line."""
    short = [x for x in lines if len(ink_of(x)) <= SHORT]
    for small in sorted(short, key=lambda x: x.box[0]):
        for line in lines:
            rise = (line.baseline - small.baseline) / line.size
            if small.size > 0.85 * line.size or not 0.05 < abs(rise) < 1.6:
                continue
            around = [g for g in ink_of(line) if g.stack and _is_limit(small, g.stack.box)]
            if around:  # the lower or the upper limit of a sum, or an exponent under a root
                whole = [g for g in ink_of(line) if g.stack is around[0].stack]
                shapes = list(around[0].stack.shapes)
                joined = _with_stack([line], [*whole, *ink_of(small)], shapes)
                lines = [x for x in lines if x not in (line, small)] + [joined]
                break
            if abs(rise) > 0.7:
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


def _is_limit(small: Line, stack: Box) -> bool:
    """Whether a small line stands at a formula that was already put together."""
    x0, top, x1, bottom = small.box
    near = 0.3 * small.size
    inside = stack[0] - near < x0 and x1 < stack[2] + near
    return inside and stack[1] - near < (top + bottom) / 2 < stack[3] + near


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


def _place_accents(lines: list[Line]) -> list[Line]:
    """Put accents that stand higher than their letter into its line."""
    rest = []
    accents = []
    for line in lines:
        alone = all(ACCENT.fullmatch(g.text) for g in ink_of(line))
        (accents if alone else rest).append(line)
    for line in accents:
        left = []
        for glyph in ink_of(line):
            middle = (glyph.bbox[0] + glyph.bbox[2]) / 2
            for number, host in enumerate(rest):
                rise = host.baseline - glyph.origin[1]
                if 0 <= rise < 0.7 * host.size and any(
                    g.bbox[0] < middle < g.bbox[2] and g.text.isalpha() for g in ink_of(host)
                ):
                    moved = [*host.glyphs, replace(glyph, rise=rise)]
                    rest[number] = make_line(sorted(moved, key=lambda g: g.bbox[0]))
                    break
            else:
                left.append(glyph)
        if left:
            rest.append(line if len(left) == len(ink_of(line)) else make_line(left))
    return rest


def _join_strokes(line: Line) -> Line:
    """TeX writes ≠ as a stroke and an equals sign on top of each other."""
    ink = [g for g in ink_of(line) if not g.stack]
    for stroke in [g for g in ink if g.text == NOT]:
        sign = min(
            (g for g in ink if g is not stroke),
            key=lambda g: abs(g.bbox[0] - stroke.origin[0]),
            default=None,
        )
        if sign and abs(sign.bbox[0] - stroke.origin[0]) < 0.3 * sign.size:
            line = _with_stack([line], [stroke, sign], [])
    return line


def _join_accents(line: Line) -> Line:
    """A variable with a hat, a bar or a dot above it, together with its index."""
    for accent in [g for g in ink_of(line) if ACCENT.fullmatch(g.text) and not g.stack]:
        ink = [g for g in ink_of(line) if g is not accent and not ACCENT.fullmatch(g.text)]
        middle = (accent.bbox[0] + accent.bbox[2]) / 2
        under = [g for g in ink if g.bbox[0] - 0.5 < middle < g.bbox[2] + 0.5 and not g.stack]
        if not under or not under[0].text.isalpha():
            continue
        letter = min(under, key=lambda g: abs(g.bbox[0] + g.bbox[2] - 2 * middle))
        word, end = [letter, accent], letter.bbox[2]
        for glyph in sorted(ink, key=lambda g: g.bbox[0]):
            if glyph is letter or glyph.stack or abs(glyph.bbox[0] - end) > 0.12 * line.size:
                continue
            if is_lowered(glyph) or is_raised(glyph):
                word.append(glyph)
                end = max(end, glyph.bbox[2])
        beside = [
            g
            for g in ink
            if g not in word and g.text.isalpha() and _apart(g.bbox, letter.bbox) < 0.1 * line.size
        ]
        if not beside:  # otherwise it is a letter of a foreign name
            line = _with_stack([line], word, [])
    return line


def _apart(box: Box, other: Box) -> float:
    return max(box[0] - other[2], other[0] - box[2])


def _join_overlapping(line: Line) -> Line:
    """An index right below an exponent. Both follow the same letter."""
    ink = sorted((g for g in ink_of(line) if not g.stack), key=lambda g: g.bbox[0])
    groups: list[list[Glyph]] = []
    for glyph in ink:
        index = groups and glyph.rise and groups[-1][-1].rise  # its letters may stand apart
        near = (0.2 if index else 0.1) * line.size
        if groups and glyph.bbox[0] < max(g.bbox[2] for g in groups[-1]) + near:
            groups[-1].append(glyph)
        else:
            groups.append([glyph])
    for group in groups:
        moved = [g for g in group if abs(g.rise) > 0.08 * g.size]
        behind = [g for g in group if g in moved and not (hangs(g) and g.text in ")]}")]
        while group and group[-1] not in behind:
            del group[-1]  # a bracket or a sign behind it
        while group and group[0] not in moved and not group[0].text.isalnum():
            del group[0]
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


def _with_stack(hosts: list[Line], glyphs: list[Glyph], shapes: list[Shape]) -> Line:
    """One line from the text on both sides and the formula between."""
    base = max(hosts, key=lambda line: len(line.glyphs))
    boxes = [g.bbox for g in glyphs]
    inner = [shape for g in glyphs if g.stack for shape in g.stack.shapes]
    shapes = list(dict.fromkeys([*shapes, *inner]))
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
