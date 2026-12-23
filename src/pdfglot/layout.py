"""Place translated text in the space of the original block."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .font import Fonts
from .model import Block, Box, Glyph, Paint, Shape, Span

SIZES = (1.0, 0.95, 0.9, 0.85)
NO_START = set("，。、；：？！）」』】》〉…‧·%,.;:?!)]}”’")
NO_END = set("（「『【《〈([{“‘")
HAN = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")
# Keep "Figure 3" and "3.3 V" on one line
GLUE = re.compile(r"(?<=[A-Za-z]) (?=\d)|(?<=\d) (?=[A-Za-zΩµμ°%]{1,3}(?![A-Za-z]))")
BREAK_AFTER = "/-_=?&."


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


@dataclass
class Placed:
    fills: list[FillItem] = field(default_factory=list)
    texts: list[TextItem] = field(default_factory=list)
    glyphs: list[GlyphItem] = field(default_factory=list)
    links: list[tuple[Span, Box]] = field(default_factory=list)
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
    glyph: Glyph | None = None


def place(block: Block, fonts: Fonts) -> Placed | None:
    """Lay out the translation of a block. Returns None if it does not fit."""
    left, baseline, right, bottom = block.space
    # Prefer the original height, then the free space below, then smaller letters
    for scale in SIZES:
        size = block.size * scale
        tokens = _tokens(_units(block, fonts, size, scale))
        lines = _wrap(tokens, right - left, block.indent, 0.02 * size)
        if lines is None:
            continue
        pitch = block.pitch * (scale if len(lines) > len(block.lines) else 1)
        last = baseline + pitch * (len(lines) - 1)
        if len(lines) <= len(block.lines) or last + 0.2 * size <= bottom:
            return _set(block, lines, left, baseline, pitch, size, scale)
    return None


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


def _set(
    block: Block,
    lines: list[list[_Unit]],
    left: float,
    baseline: float,
    pitch: float,
    size: float,
    scale: float,
) -> Placed:
    placed = Placed(scale=scale)
    edge = begin_x = left
    y = baseline
    for number, line in enumerate(lines):
        y = baseline + number * pitch
        x = left - (block.indent if number else 0)
        if block.centred:
            x = (block.space[0] + block.space[2] - _width(line)) / 2
        begin_x = min(begin_x, x)
        starts: dict[int, tuple[Span, float, float]] = {}
        run: TextItem | None = None
        owner = None
        bars: list[tuple[Shape, float, float]] = []
        for unit in line:
            start = x
            x += unit.before
            if unit.glyph:
                shift = unit.glyph.bbox[0] - unit.glyph.origin[0]
                placed.glyphs.append(
                    GlyphItem(unit.glyph, x - shift * scale, y - unit.glyph.rise * scale, scale)
                )
                run = None
            elif run and owner is unit.span:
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
    placed.box = (begin_x, baseline - size, edge, y + 0.3 * size)
    return placed
