"""Find out what the text on a page is: paragraphs, lists, code, tables or figure text.

Only running text and sentences in table cells are marked for translation. Everything else
carries the reason why it stays as it is.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from dataclasses import replace
from itertools import groupby, pairwise, permutations
from typing import Any

from .columns import divide, find_running_text, find_strips, side_of
from .contents import LEADERS, find_entries
from .formulas import find_formulas
from .geometry import bounds, centre_in, clusters, touches, union
from .languages import HAN, has_han
from .lines import (
    HEADING_NUMBER,
    MARKER,
    SENTENCE,
    all_bold,
    begins_sentence,
    content_start,
    cut_at_bullets,
    drawn_bullets,
    end_with_next_word,
    find_underlines,
    fits_words,
    ink_of,
    is_new_line,
    is_symbol,
    is_under,
    is_unfinished,
    label_ends,
    make_line,
    make_lines,
    marker_length,
    mono_share,
    runs_on,
    starts_item,
    text_beside_label,
    within,
)
from .markup import (
    UNREADABLE,
    has_words,
    is_formula,
    is_headline,
    is_notice,
    is_sentence,
    is_syntax,
    join_lines,
    lone_names,
    make_markup,
    ordinary_words,
    without_names,
    without_tags,
)
from .model import STRESSED, Around, Block, Box, Glyph, Keep, Line, Link, PageContent, Shape
from .stacks import as_wide_as, is_word, join_stacks, shapes_in

MATH_FONT = re.compile(r"math|cmmi|cmsy|cmex|symbolmt", re.I)
WORD = re.compile(rf"[A-Za-z]{{2,}}|[{HAN}]")
ALGORITHM = re.compile(r"Algorithm \d+")
NUMBER = re.compile(r"[-−–+±]?\d[\d.,]*[pnuµμmkKMG%]?")
VALUE = re.compile(r"[-−–+±<>≤≥≈~]*\s*\d.*|[A-Z][A-Z0-9_/]*")  # beside the name of a row
# Long words with such an end are ordinary words, also in capitals
ENGLISH = re.compile(r"[A-Z]{4,}(?:[TS]ION|MENT|[AE]N(?:T|CE)|[AI]BLE|ING|ED)S?$")
DESCRIBING = re.compile(r"(?<![A-Za-z])(?:[A-Za-z]?[a-z]{2,}|No\b)")  # not "Rd" or "STR"
CAPTION = re.compile(  # but not a sentence such as "Figure 2 shows the"
    r"(?:Fig(?:ure|\.)?|Table) ?[A-Z]?\d(?!\S* [a-z]+ (?:the|an?|how)\b|\S* (?-i:[a-z]+s) )", re.I
)
ENTRY = re.compile(  # as in "0: Off", "bit 3: Off" or "r = radius"
    r"(?:[A-Za-z]{1,8} (?:[A-Z]|\[?\d[\d:.–-]*\]?)|[^\s:=]{1,12})(?: ?([:=])| ([–—-])) ?(?<=\s)\S"
)
SHORT = 3  # words; a heading such as "Run" cannot be translated without context
NEAR = 3  # titles before and after a short one, which show what it is about
LONG = 15  # letter sizes; shorter lines are labels or entries rather than running text
MARGIN = 0.09  # share of the page height where running headers and footers sit
NEAR_MARGIN = 0.15  # some sit further inside, but so do many headings


def body_size(glyphs: list[Glyph]) -> float:
    sizes = Counter(round(g.size, 1) for g in glyphs if g.text.strip())
    return sizes.most_common(1)[0][0] if sizes else 10.0


def upright_borders(plumber_page: Any, least: float) -> list[Box]:
    """Upright lines that are higher than a line of text, also if they are drawn row by row."""
    parts = sorted(
        (round(e["x0"]), e["top"], e["bottom"], e["x0"])
        for e in plumber_page.edges
        if e["orientation"] == "v"
    )
    found: list[Box] = []
    for column, top, bottom, x in parts:
        if found and round(found[-1][0]) == column and top <= found[-1][3] + 2:
            found[-1] = (*found[-1][:3], max(bottom, found[-1][3]))
        else:
            found.append((x, top, x, bottom))
    return [box for box in found if box[3] - box[1] >= least]


def signs_in_text(content: PageContent, size: float) -> list[Box]:
    """Drawings as high as a line of text, such as the logo of a certificate in a heading."""
    found = [union(s.bbox for s in group) for group in clusters(content.shapes, 1)]
    return [
        box
        for box in [*found, *content.images]
        if 0.7 * size < box[3] - box[1] < 3 * size and 0.7 * size < box[2] - box[0] < 5 * size
    ]


def is_white(shape: Shape) -> bool:
    """Word processors put white boxes behind lines. They are not visible."""
    if not shape.paint.fill:
        return False
    operator, values = shape.paint.fill[-1]
    try:
        numbers = [float(v) for v in values]
    except TypeError:  # the name of a colour space
        return False
    if operator == "k":
        return not any(numbers)
    return (operator in ("g", "rg") or len(numbers) == 3) and min(numbers, default=0) == 1


def exact_cells(plumber_page: Any, region: Box) -> list[Box]:
    """Cells of one table. Lines of a figure on the same page can shift them otherwise."""
    x0, top, x1, bottom = plumber_page.bbox
    results = []
    for by in (1, 2, 3):  # a crop that is too tight can lose the outer border
        grown = max(region[0] - by, x0), max(region[1] - by, top)
        grown += min(region[2] + by, x1), min(region[3] + by, bottom)
        tables = plumber_page.crop(grown).find_tables()
        cells = [cell for table in tables for cell in table.cells if cell]
        if cells and max(abs(a - b) for a, b in zip(union(cells), region, strict=True)) < 3:
            return cells
        results.append(cells)
    return results[0]


def open_rows(plumber_page: Any, cells: list[Box]) -> list[Box]:
    """Cells without a line at the end, where a table goes on to the next page.

    They count only if the lines between all columns go on, and all end at the same height.
    """
    found = []
    top, bottom = min(c[1] for c in cells), max(c[3] for c in cells)
    upright = [e for e in plumber_page.edges if e["orientation"] == "v"]
    for edge, start, side, farthest in ((bottom, 3, "bottom", max), (top, 1, "top", min)):
        row = sorted(c for c in cells if abs(c[start] - edge) < 1)
        borders = sorted({round(x) for c in row for x in (c[0], c[2])})
        ends = [
            farthest(
                (
                    e[side]
                    for e in upright
                    if abs(e["x0"] - x) <= 2 and e["top"] <= edge + 3 and e["bottom"] >= edge - 3
                ),
                default=edge,
            )
            for x in borders
        ]
        if len(borders) >= 3 and max(ends) - min(ends) <= 3 and abs(ends[0] - edge) >= 6:
            low, high = sorted((edge, ends[0]))
            found += [(c[0], low, c[2], high) for c in row]
    return found


def is_centred(pairs: list[tuple[Box, Box]]) -> bool:
    """Whether the lines of a table column stand in the middle of their cells."""
    left = [line[0] - cell[0] for line, cell in pairs]
    right = [cell[2] - line[2] for line, cell in pairs]
    even = all(abs(a - b) < 3 for a, b in zip(left, right, strict=True))
    return even and min(left) > 1 and (max(left) - min(left) > 3 or min(left) > 10)


def cut_cells(lines: list[Line], cells: list[Box]) -> set[Box]:
    """Cells whose border runs through a text. They were not recognised correctly."""
    found: set[Box] = set()
    for line in lines:
        for a, b in pairwise(ink_of(line)):
            if 0 <= b.bbox[0] - a.bbox[2] < 0.4 * a.size:
                sides = [{c for c in cells if centre_in(g.bbox, c)} for g in (a, b)]
                found |= sides[0] ^ sides[1]
    return found


def between_links(links: list[Link]) -> list[Box]:
    """Places between two links on the same level that lead to different targets."""
    found = []
    for left, right in permutations(links, 2):
        (_, top, end, bottom), (start, y0, _, y1) = left.bbox, right.bbox
        level = min(bottom, y1) - max(top, y0) > 0.5 * (bottom - top)
        if level and -2 < start - end < bottom - top and _target(left) != _target(right):
            middle = (start + end) / 2
            found.append((middle, top, middle, bottom))
    return found


def _target(link: Link) -> str:
    return str(link.annotation.get("/A") or link.annotation.get("/Dest"))


def _parts(line: Line, room: float = 0.9) -> list[Line]:
    """Divide a line where there is more room between two words than in a sentence."""
    parts: list[list[Glyph]] = [[]]
    end = line.box[2]
    for glyph in line.glyphs:
        if glyph.text.strip():
            if glyph.bbox[0] - end > room * glyph.size:
                parts.append([])
            end = glyph.bbox[2]
        parts[-1].append(glyph)
    return [make_line(part) for part in parts]


def _continues_cell(last: Line, line: Line, most: float = 1.5) -> bool:
    """Whether the sentence of a cell runs from one line of a table into the next one."""
    if not 0.5 * line.size < line.baseline - last.baseline < most * line.size:
        return False
    left, middle = last.box[0] - line.box[0], sum(last.box[::2]) - sum(line.box[::2])
    if min(abs(left), abs(middle) / 2) > 0.3 * line.size or abs(line.size - last.size) > 0.6:
        return False
    # A name such as data_out also begins the text of a row of its own.
    end = last.text.split()[-1]
    open_end = end.islower() and (end[-1] == "," or SENTENCE.fullmatch(end))
    word = open_end or re.match(r"[a-z]+\b(?!_)", line.text)
    return bool(word) and runs_on(last, line)


def _is_bar(box: Box) -> bool:
    """Whether it is long and thin, unlike the corner of a frame."""
    height, width = box[3] - box[1], box[2] - box[0]
    return height < 2 < width and width > 2 * height


def _strokes(shape: Shape, size: float) -> list[Shape]:
    """The lines of a small drawing, such as a slash and the bars of a formula in one shape."""
    if shape.curved or shape.bbox[3] - shape.bbox[1] > 1.5 * size:
        return []
    return [
        replace(shape, bbox=bounds(list(ends)), ends=ends, strokes=()) for ends in shape.strokes
    ]


def _is_piece(bar: Box, bars: list[Box]) -> bool:
    """Whether it is a piece of a border, which may have small gaps between the columns."""
    return any(
        abs(bar[1] - other[1]) < 0.5 and min(abs(bar[2] - other[0]), abs(other[2] - bar[0])) < 2
        for other in bars
    )


def _crosses(bar: Box, line: Line) -> bool:
    """Whether a bar goes through a line, or stands right above a part of it."""
    height = (line.baseline - (bar[1] + bar[3]) / 2) / line.size
    if not 0.1 < height < 1.1 or bar[0] < line.box[0] - 1 or bar[2] > line.box[2] + 1:
        return False
    if bar[2] < content_start(line):
        return False  # a part of a drawn list marker
    whole = bar[2] - bar[0] > 0.9 * (line.box[2] - line.box[0])
    # Higher up it can also be the border of a table above the text
    word = as_wide_as(bar, line)
    return height < 0.85 or not whole and bool(word) and is_word(word, ink_of(line), several=True)


def _below(bar: Box, line: Line, lines: list[Line]) -> list[Line]:
    """The lower half of a fraction, if this is the bar below its upper half in a line."""
    depth = (bar[1] - line.baseline) / line.size
    if not 0 < depth < 0.6 or not as_wide_as(bar, line, all_of_it=True):
        return []
    if bar[2] < content_start(line):
        return []  # a line under a list marker
    if bar[2] - bar[0] > 4 * line.size and "=" not in line.text:
        return []  # the line below the name of a group of columns
    # The next line of a paragraph can also be in the middle
    return [x for x in _in_middle(bar, lines) if abs(x.box[0] - line.box[0]) > 0.5]


def _in_middle(bar: Box, lines: list[Line]) -> list[Line]:
    """The lines right below a bar that stand in the middle of it, as in a fraction."""
    return [
        x
        for x in lines
        if bar[0] - 2 < x.box[0]
        and x.box[2] < bar[2] + 2
        and abs(sum(x.box[::2]) - sum(bar[::2])) < 0.6 * x.size
        and 0.5 < (x.baseline - bar[1]) / x.size < 1.6
    ]


def _underlines(bar: Box, lines: list[Line]) -> bool:
    """Whether a bar stands below words of one line, and not just as well above other ones."""
    near = [((bar[1] - x.baseline) / x.size, x) for x in lines]
    return (
        any(0 < d < 0.4 and fits_words(x, bar[0], bar[2], 0.3) for d, x in near)
        and not any(-1.2 < d < -0.6 and fits_words(x, bar[0], bar[2], 0.15) for d, x in near)
        and not _in_middle(bar, lines)
    )


def _begins_note(sign: Line, lines: list[Line]) -> bool:
    """Whether it is the small number before the text of a footnote."""
    return bool(re.fullmatch(r"[\[(]?\d{1,3}[\])]?|[a-z*†‡]", sign.text.strip())) and any(
        sign.size < 0.85 * x.size
        and 0.1 < (x.baseline - sign.baseline) / x.size < 0.8
        and 0 < x.box[0] - sign.box[2] < 1.5 * x.size
        for x in lines
    )


def _stands_in(sign: Line, line: Line) -> bool:
    """Whether a sign that is a line of its own stands between the letters of another line."""
    height = (line.baseline - sign.baseline) / line.size
    highest = 0.8 if sign.size < 0.85 * line.size else 0.5
    inside = content_start(line) - 1 < sign.box[0] and sign.box[2] < line.box[2] + 1
    return inside and -0.5 < height < highest


class _Page:
    """Working state while the lines of one page are sorted into blocks."""

    def __init__(
        self,
        content: PageContent,
        glyphs: list[Glyph],
        vocabulary: set[str],
        watermarks: set[Box],
        with_parts: bool,
        borders: list[Box],
    ):
        self.with_parts = with_parts
        self.watermarks = watermarks
        self.content = content
        self.vocabulary = vocabulary
        self.size = body_size(glyphs)
        upright = drawn_bullets([g for g in glyphs if g.upright])
        self.strips = find_strips(upright)
        shapes = [x for shape in content.shapes for x in (shape, *_strokes(shape, self.size))]
        bars = [shape.bbox for shape in shapes if _is_bar(shape.bbox)]
        self.lines = [
            line
            for part in divide(upright, self.strips)
            for line in make_lines(part, borders, bars)
        ]
        self.lines = cut_at_bullets(self.lines)
        self.lines.sort(key=lambda line: (line.baseline, line.box[0]))
        self.lines = join_stacks(self.lines, content.shapes)
        self.texts = self.lines  # also those that are taken out later
        self.typed = bool(self.lines) and mono_share(self.lines) > 0.5
        in_formulas = shapes_in(self.lines)
        bars = [shape for shape in content.shapes if shape not in in_formulas]
        self.underlines = find_underlines(bars, self.lines)
        self.rules = [
            shape.bbox
            for shape in bars
            if shape.bbox[3] - shape.bbox[1] < 2 and shape not in self.underlines
        ]
        self.rules += [box for box in content.images if box[3] - box[1] < 2]
        self.blocks: list[Block] = []
        self.chips: list[Shape] = []
        self.areas: list[Box] = []  # coloured boxes that contain whole lines
        self.entries = find_entries(self.lines)
        runs = [
            lines
            for lines in find_running_text(self.lines)
            if 2 * sum(self._has_value(x) for x in lines) < len(lines)
        ]
        self.prose = {line for lines in runs for line in lines}
        # A label in a drawing can have a few lines as well
        self.long_text = {line for lines in runs if len(lines) >= 5 for line in lines}

    def take(self, kind: str, keep: str, region: Box, lines: list[Line]) -> None:
        self.lines = [line for line in self.lines if line not in lines]
        self.blocks.append(Block(kind, region, lines, keep))

    def inside(self, region: Box) -> list[Line]:
        """The lines in a region, without the end of a paragraph that stands beside it."""
        beside = [
            x
            for x in self.lines
            if region[1] < (x.box[1] + x.box[3]) / 2 < region[3] and x.box[2] > region[2] + x.size
            if not centre_in(x.box, region) and len(x.text) > LONG
        ]
        return [
            line
            for line in self.lines
            if centre_in(line.box, region)
            and not any(
                abs(line.box[0] - x.box[0]) < 0.8 * line.size > 4 * abs(line.size - x.size)
                and 0.8 * line.size < line.baseline - x.baseline < 1.4 * line.size
                for x in beside
            )
        ]

    def find_backgrounds(self) -> None:
        """Tell boxes behind single words from boxes around whole lines, and find code."""
        page_area = self.content.width * self.content.height
        fills = [
            s
            for s in self.content.shapes
            if s.filled
            and (s.bbox[2] - s.bbox[0]) * (s.bbox[3] - s.bbox[1]) < 0.8 * page_area
            and not self._is_watermark(s.bbox)
            and not is_white(s)
        ]
        # Boxes behind words can touch each other or lie on the background of a note
        words = [s for s in fills if self._chip([s], s.bbox, beside_text=True)]
        self.chips += words
        for group in clusters([s for s in fills if s not in words], 1):
            box = union(s.bbox for s in group)
            chip = self._chip(group, box)
            if chip:
                self.chips.append(chip)
                continue
            lines = self.inside(box)
            if not lines:
                continue
            if any(within(line, box) for line in lines):
                self.areas.append(box)
            if mono_share(lines) > 0.85:
                self.take("code", Keep.PROGRAM, box, lines)

    def _chip(self, group: list[Shape], box: Box, beside_text: bool = False) -> Shape | None:
        if len(group) != 1 or group[0].paint.pattern:
            return None
        for line in self.lines:
            if box[3] - box[1] > 2.2 * line.size or not box[1] < line.baseline < box[3]:
                continue
            ink = [g for g in line.glyphs if g.text.strip() and centre_in(g.bbox, box)]
            if ink:
                if beside_text and len(ink) == sum(bool(g.text.strip()) for g in line.glyphs):
                    return None  # it could be the background of a whole line
                text = union(g.bbox for g in ink)
                tight = text[0] - box[0] < 0.6 * line.size and box[2] - text[2] < 0.6 * line.size
                return group[0] if tight else None
        return None

    def find_code_lines(self) -> None:
        """Code without a background: lines that are completely monospaced."""
        for mono, run in groupby(self.lines, key=lambda line: mono_share([line]) > 0.97):
            lines = list(run)
            if mono and not any(MARKER.match(line.text) for line in lines):
                chips = [c for c in self.chips if any(centre_in(c.bbox, x.box) for x in lines)]
                if len(lines) > 1 or not chips:
                    self.take("code", Keep.PROGRAM, union(x.box for x in lines), lines)

    def find_tables(self, plumber_page: Any) -> None:
        for table in plumber_page.find_tables():
            if table.bbox[1] < plumber_page.bbox[1] or table.bbox[3] > plumber_page.bbox[3]:
                continue  # the bars of a chart, which end at its frame
            if self._is_chart(plumber_page, table.bbox):
                text = self.prose.intersection(self.inside(table.bbox))
                if any(self._is_prose(line, table.bbox) for line in text):
                    continue  # a frame around text and drawings
                self._take_chart(table.bbox)
                continue
            lines = self.inside(table.bbox)
            # One row is enough: a table may continue from the page before
            if max(sum(c is not None for c in row.cells) for row in table.rows) >= 2 and lines:
                cells = exact_cells(plumber_page, table.bbox)
                cells += open_rows(plumber_page, cells) if cells else []
                cells += self._open_sides(union([tuple(table.bbox), *cells]))
                region = union([tuple(table.bbox), *cells])
                self.take("table", Keep.TABLE, region, self.inside(region))
                self.find_descriptions(self.blocks[-1], cells)

    def _open_sides(self, region: Box) -> list[Box]:
        """Cells of the columns at the sides of a table that have no upright line at their end.

        The lines at its top and bottom show how far it goes.
        """
        ends = [
            [rule for rule in self.rules if abs(rule[1] - y) < 3 and touches(rule, region, 1)]
            for y in (region[1], region[3])
        ]
        if not all(ends):
            return []
        # The lines of a drawing end in different places
        lefts = [min(rule[0] for rule in rules) for rules in ends]
        rights = [max(rule[2] for rule in rules) for rules in ends]
        if max(abs(lefts[0] - lefts[1]), abs(rights[0] - rights[1])) > 3:
            return []
        left, right = max(lefts), min(rights)
        cells = []
        for x0, x1 in ((left, region[0]), (region[2], right)):
            if x1 - x0 > self.size:
                levels = {
                    round(rule[1])
                    for rule in self.rules
                    if rule[0] < x0 + 3 and rule[2] > x1 - 3 and region[1] < rule[1] < region[3]
                }
                heights = [region[1], *sorted(levels), region[3]]
                cells += [(x0, a, x1, b) for a, b in pairwise(heights) if b - a > 3]
        return cells

    def _is_chart(self, plumber_page: Any, region: Box) -> bool:
        """A grid with curves or slanted lines on it is a chart, not a table."""
        found = 0
        for item in (*plumber_page.curves, *plumber_page.lines):
            box = item["x0"], item["top"], item["x1"], item["bottom"]
            width, height = box[2] - box[0], box[3] - box[1]
            slanted = min(width, height) > 0.5 * self.size < 0.25 * max(width, height)
            found += slanted and not item.get("fill") and centre_in(box, region)
        return found >= 2

    def _take_chart(self, region: Box) -> None:
        """Keep a chart together with the short labels at its axes."""
        near = max(3 * self.size, 0.15 * min(region[2] - region[0], region[3] - region[1]))
        lines = self.inside(region)
        for line in self.lines:
            if line not in lines and touches(line.box, region, near) and line not in self.long_text:
                if is_symbol(line) or not re.search(
                    rf"\b[A-Za-z][a-z]{{4,}}\b|[{HAN}]{{4}}", line.text
                ):
                    lines.append(line)
        self.take("figure", Keep.FIGURE, union([region, *(x.box for x in lines)]), lines)

    def find_descriptions(self, table: Block, cells: list[Box]) -> None:
        """Take sentences out of a table block, so that they are translated in their cells."""
        glyphs = [g for line in table.lines for g in line.glyphs]
        columns: dict[tuple[int, int], list[tuple[Box, list[Line]]]] = {}
        cut = cut_cells(table.lines, cells)
        table.lines = []
        for cell in cells:
            inside = [g for g in glyphs if centre_in(g.bbox, cell)]
            if any(g.text.strip() for g in inside):
                glyphs = [g for g in glyphs if g not in inside]
                # Text of neighbouring cells may be close enough to look like one line
                column = columns.setdefault((round(cell[0]), round(cell[2])), [])
                column.append((cell, join_stacks(make_lines(inside), self.content.shapes)))
        if any(g.text.strip() for g in glyphs):
            table.lines += make_lines(glyphs)

        taken: list[Block] = []
        for column in columns.values():
            longest = max(line.box[2] for _, lines in column for line in lines)
            found = []
            for cell, lines in column:
                table.lines += lines
                rows = Counter(round(line.baseline) for line in lines)
                # Several texts in a row mean that the cell may hide more columns
                if max(rows.values()) == 1 and cell not in cut:
                    margin = max(lines[0].box[0] - cell[0], 0)
                    found.append((cell, self.paragraphs(lines, (longest, cell[2] - margin))))
            centred = is_centred([(line.box, cell) for cell, lines in column for line in lines])
            sentences = sum(any(is_sentence(b) for b in texts) for _, texts in found)
            # In a column of descriptions the shorter ones are translated too
            descriptions = 3 * sentences >= len(column)
            enough = 3 if descriptions else 5 if sentences else 99
            found.sort(key=lambda entry: entry[0][1])
            counts = [[0 if b.keep else len(ordinary_words(b)) for b in x] for _, x in found]
            chosen = [
                max(words) >= enough or any(is_sentence(b) for b in texts)
                for (_, texts), words in zip(found, counts, strict=True)
            ]
            for (cell, texts), words, yes in zip(found, counts, chosen, strict=True):
                for block, count in zip(texts, words, strict=True):
                    block.kind, block.cell, block.centred = "cell", cell, centred
                    last = taken[-1] if taken and taken[-1].cell == cell else None
                    # The last word of a sentence can stand alone in the middle of the cell
                    rest = last and count and _continues_cell(last.lines[-1], block.lines[0])
                    if yes and (count >= 2 or rest):
                        taken.append(block)
                        table.lines = [x for x in table.lines if x not in block.lines]
                    elif self.with_parts and block.source:
                        table.parts.append(block)
        self._take_cells(table, taken)

    def _take_cells(self, table: Block, cells: list[Block]) -> None:
        """Translate these cells, but not a sentence of which another line stays in the table."""

        def goes_on_in(last: Line, line: Line) -> bool:
            return _continues_cell(last, line, 1.5 if self._rule_between(last, line) else 1.8)

        while half := next(
            (
                cell
                for cell in cells
                for line in table.lines
                for x in _parts(line)
                if goes_on_in(cell.lines[-1], x) or goes_on_in(x, cell.lines[0])
            ),
            None,
        ):
            cells.remove(half)
            table.lines += half.lines
            if self.with_parts:
                table.parts.append(half)
        self.blocks += cells

    def find_ruled(self) -> None:
        """Tables and algorithms that have only level lines, all from one side to the other."""
        level = sorted((x for x in self.rules if x[2] - x[0] > 8 * self.size), key=lambda x: x[1])
        groups: list[list[Box]] = []
        for rule in level:
            for group in groups:
                if max(abs(group[-1][0] - rule[0]), abs(group[-1][2] - rule[2])) < 1.5:
                    if rule[1] - group[-1][1] > 2:
                        group.append(rule)
                    break
            else:
                groups.append([rule])
        for group in groups:
            parts = [(a[0] - 2, a[1], a[2] + 2, b[1]) for a, b in pairwise(group)]
            x0, top, x1, _ = group[0]
            near = (x0 - 2, top - 4 * self.size, x1 + 2, top)
            for above, below in pairwise([near, *parts]):
                if any(ALGORITHM.match(line.text) for line in self.inside(above)):
                    if lines := self.inside(below):
                        self.take("code", Keep.PROGRAM, union(x.box for x in lines), lines)
            for short, run in groupby(parts, key=self._has_short_texts):
                regions = list(run)
                widest = max(map(self._columns, regions))
                region = union(regions)
                if short and widest >= 3 and (len(regions) >= 2 or self._is_head(region)):
                    self.take("table", Keep.COLUMNS, region, self.inside(region))
                    has_head = regions[0][3] - regions[0][1] < 4 * self.size
                    if widest <= 4:  # more columns mean a table of values
                        self._find_entries(self.blocks[-1], regions[has_head:])

    def _has_short_texts(self, region: Box) -> bool:
        """Whether it can be part of a table, and not a list, a picture or a chapter."""
        lines = self.inside(region)
        drawn = [x for x in self.content.shapes if centre_in(x.bbox, region)]
        if not lines or self.prose.intersection(lines):
            return False
        if any(not self._is_background(shape) for shape in drawn):
            return False
        for line in lines:
            parts = [part.text.strip() for part in _parts(line)]
            marker = MARKER.match(parts[0])
            if marker and marker.end() < len(parts[0]) or CAPTION.match(line.text):
                return False
            if any(len(WORD.findall(x)) >= 7 for x in parts) or line.size > 1.15 * self.size:
                return False
        return True

    def _find_entries(self, table: Block, regions: list[Box]) -> None:
        """Take the columns with descriptions out of a table. Every row stays by itself."""
        rows = [
            (region, _parts(line))
            for region in regions
            for line in table.lines
            if centre_in(line.box, region)
        ]
        columns: dict[int, list[tuple[Box, Line]]] = {}
        for region, parts in rows:
            ends = [part.box[0] for part in parts[1:]] + [region[2]]
            for part, end in zip(parts, ends, strict=True):
                cell = (part.box[0], part.box[1], end - 0.5 * part.size, part.box[3])
                columns.setdefault(round(part.box[0]), []).append((cell, part))
        found: list[Block] = []
        for column in columns.values():
            words = [len(DESCRIBING.findall(part.text)) for _, part in column]
            if 3 * sum(number >= 3 for number in words) < len(words):
                continue  # names or values, of which only a few are long
            for cell, part in column:
                [block] = self.paragraphs([part], (cell[2], cell[2]))
                if not block.keep and DESCRIBING.search(part.text):
                    block.kind, block.cell = "cell", cell
                    found.append(block)
                    taken = {id(glyph) for glyph in part.glyphs}
                    rest = [[g for g in x.glyphs if id(g) not in taken] for x in table.lines]
                    table.lines = [make_line(x) for x in rest if any(g.text.strip() for g in x)]
        self._take_cells(table, found)

    def _is_head(self, region: Box) -> bool:
        """Whether four or more names stand side by side, as above columns of numbers."""
        parts = [part for line in self.inside(region) for part in _parts(line)]
        return self._columns(region) >= 4 and all(len(WORD.findall(x.text)) <= 3 for x in parts)

    def _is_background(self, shape: Shape) -> bool:
        """A level line or the shade of a cell, rather than a part of a picture."""
        height = shape.bbox[3] - shape.bbox[1]
        return height <= 2 or shape.filled and not shape.curved and height < 4 * self.size

    def _columns(self, region: Box) -> int:
        """How many texts stand side by side in the fullest row."""
        rows = Counter()
        for line in self.inside(region):
            rows[round(line.baseline)] += len(_parts(line))
        return max(rows.values(), default=0)

    def find_fractions(self) -> None:
        known = {*self.underlines, *shapes_in(self.lines)}
        bars = [shape for shape in self.content.shapes if shape not in known]
        bars += [x for shape in bars for x in _strokes(shape, self.size)]
        for box, lines in find_formulas(self.lines, bars):
            self.take("formula", Keep.FORMULA, box, lines)

    def find_aligned_columns(self) -> None:
        """Rows with three or more separate parts are probably a table without lines."""
        lines = [line for line in self.lines if line not in self.prose]
        rows = [list(r) for _, r in groupby(lines, key=lambda line: round(line.baseline))]
        rows = [row[1:] if self._in_paragraph(row[0]) else row for row in rows]
        wide = [line for row in rows if len(row) >= 3 for line in row]
        if sum(len(row) >= 3 for row in rows) >= 2:
            region = union(x.box for x in wide)
            for row in rows:  # names of columns can stand so close that they are one line
                if sum(len(_parts(line)) for line in row) >= 3 and row[0] not in wide:
                    wide += [line for line in row if centre_in(line.box, region)]
            wide += self._rest_of_cells(wide)
            self.take("table", Keep.COLUMNS, union(x.box for x in wide), wide)

    def _rest_of_cells(self, taken: list[Line]) -> list[Line]:
        """Lines in which the text of a cell goes on, so that no sentence is translated by half."""
        found: list[Line] = []
        for line in self.lines:  # from top to bottom
            if line not in taken and any(
                self._goes_on_below(last, line)
                or 0.5 * line.size < line.baseline - last.baseline < 1.7 * line.size
                and abs(line.box[0] - last.box[0]) < 0.3 * line.size
                and abs(line.size - last.size) < 0.6
                and (runs_on(last, line) or self._has_no_gap(last, line))
                for last in (*taken, *found)
            ):
                found.append(line)
        for line in reversed(self.lines):  # the values can stand beside the second line
            if line not in (*taken, *found, *self.prose):
                if any(self._goes_on_below(line, x) for x in (*taken, *found)):
                    found.append(line)
        return found

    @staticmethod
    def _goes_on_below(last: Line, line: Line) -> bool:
        """Whether a sentence runs on in one of the columns, which can be close to each other."""
        if any(_continues_cell(a, b) for a in _parts(last) for b in _parts(line)):
            return True
        # With less room between them, both lines have to start at the same place
        return any(
            abs(a.box[0] - b.box[0]) < 0.1 * line.size and _continues_cell(a, b)
            for a in _parts(last, 0.4)
            for b in _parts(line, 0.4)
        )

    def _has_no_gap(self, last: Line, line: Line) -> bool:
        """Whether a line stands as close to the last one as inside a paragraph."""
        if line in self.prose or len(line.text.split()) > 4 or starts_item(line):
            return False  # it can be a text of its own
        near = line.baseline - last.baseline < 1.3 * line.size
        return near and not re.search(r"[.:;!?]$", last.text)

    def _in_paragraph(self, line: Line) -> bool:
        """Whether a long line stands right above or below another one, as beside a formula."""
        return any(
            0 < abs(x.baseline - line.baseline) < 1.5 * line.size
            and abs(x.box[0] - line.box[0]) < 0.5
            and min(len(x.text.split()), len(line.text.split())) >= 7
            for x in self.lines
        )

    def find_figures(self) -> None:
        known = [
            (box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1)
            for box in [b.box for b in self.blocks if b.kind != "figure"]
            + [c.bbox for c in self.chips]
        ]
        regions = [
            box
            for box in self.content.images
            if not self.inside(box)
            or not self._is_watermark(box)
            and not any(self._is_prose(line, box) for line in self.inside(box))
            and not self._has_running_text(box)
        ]
        shapes = [
            s
            for s in self.content.shapes
            if s.bbox[2] - s.bbox[0] < 0.95 * self.content.width
            and not any(centre_in(s.bbox, box) for box in known)
            and not self._is_watermark(s.bbox)
        ]
        for group in clusters(shapes, 1.5 * self.size):
            box = union(s.bbox for s in group)
            if len(group) >= 6 and min(box[2] - box[0], box[3] - box[1]) > 4 * self.size:
                prose = any(self._is_prose(line, box) for line in self.inside(box))
                if not prose and not self._has_running_text(box):
                    regions.append(box)
                elif len(group) >= 30:  # a drawing with an explanation in the same frame
                    labels = self._labels(box)
                    if labels:
                        self.take("figure", Keep.FIGURE, union(x.box for x in labels), labels)
        for box in regions:
            labels = [line for line in self.inside(box) if line not in self.long_text]
            self.take("figure", Keep.FIGURE, box, labels)

    def _has_running_text(self, box: Box) -> bool:
        """Whether much of the text in a frame is running text, and not the labels of a picture."""
        lines = self.inside(box)
        number = len(self.prose.intersection(lines))
        return number >= 5 and 5 * number > len(lines)

    def _is_watermark(self, box: Box) -> bool:
        """The size of a curved shape is not known exactly, so allow for a small difference."""
        return any(
            max(abs(a - b) for a, b in zip(box, x, strict=True)) < max(1.1, 0.03 * (x[2] - x[0]))
            for x in self.watermarks
        )

    def _labels(self, box: Box) -> list[Line]:
        """Short texts in a drawing that do not belong to a paragraph."""
        lines = self.inside(box)
        text = [line for line in lines if self._is_prose(line, box)]
        return [
            line
            for line in lines
            if len(line.text.split()) <= 3
            and not any(
                0 < line.baseline - x.baseline < 1.9 * x.size
                and abs(line.box[0] - x.box[0]) < 3 * x.size
                for x in text
            )
        ]

    @staticmethod
    def _is_prose(line: Line, box: Box) -> bool:
        words = len(line.text.split()) + len(re.findall(rf"[{HAN}]", line.text)) // 2
        return words >= 6 and line.box[2] - line.box[0] > 0.35 * (box[2] - box[0])

    def find_margins(self, around: Around) -> None:
        height = self.content.height
        found = []
        entries = [line for entry in self.entries for line in entry.used]
        for line in self.lines:
            if line in entries:
                continue  # a list of chapters can begin close to the edge of the page
            if in_margin(line.box, height):
                row = [x for x in self.lines if abs(x.baseline - line.baseline) < 1]
                numbered = any(x.text.strip().isdigit() for x in row)
                if numbered or any(normalise(line.text) in text for text in around.margin):
                    found.append(line)
        # Further inside, only what is outermost can be a running header
        near = [line for line in self.lines if in_margin(line.box, height, NEAR_MARGIN)]
        for sign, side in (
            (1, [line for line in near if line.box[1] < height / 2]),
            (-1, [line for line in near if line.box[1] > height / 2]),
        ):
            for _, row in groupby(
                sorted(side, key=lambda x: sign * x.baseline), key=lambda x: round(x.baseline / 3)
            ):
                rest = [line for line in row if line not in found]
                found += (running := [x for x in rest if self._is_running(x, around)])
                if len(running) < len(rest):
                    break
        for line in found:
            self.take("margin", Keep.MARGIN, line.box, [line])

    @staticmethod
    def _is_running(line: Line, around: Around) -> bool:
        text, middle = normalise(line.text), (line.box[1] + line.box[3]) / 2
        return any(text in other and abs(middle - y) < 3 for other, y in around.running)

    def find_contents(self) -> None:
        """Translate the titles in a table of contents, and keep the dots and page numbers."""
        for entry in self.entries:
            if not all(line in self.lines for line in entry.used):
                continue  # in a table or drawing
            self.lines = [line for line in self.lines if line not in entry.used]
            self.blocks.append(Block("contents", entry.rest, [], Keep.CONTENTS))
            # The link leads from the whole row to the page, so it stays as it is
            block = self._text_block(entry.title, self.pitch(entry.title), links=[])
            block.kind, block.leader = "contents", entry.leader
            if len(entry.title) > 1:
                block.indent = entry.title[0].box[0] - entry.title[1].box[0]
                block.box = union([block.box, *(g.bbox for g in entry.leader.number)])
            self.blocks.append(block)
        for line in list(self.lines):
            if LEADERS.search(line.text):  # the title is not clear
                self.take("contents", Keep.CONTENTS, line.box, [line])

    # ------------------------------------------------------------ running text

    def area_of(self, line: Line) -> int | None:
        hits = [i for i, box in enumerate(self.areas) if within(line, box)]
        return hits[-1] if hits else None

    @staticmethod
    def pitches(lines: list[Line]) -> list[float]:
        """The distance to the line below as a multiple of the font size, where there is one."""
        ratios = []
        for line in lines:
            below = [
                other.baseline - line.baseline
                for other in lines
                if abs(other.box[0] - line.box[0]) < 2
                and other.size == line.size
                and other.baseline > line.baseline + 0.9 * line.size
            ]
            if below and min(below) < 1.9 * line.size:
                ratios.append(min(below) / line.size)
        return ratios

    def pitch(self, lines: list[Line]) -> float:
        """The normal line distance as a multiple of the font size."""
        return min(self.pitches(lines), default=1.35)

    def pitch_of_text(self, lines: list[Line], size: float) -> float | None:
        """The line distance of running text in this size, if there is enough of it."""
        long = [x for x in lines if x.size == size and x.box[2] - x.box[0] > LONG * size]
        ratios = sorted(self.pitches(long))
        return ratios[0] if len(ratios) >= 3 and ratios[2] < 1.03 * ratios[0] else None

    def paragraphs(
        self, lines: list[Line], edges: tuple[float, float] | None = None
    ) -> list[Block]:
        """Join lines to paragraphs.

        ``edges`` are the end of the longest line and the farthest place where a line can end,
        by default taken from the lines that start at the same place.
        """
        normal = self.pitch(lines)
        ratios = {x.size: self.pitch_of_text(lines, x.size) or normal for x in lines}
        widths = [x.box[2] - x.box[0] for x in lines if x.box[2] - x.box[0] > LONG * x.size]
        usual = statistics.median(widths or [0])
        groups: list[list[Line]] = []
        for line in lines:
            for group in reversed(groups):
                last = group[-1]
                running = last.box[2] - last.box[0] > max(LONG * last.size, 2 / 3 * usual)
                ratio = ratios[line.size] if running else normal
                if self._continues(group, line, ratio, lines):
                    limits = edges or self._limits(group, line, lines)
                    unfinished = is_unfinished(last, line, lines)
                    if edges and group[0].text[0].isupper() and line.text[0].islower():
                        unfinished |= runs_on(last, line)  # a cell has room for one sentence
                    if is_new_line(last, line, *limits, unfinished):
                        continue  # the author started a new line here
                    group.append(line)
                    break
            else:
                groups.append([line])
        return [self._text_block(group, ratios[group[0].size]) for group in groups]

    def _side(self, line: Line) -> tuple[int, ...]:
        return side_of(line.box, line.baseline, self.strips)

    def _in_one_column(self, line: Line, other: Line) -> bool:
        """Whether no strip lies between two lines, and none ends where one of them is wider."""
        for strip, a, b in zip(self.strips, self._side(line), self._side(other), strict=True):
            if a != b and (a and b or any(x.box[0] < strip[0] < x.box[2] for x in (line, other))):
                return False
        return True

    def _limits(self, group: list[Line], line: Line, lines: list[Line]) -> tuple[float, float]:
        """The end of the longest line near a line, and where its column ends.

        If all lines are short, as in a list without markers, only the column shows how much
        room there was behind them.
        """
        last = group[-1]
        longest, limit = self._edges(last, lines)
        middles = [x.box[0] + x.box[2] for x in (last, line)]
        # Two short words of the same length can be centred as well
        same = abs(line.box[0] - last.box[0]) < 1 and len(last.text.split()) > 2
        centred = abs(middles[0] - middles[1]) < 0.6 * line.size and not same
        cut = not re.search(r"[.:;!?]$", last.text) and (
            len(last.text.split()) >= 8 or self._ends_sentence(line, lines)
        )
        if (
            len(group) == 1
            and self.prose.isdisjoint((last, line))
            and not (centred or cut or all_bold(last) or runs_on(last, line))
            and not CAPTION.match(last.text)
            and last.size < 1.15 * self.size
        ):
            longest = max(longest, self._end_of_column(last, line))
        return longest, limit

    def _ends_sentence(self, line: Line, lines: list[Line]) -> bool:
        """Whether a line looks like the rest of a sentence, which ends there or further below."""
        if len(line.text.split()) >= 6 and line.text[0].isupper():
            return False  # a sentence of its own
        below = [x for x in lines if abs(x.box[0] - line.box[0]) < 1 and x.size == line.size]
        for a, b in pairwise([line, *below[below.index(line) + 1 :], None]):
            if end := re.search(r"[.:;!?]$", a.text):
                return end[0] == "." and len(a.text.split()) > 1
            if b is None or b.baseline - a.baseline > 1.7 * a.size:
                break
        return False

    def _end_of_column(self, last: Line, line: Line) -> float:
        """Where running text would end that starts at the place of a line."""
        ends = sorted(x.box[2] for x in self.prose if x.box[0] - 1 <= last.box[0] < x.box[2])
        if not ends:
            return last.box[2]
        end = ends[3 * len(ends) // 4]  # some lines are short
        boxes = [x.box for x in self.texts]
        boxes += [*(shape.bbox for shape in self.content.shapes), *self.content.images]
        for box in boxes:
            if box[0] > last.box[2] and box[1] < line.box[3] and box[3] > last.box[1]:
                end = min(end, box[0] - line.size)
        area = self.area_of(last)
        return min(end, self.areas[area][2]) if area is not None else end

    def _edges(self, line: Line, lines: list[Line]) -> tuple[float, float]:
        """Look only at the lines right above and below. Others may belong to wider text."""
        same = [
            x
            for x in lines
            if abs(x.box[0] - line.box[0]) < 0.8 * line.size
            and abs(x.size - line.size) < 0.6
            and self.area_of(x) == self.area_of(line)
            and self._in_one_column(x, line)
        ]
        middle = same.index(line)
        end = line.box[2]
        for part in (same[middle::-1], same[middle:]):
            for a, b in pairwise(part):
                if abs(a.baseline - b.baseline) > 1.9 * line.size:
                    break
                end = max(end, b.box[2])
        return end, end

    def _continues(self, group: list[Line], line: Line, ratio: float, lines: list[Line]) -> bool:
        last, first = group[-1], group[0]
        ended = re.search(r"[.:;!?]$", last.text)
        most = 1.08 * ratio if ended else 1.13 * ratio
        if runs_on(last, line):
            most = 1.9
        elif not ended and len(last.text.split()) >= 10 and not begins_sentence(last, line):
            most = 1.25 * ratio  # a line with a subscript can stand a little lower
        if not 0.5 * line.size < line.baseline - last.baseline <= most * line.size:
            return False
        if abs(line.size - last.size) > 0.6:
            return False
        if starts_item(line) and not self._only_looks_like_item(last, line, lines):
            return False
        if self.area_of(line) != self.area_of(last) or self._rule_between(last, line):
            return False
        numbers = [bool(NUMBER.fullmatch(x.text.strip())) for x in (last, line)]
        apart = abs(line.box[0] - last.box[0]) > line.size
        if apart and any(numbers) and has_words(line.text + " " + last.text):
            return False  # a value at the axis of a chart, next to the title of the chart
        beside = [
            x.box[0]
            for x in lines
            if x.box[0] > last.box[2] + 1.5 * last.size
            and abs(x.baseline - last.baseline) < 0.3 * last.size
        ]
        if line.box[2] > min(beside, default=line.box[2]) + line.size:
            return False  # it runs below the next column, so it is not a part of this one
        entries = [ENTRY.match(x.text) for x in (first, line)]
        if all(entries) and entries[0][1] == entries[1][1]:
            named = re.search(r"^\d|[A-Za-z]{4}", first.text + " " + line.text)
            explained = named or entries[0][1] == ":"  # and no equations
            end = last.text.split()[-1]
            if explained and not SENTENCE.fullmatch(end) and not end.endswith("-"):
                return False  # codes and their meanings, as "0: Off" and "1: On"
        if not runs_on(last, line):
            if self._have_values(last, line):
                return False
            if NUMBER.fullmatch(line.text.strip()) and self._beside(line, right=True):
                return False  # the number of a row, and not the end of the sentence above
        labels = [self._label_of(x, lines) for x in (last, line)]
        if all(labels) and abs(labels[0].box[0] - labels[1].box[0]) < 0.3 * line.size:
            return False
        letters = [g for g in ink_of(last) if g.text.isalnum()] or ink_of(last)
        ends_bold, starts_bold = letters[-1].bold, ink_of(line)[0].bold
        if ends_bold != starts_bold and (all_bold(last) or all_bold(line)):
            return False
        left = content_start(first)
        if len(group) > 1:
            return abs(line.box[0] - last.box[0]) < 0.8 * line.size
        if any(abs(line.box[0] - x) < 0.3 * line.size for x in label_ends(first)):
            return True  # the text hangs next to a label such as "Figure 2:"
        if re.match(r"(?:Figure|Table) ", first.text) and not ended:
            middles = [x.box[0] + x.box[2] for x in (last, line)]
            if line.box[0] > last.box[0] + 1 and abs(middles[0] - middles[1]) < 0.6 * line.size:
                return True  # both lines of the caption are centred
        if HEADING_NUMBER.match(first.text) and len(first.text.split()) >= 10:
            if abs(line.box[0] - first.box[0]) < 0.3 * line.size:
                return True  # a paragraph with a number, which has a wide space behind it
        outdent = left - line.box[0]  # positive if the first line is indented
        return -0.8 * line.size < outdent < 3 * line.size and line.box[0] < last.box[2]

    def _beside(self, line: Line, right: bool) -> Line | None:
        """The nearest text in the same row on one side of a line."""
        sign, near, far = (1, 0, 2) if right else (-1, 2, 0)
        found = [
            x
            for x in self.texts
            if abs(x.baseline - line.baseline) < 0.3 * line.size
            and 0 < sign * (x.box[near] - line.box[far]) < LONG * line.size
        ]
        return min(found, key=lambda x: sign * x.box[near], default=None)

    def _has_value(self, line: Line) -> bool:
        """Whether it is the name of a row in a table, with a value or a dash behind it."""
        return any(
            abs(x.baseline - line.baseline) < 0.3 * line.size
            and x.box[0] > line.box[2]
            and self._side(x) == self._side(line)
            and re.fullmatch(rf"[-–—\s]+|{VALUE.pattern}", x.text.strip())
            for x in self.texts
        )

    def _have_values(self, last: Line, line: Line) -> bool:
        """Whether two short lines are rows of their own, with a value or a code beside each."""
        if last.box[2] - last.box[0] > LONG * last.size:
            return False
        for right in (True, False):
            pair = [self._beside(x, right) for x in (last, line)]
            if all(x and VALUE.fullmatch(x.text.strip()) for x in pair):
                (a, _, b, _), (c, _, d, _) = pair[0].box, pair[1].box
                aligned = min(abs(a - c), abs(b - d), abs(a + b - c - d) / 2) < 0.5 * line.size
                if aligned and not self._is_ruled(*pair):
                    return True
        return False

    def _is_ruled(self, upper: Line, lower: Line) -> bool:
        """Whether a line is drawn between two rows, so that text beside both is in one cell."""
        x = (upper.box[0] + upper.box[2]) / 2
        return any(
            s.bbox[0] < x < s.bbox[2]
            and s.bbox[3] - s.bbox[1] < 2
            and upper.baseline < s.bbox[3]
            and s.bbox[1] < lower.baseline
            for s in self.content.shapes
        )

    @staticmethod
    def _label_of(line: Line, lines: list[Line]) -> Line | None:
        """A label such as "Input:" that stands to the left of a line."""
        for x in lines:
            if x.box[2] < line.box[0] and abs(x.baseline - line.baseline) < 0.3 * line.size:
                if x.text.endswith((":", "：")):
                    return x
        return None

    def _rule_between(self, last: Line, line: Line) -> bool:
        """Many tables have only a line below each row."""
        start = min(last.box[0], line.box[0])
        end = max(last.box[2], line.box[2])
        return any(
            x0 < start + 1 and x1 > end - 1 and last.baseline < top and bottom < line.baseline
            for x0, top, x1, bottom in self.rules
        )

    def _only_looks_like_item(self, last: Line, line: Line, lines: list[Line]) -> bool:
        """A sentence may break before "V. The" or "10. Then", which look like list items."""
        marker = line.text.split()[0].strip("()[].")
        if marker in ("-", "–", "—") and not starts_item(last):  # a dash in a sentence
            level = abs(line.box[0] - last.box[0]) < 0.3 * line.size
            return level and line.text[2:3].islower()
        if not marker.isalnum() or abs(line.box[0] - last.box[0]) > 0.3 * line.size:
            return False
        if re.search(r"[.:;!?。：；！？]$", last.text):
            return False
        if last.box[2] < self._edges(last, lines)[0] - 2 * line.size:
            return False
        starts = {x.text.split()[0].strip("()[].") for x in lines if starts_item(x)}
        if marker.isdigit():
            return marker != "1" and not {str(int(marker) - 1), str(int(marker) + 1)} & starts
        if len(marker) > 1 or marker in "aAiI":
            return False
        return not {chr(ord(marker) - 1), chr(ord(marker) + 1)} & starts

    def _text_block(
        self, lines: list[Line], ratio: float, links: list[Link] | None = None
    ) -> Block:
        text = " ".join(line.text for line in lines)
        body = [g for line in lines for g in ink_of(line)]
        bold = all(all_bold(line) for line in lines)
        block = Block("paragraph", union(line.box for line in lines), lines)
        block.size = lines[0].size
        if len(lines) > 1:
            block.pitch = statistics.median(b.baseline - a.baseline for a, b in pairwise(lines))
        else:
            block.pitch = ratio * block.size

        pieces = join_lines(lines, self.vocabulary)
        skip = marker_length("".join(t for t, _ in pieces), bold)
        if bold:
            block.kind = "heading"
        elif skip:
            block.kind = "item"
        if sum(bool(MATH_FONT.search(g.font_name)) for g in body) > 0.5 * len(body):
            block.kind, block.keep = "formula", Keep.FORMULA
            return block
        if len(lines) > 1 and not skip:
            block.indent = max(lines[0].box[0] - lines[1].box[0], 0)
            if block.indent < 0.8 * block.size:
                block.indent = 0
        if not skip:
            block.tab = text_beside_label(lines)
        while skip and pieces:
            skip -= len(pieces.pop(0)[0])
        while pieces and not pieces[0][0].strip():
            pieces.pop(0)
        if not pieces:
            block.keep = Keep.MARKER
            return block
        links = self.content.links if links is None else links
        make_markup(block, pieces, self.chips, self.underlines, links)
        # Hyphens at the end of a line are not in the text, but have to go as well
        used = set(block.glyphs)
        ends = [ink_of(line)[-1] for line in lines[:-1]]
        block.glyphs += [g for g in ends if g.text in "-\u2010\u00ad" and g not in used]
        plain = without_tags(block.source)
        symbol = len(lines) == 1 and is_symbol(lines[0]) and not has_han(text)
        letters = re.fullmatch(r"[a-z]+", plain.strip())  # such as rxd, not a word
        # Small single words are what is left of names such as V with a low "ripple"
        low = block.size < 0.85 * self.size and len(lines) == 1
        abbreviation = letters and (low or not re.search(r"[aeiouy]", plain))
        words = WORD.search(plain) and has_words(plain) and has_words(without_names(plain, pieces))
        code = " " not in plain and plain.isupper() and not self.typed and all(g.mono for g in body)
        if symbol or abbreviation or code or not words:
            block.keep = Keep.CODE
            return block
        written = "".join(t for t, _ in pieces).strip()
        for test, reason in (
            (is_notice, Keep.NOTICE),
            (is_formula, Keep.FORMULA),
            (is_syntax, Keep.SYNTAX),
        ):
            if test(written):
                block.keep = reason
                return block
        chinese = len(re.findall(rf"[{HAN}]", block.source))
        words = len(re.findall(r"[A-Za-z]{2,}", plain))
        if chinese > 2 * words:
            block.keep = Keep.LANGUAGE
        elif len(UNREADABLE.findall(written)) > 0.1 * len(plain.split()):
            block.keep = Keep.UNREADABLE  # one in ten words may have such a letter
        return block

    def divide(self) -> None:
        """Find the parts of kept blocks that a person may want to have translated."""
        frames = [s.bbox for s in self.content.shapes if not self._is_watermark(s.bbox)]
        for block in self.blocks:
            if block.keep in (Keep.FIGURE, Keep.COLUMNS, Keep.MARGIN):
                for part in self.paragraphs(block.lines):
                    around = [f for f in frames if all(within(line, f) for line in part.lines)]
                    if around and block.keep == Keep.FIGURE:  # text in a drawn box
                        part.cell = min(around, key=lambda f: (f[2] - f[0]) * (f[3] - f[1]))
                        part.centred = is_centred([(line.box, part.cell) for line in part.lines])
                    block.parts.append(part)
            for part in block.parts:
                part.keep = part.keep or block.keep

    def find_leftovers(self) -> None:
        """Keep a text if a part of a formula in it would stay where it is, below the translation.

        This may be the bar of a root or a fraction, or a sign that is a line of its own.
        """
        taken = {*shapes_in(self.texts), *self.underlines, *self.chips}
        shapes = [shape for shape in self.content.shapes if shape not in taken]
        shapes += [x for shape in shapes for x in _strokes(shape, self.size)]
        bars = [
            shape.bbox
            for shape in shapes
            if (shape.ends or _is_bar(shape.bbox))
            and not is_white(shape)
            and not any(is_under(shape, glyph) for line in self.texts for glyph in line.glyphs)
        ]
        bars = [
            bar for bar in bars if not _is_piece(bar, bars) and not _underlines(bar, self.texts)
        ]
        level = [shape.bbox for shape in shapes if _is_bar(shape.bbox)]
        level = [bar for bar in level if not _is_piece(bar, level)]
        under = [shape.bbox for shape in self.underlines]
        signs = [
            line
            for block in self.blocks
            if block.keep
            for line in block.lines
            if not _begins_note(line, self.texts)
        ]
        lower: list[Line] = []
        for block in self.blocks:
            halves = [
                x
                for line in block.lines
                # In a formula the bar below a word can be the one of a fraction
                for bar in (level + under if "=" in line.text else level)
                for x in _below(bar, line, self.texts)
            ]
            lower += halves
            if block.keep:
                continue
            if halves or any(
                any(_crosses(bar, line) for bar in bars) or any(_stands_in(x, line) for x in signs)
                for line in block.lines
            ):
                block.keep = Keep.FORMULA
        for block in self.blocks:
            if not block.keep and any(line in lower for line in block.lines):
                block.keep = Keep.FORMULA

    def find_names(self) -> None:
        """One word in capitals is a name, unless the headings of the page are written so.

        A title that begins with a small letter, such as mstatus, is one as well.
        """
        texts = [(b, without_tags(b.source)) for b in self.blocks if not b.keep and not b.cell]
        spans = [span for block, _ in texts for span in block.spans.values()]
        names = {span.text for span in spans if span.protected}
        for block, _ in texts:
            large = block.size > 1.15 * self.size or block.source in names
            title = block.leader or block.kind == "heading" and large
            if title and re.fullmatch(r"[a-z][a-z0-9_.]+", block.source):
                block.keep = Keep.CODE
        if any(is_headline(text) for _, text in texts):
            return
        for block, text in texts:
            lone = lone_names(text)
            words = [x for x in lone if x.lower() in STRESSED or ENGLISH.search(x)]
            if lone and (len(words) < len(lone) or "()" in text):
                block.keep = Keep.CODE

    def find_centred(self) -> None:
        """Titles in the middle of the page, of their column, or above their table."""
        open_blocks = [block for block in self.blocks if block.keep != Keep.MARGIN]
        text = [line.box for block in open_blocks for line in block.lines]
        if not text:
            return
        captions = [b for b in self.blocks if not b.keep and CAPTION.match(plain_source(b))]
        titles = [line.box for block in captions for line in block.lines]
        cells = [line.box for b in open_blocks if b.kind in ("table", "cell") for line in b.lines]
        columns = [union(text)]
        columns += [b.box for b in self.blocks if b.kind == "table" or len(b.lines) >= 3]
        shown = [b.box for b in self.blocks if b.kind in ("table", "figure")]
        for block in self.blocks:
            if (
                block.keep
                or block.cell
                or block.leader
                or block.kind == "item"
                or len(block.lines) > 4
            ):
                continue
            boxes, size = [line.box for line in block.lines], block.size
            same = [box for box in text if abs(box[0] - boxes[0][0]) < 1 and box not in boxes]
            if self._ends_at_right(block, text):
                block.at_right, block.indent = True, 0
                continue
            chance = titles + cells if block in captions else titles
            if any(box not in chance for box in same):
                continue  # several lines start here, so they are aligned at the left
            _, top, right, bottom = block.box
            middles = [box[0] + box[2] for box in boxes]
            # Only what is not at the left edge of the text, a table or a picture can be centred
            edges = [*columns, *(box for box in shown if touches(box, block.box, 3 * size))]
            free = not starts_item(block.lines[0]) and not any(
                abs(box[0] - boxes[0][0]) < size and box[2] - right > 3 * size for box in edges
            )
            if block in captions and free and max(middles) - min(middles) < 0.8 * size:
                # It has its place below or above a picture, which is not always recognised
                if any(
                    abs(box[2] - right) < 0.2 * size and boxes[0][0] - box[0] > 3 * size
                    for box in columns
                ):
                    block.at_right, block.indent = True, 0
                    continue
                level = (b for b in text if abs(b[3] - boxes[0][3]) < 1 and b not in titles)
                if not any(0 < b[0] - boxes[0][2] < 5 * size for b in level):
                    block.centred, block.indent = True, 0
                    continue
            if same:
                continue
            near = [b for b in text if 0 < max(b[1] - bottom, top - b[3]) < 1.5 * size]
            if len(boxes) == 1 and free:
                if any(
                    abs(b[0] + b[2] - middles[0]) < 0.6 * size
                    and abs(b[0] - boxes[0][0]) > 1.5 * size
                    for b in near
                ):
                    block.centred, block.indent = True, 0  # below or above another centred line
                    continue
            for left, _, right, _ in columns:
                sides = [(box[0] - left, right - box[2]) for box in boxes]
                if all(min(a, b) > 1.5 * size and abs(a - b) < 0.4 * size for a, b in sides):
                    block.centred, block.indent = True, 0
                    break

    @staticmethod
    def _ends_at_right(block: Block, text: list[Box]) -> bool:
        """Whether only the ends of its lines, and of those next to it, are below each other."""
        size, (_, top, right, bottom) = block.size, block.box
        near = [b for b in text if b[1] < bottom + size and b[3] > top - size and b[0] < right]
        ends = [b for b in near if abs(b[2] - right) < 0.5]
        starts = [b[0] for b in ends]
        alone = not any(abs(b[0] - x) < 1 and abs(b[2] - right) > 1 for x in starts for b in text)
        inside = all(b in ends for b in near if b[2] > min(starts))
        return len(ends) > 1 and max(starts) - min(starts) > 3 * size and alone and inside

    def set_space(self) -> None:
        """How far a translation may extend without running into anything."""
        content = self.content
        columns = [line.box for block in self.blocks if not block.keep for line in block.lines]
        solid = [
            s.bbox
            for s in content.shapes
            if s not in self.chips
            and s not in self.underlines
            and not (s.curved and self._is_watermark(s.bbox))
        ]
        lookup = set(solid)
        for block in (*self.blocks, *(part for b in self.blocks for part in b.parts)):
            if not block.can_translate:
                continue
            first = next(g for g in block.glyphs if g.text.strip())
            left, top, right, bottom = first.bbox[0], *block.box[1:]
            if block.leader:
                block.space = (left, block.lines[-1].baseline, block.leader.stop, bottom)
                continue
            if block.cell:
                around = [block.cell]
                others = [
                    x.box
                    for b in self.blocks
                    if b is not block
                    for x in b.lines
                    if x not in block.lines
                ]
                inner = [b for b in others if centre_in(b, block.cell)]
            else:
                around = [b for b in self.areas if within(block.lines[0], b)]
                inner = ([b for b in solid if b not in around] if around else solid) + [
                    b.box for b in self.blocks if b is not block and block not in b.parts
                ]
                for figure in self.blocks:
                    if figure.kind == "figure" and touches(figure.box, block.box):
                        inner += [x.box for x in figure.lines]
                for whole in self.blocks:  # a part must not run into the others
                    if block in whole.parts:
                        inner += [x.box for x in whole.lines if x not in block.lines]
            for area in around:
                right = max(right, area[2] - (left - area[0]))
            if not around:
                same = [c for c in columns if c[0] < right and c[2] > left]
                right = max([right, *(c[2] for c in same)])
                # A word that went to the next line shows that the column ends before it
                right = min([right, *(end_with_next_word(*two) for two in pairwise(block.lines))])
            beside = [b for b in inner if b[1] < bottom and b[3] > top and b[0] >= block.box[2]]
            # Other text needs a clear gap, or two columns read like one
            ends = [b[0] - (4 if b in lookup else max(4, block.size)) for b in beside]
            right = max(block.box[2], min([right, *ends]))
            # Text that flows around a picture stays beside it from the first line to the last.
            # Beside the last line there can be a formula, which says nothing about the others.
            for box in inner:
                rows = [x.box for x in block.lines[:-1] if x.box[1] < box[3] and x.box[3] > box[1]]
                if rows and max(x[2] for x in rows) <= box[0] < block.box[2]:
                    right = min(right, box[0] - 4)
            limits = [b[3] for b in around]
            limits += [b[1] for b in inner if b[1] >= bottom - 1 and b[0] < right and b[2] > left]
            floor = min([(1 - MARGIN) * content.height, *limits]) - 0.3 * block.size
            if block.centred and not block.cell:
                before = [b[2] for b in inner if b[1] < bottom and b[3] > top and b[2] <= left]
                start, end = min(c[0] for c in [block.box, *columns]), max(right, block.box[2])
                middle = (block.box[0] + block.box[2]) / 2
                half = min(end - middle, middle - max([start, *(x + 4 for x in before)]))
                half = max(half, (block.box[2] - block.box[0]) / 2)
                left, right = middle - half, middle + half
            elif block.at_right:
                before = [b[2] + 4 for b in inner if b[1] < bottom and b[3] > top and b[2] <= left]
                start = min(c[0] for c in [block.box, *columns])
                left, right = min(block.box[0], max([start, *before])), block.box[2]
            elif block.centred:
                edge = min(3, block.box[0] - block.cell[0])
                left, right = block.cell[0] + edge, block.cell[2] - edge
            block.space = (left, block.lines[0].baseline, right, max(bottom, floor))


def plain_source(block: Block) -> str:
    return re.sub(r"<[^>]*>", "", block.source)


def in_margin(box: Box, height: float, share: float = MARGIN) -> bool:
    return box[3] < share * height or box[1] > (1 - share) * height


def normalise(text: str) -> str:
    """For comparing pages: programs place spaces differently, and numbers count the pages."""
    return re.sub(r"\d+", "#", "".join(text.split()))


def analyze(
    content: PageContent,
    glyphs: list[Glyph],
    plumber_page: Any,
    around: Around,
    with_parts: bool = False,
) -> list[Block]:
    """Sort the visible glyphs of a page into blocks.

    ``with_parts`` also divides kept tables and drawings, for a person who chooses by hand.
    """
    size = body_size(glyphs)
    borders = upright_borders(plumber_page, 2.5 * size) + signs_in_text(content, size)
    borders += between_links(content.links)
    page = _Page(content, glyphs, around.vocabulary, around.images, with_parts, borders)
    page.find_margins(around)
    page.find_backgrounds()
    page.find_tables(plumber_page)
    page.find_ruled()
    page.find_figures()
    page.find_code_lines()
    page.find_contents()
    page.find_fractions()
    page.find_aligned_columns()
    page.blocks += page.paragraphs(page.lines)
    if with_parts:
        page.divide()
    page.find_leftovers()
    page.find_names()
    page.find_centred()
    page.set_space()
    turned = [g for g in glyphs if not g.upright and g.text.strip()]
    if turned:
        page.blocks.append(Block("turned", union(g.bbox for g in turned), [], Keep.TURNED))
    blocks = sorted(page.blocks, key=lambda b: (b.box[1], b.box[0]))
    texts = [b for b in blocks if not b.keep]
    for number, (block, following) in enumerate(pairwise(texts), 1):
        if len(block.source.split()) <= SHORT and not block.leader:
            near = texts[number : number + NEAR]  # in the same column, if there are several
            below = (b for b in near if b.box[0] < block.box[2] and b.box[2] > block.box[0])
            block.context = plain_source(next(below, following))
            if following.leader:
                block.context = "; ".join(plain_source(b) for b in texts[number : number + NEAR])
    titles = [b for b in blocks if b.leader and b.source]
    for number, block in enumerate(titles):
        if not block.keep and len(block.source.split()) <= SHORT:
            near = titles[max(number - NEAR, 0) : number + NEAR + 1]
            names = dict.fromkeys(plain_source(b) for b in near if b.source != block.source)
            block.context = "Table of contents: " + "; ".join(names)
    return blocks
