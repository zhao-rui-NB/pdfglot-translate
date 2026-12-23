"""Place translated text in the space of the original block."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from math import hypot

from .font import Fonts
from .model import Block, Box, Glyph, Leader, Paint, Shape, Span, Stack

SIZES = (1.0, 0.95, 0.9, 0.85)
NO_START = set("，。、；：？！）」』】》〉…‧·%,.;:?!)]}”’")
NO_END = set("（「『【《〈([{“‘")
HAN = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")
# Keep "Figure 3" and "3.3 V" on one line
GLUE = re.compile(r"(?<=[A-Za-z]) (?=\d)|(?<=\d) (?=[A-Za-zΩµμ°%]{1,3}(?![A-Za-z]))")
BREAK_AFTER = "/-_=?&."
NOTE = re.compile(r"(?:\d+|[A-Z])(?:\.\d+)*\s+|[^:：]{1,16}[:：]\s*")  # also "2.1 "
LABEL = re.compile(r"\S+? ?\d[\d.-]*[.:：]?\s*|\S+ [A-Z][\d.-]*[.:：]\s*")  # "表 3."


@dataclass
class TextItem:
    text: str
    x: float
    baseline: float
    size: float
    bold: bool
    paint: Paint


@dataclass
class GlyphItem:
    """An original glyph drawn at a new place."""

    glyph: Glyph
    x: float
    baseline: float
    scale: float


@dataclass
class FillItem:
    box: Box
    paint: Paint
    radius: float
    corners: tuple[tuple[float, float], ...] = ()  # of a slanted line


@dataclass
class Placed:
    fills: list[FillItem] = field(default_factory=list)
    texts: list[TextItem] = field(default_factory=list)
    glyphs: list[GlyphItem] = field(default_factory=list)
    links: list[tuple[Span, Box]] = field(default_factory=list)
    removed: list[Glyph] = field(default_factory=list)  # besides the text itself
    box: Box = (0, 0, 0, 0)
    scale: float = 1


@dataclass
class _Unit:
    """A character of the translation or a glyph of the original."""

    char: str
    span: Span
    width: float
    before: float = 0  # padding of a background
    after: float = 0
    glyph: Glyph | None = None  # the first one of a small formula


def place(block: Block, fonts: Fonts) -> Placed | None:
    """Lay out the translation of a block. Returns None if it does not fit."""
    if block.leader:
        return _place_title(block, block.leader, fonts)
    left, baseline, right, bottom = block.space
    # Prefer the original height, then the free space below, then smaller letters
    for scale in SIZES:
        size = block.size * scale
        units = _units(block, fonts, size, scale)
        indent = block.indent
        beside = block.tab and not block.centred and not block.at_right
        if beside and _move_to_tab(units, block.tab, NOTE, block.base):
            indent = -block.tab
        lines = _wrap(_tokens(units), right - left, indent, 0.02 * size)
        if lines is None:
            continue
        pitch = block.pitch * (scale if len(lines) > len(block.lines) else 1)
        last = baseline + pitch * (len(lines) - 1)
        if len(lines) <= len(block.lines) or last + 0.2 * size <= bottom:
            room = max(bottom - 0.2 * size, block.lines[-1].baseline) - last
            levels = _levels(lines, baseline, pitch, size, scale, room)
            return _set(block, lines, left, indent, levels, size, scale)
    return None


def _levels(
    lines: list[list[_Unit]],
    baseline: float,
    pitch: float,
    size: float,
    scale: float,
    room: float,
) -> list[float]:
    """The baselines of the lines. Fractions need more distance, as far as there is room."""
    above, below = [], []
    for line in lines:
        stacks = {id(u.span): u.span for u in line if u.span.stack}.values()
        levels = [(s.stack.box, s.glyphs[0].origin[1] + s.glyphs[0].rise) for s in stacks]
        above.append(max([0.85 * size, *((y - box[1]) * scale for box, y in levels)]))
        below.append(max([0.15 * size, *((box[3] - y) * scale for box, y in levels)]))
    more = [
        max(0, down + up - max(pitch, size)) for down, up in zip(below, above[1:], strict=False)
    ]
    share = min(1, max(0, room) / sum(more)) if any(more) else 0
    result = [baseline]
    for extra in more:
        result.append(result[-1] + pitch + extra * share)
    return result


def _place_title(block: Block, leader: Leader, fonts: Fonts) -> Placed | None:
    """A title in a table of contents ends in the line with the page number."""
    left, baseline, stop, _ = block.space
    for scale in SIZES:
        size = block.size * scale
        units = _units(block, fonts, size, scale)
        if leader.tab:
            _move_to_tab(units, leader.tab - left, LABEL)
        lines = _wrap(_tokens(units), stop - left, block.indent, 0.02 * size)
        if lines and len(lines) <= len(block.lines):
            break
    else:
        return None
    first = baseline - block.pitch * (len(lines) - 1)
    levels = [first + number * block.pitch for number in range(len(lines))]
    placed = _set(block, lines, left, block.indent, levels, size, scale)
    if leader.dots:
        gap = leader.dots[0].bbox[0] - block.lines[-1].box[2]
        gap = min(max(gap, 0.15 * size), size)
        begin = left - (block.indent if len(lines) > 1 else 0)
        _join_dots(placed, leader, begin + _width(lines[-1]) + gap)
    if len(lines) < len(block.lines) and leader.number:  # goes with its title
        down = first - block.lines[0].baseline
        placed.removed += leader.number
        for glyph in leader.number:
            x, y = glyph.origin
            placed.glyphs.append(GlyphItem(glyph, x, y + down, 1))
        placed.box = (leader.number[0].bbox[0], *placed.box[1:])
    return placed


def _move_to_tab(
    units: list[_Unit], tab: float, label: re.Pattern[str], base: Span | None = None
) -> bool:
    """Let the text after a label such as "Table 3." start at the same place in all lines.

    A label can also be a word that looks different from the text, which has the span ``base``.
    """
    found = label.match("".join(unit.char for unit in units))
    end = found.end() if found else 0
    if not found and base and units[0].span is not base:
        own = units[0].span
        end = next((i for i, u in enumerate(units) if u.span is not own and u.char != " "), 0)
    if not 0 < end < len(units):
        return False
    units[end].before += max(0, tab - _width(units[:end]))
    return True


def _join_dots(placed: Placed, leader: Leader, start: float) -> None:
    """Let the row of dots begin at ``start``. The ones that can stay are not touched."""
    placed.removed += [dot for dot in leader.dots if dot.bbox[0] < start]
    first, step = leader.dots[0], leader.step
    count = int((first.bbox[0] - start) / step) if step > 0 else 0
    for number in range(count, 0, -1):
        x, y = first.origin
        placed.glyphs.append(GlyphItem(first, x - number * step, y, 1))
    x0, top, x1, bottom = placed.box
    x1 = max([x1, *(dot.bbox[2] for dot in (first, *placed.removed))])
    placed.box = (x0, top, x1, max(bottom, first.bbox[3]))


def _units(block: Block, fonts: Fonts, size: float, scale: float) -> list[_Unit]:
    units: list[_Unit] = []
    for text, span in block.translation:
        start = len(units)
        if span.protected:
            units += _original(span, scale)
        else:
            text = GLUE.sub("\u00a0", text)
            units += [_Unit(c, span, fonts.width(c, span.bold) * size) for c in text]
        if span.boxes and len(units) > start:
            box = span.boxes[0].bbox
            pad = min(max(span.glyphs[0].bbox[0] - box[0], 0), 0.5 * size) * scale
            units[start].before = units[-1].after = pad

    # One space between Chinese and other letters, none between Chinese and Chinese
    result: list[_Unit] = []
    for unit in units:
        if unit.char == " " and (not result or result[-1].char == " "):
            continue
        if result:
            last = result[-1]
            pair = last.char + unit.char
            if last.char == " " and len(result) > 1 and unit.glyph is None:
                if HAN.match(unit.char) and HAN.match(result[-2].char):
                    result.pop()
            elif " " not in pair and bool(HAN.match(pair[0])) != bool(HAN.match(pair[1])):
                mixed = [c for c in pair if not HAN.match(c)][0]
                han = [c for c in pair if HAN.match(c)][0]
                if (mixed.isalnum() or unit.glyph or last.glyph) and han not in NO_START | NO_END:
                    result.append(_Unit(" ", block.base, fonts.width(" ", False) * size))
        result.append(unit)
    return result


def _original(span: Span, scale: float) -> list[_Unit]:
    """Glyphs with the distances they had, joined if the text was spread over lines."""
    if span.stack:
        x0, _, x1, _ = span.stack.box
        return [_Unit("x", span, (x1 - x0) * scale, glyph=span.glyphs[0])]
    units = []
    for i, glyph in enumerate(span.glyphs):
        width = glyph.bbox[2] - glyph.bbox[0]
        if i + 1 < len(span.glyphs):
            following = span.glyphs[i + 1]
            step = following.bbox[0] - glyph.bbox[0]
            if abs(following.origin[1] - glyph.origin[1]) < 0.5 * glyph.size and step > 0:
                width = step
        units.append(_Unit(glyph.text[:1] or "x", span, width * scale, glyph=glyph))
    return units


def _tokens(units: list[_Unit]) -> list[list[_Unit]]:
    """Group units that must stay on one line."""
    tokens: list[list[_Unit]] = []
    for unit in units:
        last = tokens[-1][-1] if tokens else None
        if last is None or unit.char == " " or last.char == " ":
            join = False
        elif unit.char in NO_START or last.char in NO_END:
            join = True
        else:
            join = not HAN.match(unit.char) and not HAN.match(last.char)
        if join and (unit.glyph is None or unit.char != " "):
            tokens[-1].append(unit)
        else:
            tokens.append([unit])
    return tokens


def _width(units: list[_Unit]) -> float:
    return sum(u.before + u.width + u.after for u in units)


def _wrap(
    tokens: list[list[_Unit]], first: float, indent: float = 0, spare: float = 0.01
) -> list[list[_Unit]] | None:
    """Break the text into lines. All but the first are longer by the indent."""
    lines: list[list[_Unit]] = [[]]
    queue = list(reversed(tokens))
    while queue:
        token = queue.pop()
        width = first + (indent if len(lines) > 1 else 0)
        line = lines[-1]
        if token[0].char == " " and not line:
            continue
        if _width(line) + _width(token) <= width + spare:
            line.extend(token)
            continue
        if token[0].char == " ":
            lines.append([])
            continue
        if _width(token) > width + spare:  # a long address: break it at a suitable character
            room = width - _width(line)
            cut = 0
            for i in range(1, len(token)):
                if _width(token[:i]) > room:
                    break
                if token[i - 1].char in BREAK_AFTER:
                    cut = i
            if cut:
                line.extend(token[:cut])
                queue.append(token[cut:])
            elif not line:
                return None
            else:
                queue.append(token)
            lines.append([])
            continue
        lines.append([])
        queue.append(token)
    for line in lines:
        while line and line[-1].char == " ":
            line.pop()
    return [line for line in lines if line]


def _baseline_over(block: Block, bar: Shape) -> float:
    return max(line.baseline for line in block.lines if line.baseline < bar.bbox[3])


def _set_stack(
    placed: Placed, span: Span, stack: Stack, x: float, baseline: float, scale: float
) -> None:
    """Draw a small formula again. All its parts keep their places in it."""
    left, first = stack.box[0], span.glyphs[0]
    level = first.origin[1] + first.rise  # the baseline of its line
    for glyph in span.glyphs:
        start = x + (glyph.origin[0] - left) * scale
        placed.glyphs.append(GlyphItem(glyph, start, baseline - glyph.rise * scale, scale))
    for shape in stack.shapes:
        x0, x1 = (x + (v - left) * scale for v in shape.bbox[::2])
        top, bottom = (baseline + (v - level) * scale for v in shape.bbox[1::2])
        paint = shape.paint
        if not shape.filled:  # a line has no height of its own, only a width
            half = max(paint.line_width, 0.3) * scale / 2
            top, bottom = top - half, bottom + half
            fill = tuple((operator.lower(), values) for operator, values in paint.stroke)
            paint = replace(paint, fill=fill, color_space=paint.stroke_space, render_mode=0)
        corners = ()
        if shape.ends and min(x1 - x0, bottom - top - 2 * half) > 0.2:
            (ax, ay), (bx, by) = (
                (x + (px - left) * scale, baseline + (py - level) * scale) for px, py in shape.ends
            )
            length = hypot(bx - ax, by - ay)
            sx, sy = half * (ay - by) / length, half * (bx - ax) / length  # to the side
            corners = (ax + sx, ay + sy), (bx + sx, by + sy), (bx - sx, by - sy), (ax - sx, ay - sy)
        placed.fills.append(FillItem((x0, top, x1, bottom), paint, 0, corners))


def _set(
    block: Block,
    lines: list[list[_Unit]],
    left: float,
    indent: float,
    levels: list[float],
    size: float,
    scale: float,
) -> Placed:
    placed = Placed(scale=scale)
    edge = begin_x = left
    for number, (line, y) in enumerate(zip(lines, levels, strict=True)):
        x = left - (indent if number else 0)
        if block.centred:
            x = (block.space[0] + block.space[2] - _width(line)) / 2
        elif block.at_right:
            x = block.space[2] - _width(line)
        begin_x = min(begin_x, x)
        starts: dict[int, tuple[Span, float, float]] = {}
        run: TextItem | None = None
        owner = None
        bars: list[tuple[Shape, float, float]] = []
        for unit in line:
            start = x
            x += unit.before
            if unit.span.stack:
                _set_stack(placed, unit.span, unit.span.stack, x, y, scale)
                run = None
            elif unit.glyph:
                shift = unit.glyph.bbox[0] - unit.glyph.origin[0]
                placed.glyphs.append(
                    GlyphItem(unit.glyph, x - shift * scale, y - unit.glyph.rise * scale, scale)
                )
                run = None
            elif run and owner is unit.span and not unit.before:
                run.text += unit.char
            else:
                bold = unit.span.bold
                run = TextItem(unit.char, x, y, size, bold, unit.span.paint)
                placed.texts.append(run)
                owner = unit.span
            x += unit.width + unit.after
            if unit.span.underline:
                same = bars and bars[-1][0].paint.fill == unit.span.underline.paint.fill
                if same and start - bars[-1][2] < 0.4 * size:  # also under a space between
                    start = bars.pop()[1]
                bars.append((unit.span.underline, start, x))
            if unit.span is not block.base:
                begin = starts.get(id(unit.span), (unit.span, start, x))[1]
                starts[id(unit.span)] = (unit.span, begin, x)
        for span, x0, x1 in starts.values():
            if span.boxes:
                shape = span.boxes[0]
                line_y = span.glyphs[0].origin[1]
                top, bottom = (y + (v - line_y) * scale for v in shape.bbox[1::2])
                radius = 0.2 * size if shape.curved else 0
                placed.fills.append(FillItem((x0, top, x1, bottom), shape.paint, radius))
            if span.link:
                placed.links.append((span, (x0, y - 0.85 * size, x1, y + 0.25 * size)))
        for shape, x0, x1 in bars:
            top, bottom = (y + (v - _baseline_over(block, shape)) * scale for v in shape.bbox[1::2])
            placed.fills.append(FillItem((x0, top, x1, bottom), shape.paint, 0))
        edge = max(edge, x)
    placed.box = (begin_x, levels[0] - size, edge, levels[-1] + 0.3 * size)
    return placed
