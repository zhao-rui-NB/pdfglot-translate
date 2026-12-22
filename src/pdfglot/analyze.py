"""Find out what the text on a page is: paragraphs, lists, code, tables or figure text.

Only running text and sentences in table cells are marked for translation. Everything else
carries the reason why it stays as it is.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from collections.abc import Iterable
from dataclasses import replace
from itertools import groupby, pairwise
from typing import Any

from .languages import HAN, LANGUAGES, Language
from .model import STRESSED, Block, Box, Glyph, Line, Link, PageContent, Shape, Span

PRIVATE = r"\uf000-\uf0ff"  # signs of fonts such as Wingdings, which have no meaning as text
BULLETS = rf"\-•◦▪‣●○■–∙·①-⑳❶-❿◆◇★✧{PRIVATE}"
MARKER = re.compile(
    rf"(\(?(?:\d{{1,2}}|[a-zA-Z]|[ivx]{{1,4}})[.)]|[{BULLETS}])(?=\s|$)|\*{{1,3}}(?=[^\s*])"
)
HEADING_NUMBER = re.compile(r"(?:(?:\d+|[A-Z])(?:\.\d+)+\.?|\d+\.)(?=\s)")
LEADERS = re.compile(r"(?:\. ?){5,}")
MATH_FONT = re.compile(r"math|cmmi|cmsy|cmex|symbolmt", re.I)
ADDRESS = re.compile(r"(?:https?://|www\.)\S+|\S+@\S+\.\w+")
# A name such as SIGNED or FIFO_EN, also with small letters elsewhere in the text
NAME = re.compile(r"[A-Z][A-Z0-9_]*[A-Z0-9]")
WORD = re.compile(rf"[A-Za-z]{{2,}}|[{HAN}]")
SHORT = 3  # words; a heading such as "Run" cannot be translated without context
# Small words that sentences need but names, values and most table entries do not have
SENTENCE = re.compile(
    r"\b(?:a|an|the|this|these|that|which|it|is|are|was|be|been|has|have|can|may|must|will|"
    r"should|does|not|of|to|in|on|at|by|for|from|with|and|or|if|when|while|then|than|as)\b",
    re.I,
)
GUTTER = 0.8  # smallest gap between text columns, as a multiple of the font size
MARGIN = 0.09  # share of the page height where running headers and footers sit


# ---------------------------------------------------------------- geometry


def union(boxes: Iterable[Box]) -> Box:
    boxes = list(boxes)
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def rounded(box: Box) -> Box:
    return tuple(round(v) for v in box)


def touches(a: Box, b: Box, gap: float = 0) -> bool:
    return a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]


def centre_in(box: Box, region: Box) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return region[0] <= x <= region[2] and region[1] <= y <= region[3]


def clusters(shapes: list[Shape], gap: float) -> list[list[Shape]]:
    """Group shapes that touch each other."""
    groups: list[tuple[Box, list[Shape]]] = []
    for shape in shapes:
        box, members = shape.bbox, [shape]
        while True:  # the box grows, so look again until nothing else touches it
            near = [g for g in groups if touches(g[0], box, gap)]
            if not near:
                break
            groups = [g for g in groups if g not in near]
            box = union([box, *(g[0] for g in near)])
            members += [m for g in near for m in g[1]]
        groups.append((box, members))
    return [members for _, members in groups]


# ---------------------------------------------------------------- lines


def is_han(text: str) -> bool:
    return bool(re.fullmatch(rf"[{HAN}，。、；：？！（）「」《》]", text))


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


def drawn_bullets(glyphs: list[Glyph]) -> list[Glyph]:
    """Old programs draw a list marker as a full stop, much larger than the text after it."""
    result = []
    for glyph in glyphs:
        if glyph.text == ".":
            x, y = glyph.origin
            row = [
                g.size
                for g in glyphs
                if g.text.strip()
                and 0 < g.bbox[0] - x < 1.5 * glyph.size
                and abs(g.origin[1] - y) < 0.12 * glyph.size
            ]
            if row and 2 * max(row) < glyph.size:
                box = glyph.bbox[0], y - 0.15 * glyph.size, glyph.bbox[2], y
                glyph = replace(glyph, text="•", bbox=box)
        result.append(glyph)
    return result


def is_symbol(line: Line) -> bool:
    """One word with letters of different sizes, such as I with a small "ref"."""
    sizes = [g.size for g in ink_of(line)]
    return " " not in line.text.strip() and max(sizes) > 1.15 * min(sizes)


def within(line: Line, box: Box) -> bool:
    """Whether a box is really behind the whole line."""
    return centre_in(line.box, box) and box[0] - 2 <= line.box[0] and line.box[2] <= box[2] + 2


def ink_of(line: Line) -> list[Glyph]:
    return [g for g in line.glyphs if g.text.strip()]


def all_bold(line: Line) -> bool:
    """Whether the line looks like a heading. Code words in a heading are not bold."""
    glyphs = [g for g in ink_of(line) if not g.mono]
    return bool(glyphs) and all(g.bold for g in glyphs)


def make_line(glyphs: list[Glyph]) -> Line:
    ink = [g for g in glyphs if g.text.strip()]
    pieces: list[tuple[str, Glyph | None]] = []
    last = None
    for glyph in glyphs:
        if not glyph.text.strip():
            if pieces and pieces[-1][0] != " ":
                pieces.append((" ", glyph))
            continue
        if last and pieces[-1][0] != " ":
            gap = glyph.bbox[0] - last.bbox[2]
            limit = 0.4 if glyph.mono and last.mono else 0.17
            chinese = is_han(glyph.text) and is_han(last.text)
            if gap > limit * min(glyph.size, last.size) and not chinese:
                pieces.append((" ", None))
        pieces.append((glyph.text, glyph))
        last = glyph
    while pieces[-1][0] == " ":
        pieces.pop()
    words = [g for g in ink if not g.mono] or ink  # code is often set a little smaller
    return Line(
        glyphs=glyphs,
        box=union(g.bbox for g in ink),
        baseline=statistics.median(g.origin[1] for g in ink),
        size=Counter(round(g.size, 1) for g in words).most_common(1)[0][0],
        pieces=pieces,
    )


def make_lines(glyphs: list[Glyph]) -> list[Line]:
    """Group glyphs by baseline and split at wide gaps such as columns."""
    rows: list[tuple[float, float, list[Glyph]]] = []
    for glyph in sorted(glyphs, key=lambda g: (g.origin[1], g.bbox[0])):
        for y, size, row in rows[-6:]:
            shift = abs(y - glyph.origin[1])
            small = glyph.size < 0.85 * size and shift < 0.55 * size  # sub- or superscript
            if shift <= 0.12 * max(size, glyph.size) or (small and glyph.text.strip()):
                row.append(glyph)
                break
        else:
            rows.append((glyph.origin[1], glyph.size, [glyph]))

    gutters = find_gutters([row for _, _, row in rows])
    lines = []
    for _, _, row in rows:
        parts: list[list[Glyph]] = [[]]
        last = None
        for glyph in sorted(row, key=lambda g: g.bbox[0]):
            if glyph.text.strip():
                if last:
                    wide = 1.8 * max(glyph.size, last.size)
                    if glyph.mono and last.mono:
                        wide *= 6
                    gap = glyph.bbox[0] - last.bbox[2]
                    between = any(last.bbox[2] <= x <= glyph.bbox[0] for x in gutters)
                    if gap > wide or (between and gap > GUTTER * glyph.size):
                        text = "".join(g.text for g in parts[-1]).strip()
                        if not (MARKER.fullmatch(text) and gap < 5 * glyph.size):
                            parts.append([])
                last = glyph
            parts[-1].append(glyph)
        lines += [make_line(p) for p in parts if any(g.text.strip() for g in p)]
    return sorted(lines, key=lambda line: (line.baseline, line.box[0]))


def find_gutters(rows: list[list[Glyph]]) -> list[float]:
    """Positions of narrow gaps between text columns, as in two-column papers.

    A gap between words can be as wide as a gutter, but not at the same place in most rows.
    """
    gaps: list[tuple[int, float, float]] = []
    extents = {}
    for number, row in enumerate(rows):
        ink = sorted((g for g in row if g.text.strip()), key=lambda g: g.bbox[0])
        if not ink:
            continue
        left, right = ink[0].bbox[0], max(g.bbox[2] for g in ink)
        extents[number] = left, right
        for a, b in pairwise(ink):
            size = max(a.size, b.size)
            # Text on both sides must be wide, unlike list markers and line numbers
            if b.bbox[0] - a.bbox[2] > GUTTER * size and not (a.mono and b.mono):
                if a.bbox[2] - left > 8 * size and right - b.bbox[0] > 8 * size:
                    gaps.append((number, a.bbox[2], b.bbox[0]))
    found = []
    while gaps:
        x = max(
            ((a + b) / 2 for _, a, b in gaps), key=lambda x: sum(a <= x <= b for _, a, b in gaps)
        )
        open_rows = {n for n, a, b in gaps if a <= x <= b}
        crossing = sum(
            n not in open_rows and extents[n][0] < x < extents[n][1]
            for n in range(min(open_rows), max(open_rows) + 1)
            if n in extents
        )
        if len(open_rows) < 8:
            break
        if len(open_rows) >= 3 * crossing:
            found.append(x)
        gaps = [g for g in gaps if not g[1] <= x <= g[2]]
    return found


def mono_share(lines: list[Line]) -> float:
    ink = [g for line in lines for g in line.glyphs if g.text.strip()]
    return sum(g.mono for g in ink) / len(ink)


# ---------------------------------------------------------------- regions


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


class _Page:
    """Working state while the lines of one page are sorted into blocks."""

    def __init__(
        self,
        content: PageContent,
        glyphs: list[Glyph],
        vocabulary: set[str],
        source: Language,
        watermarks: set[Box],
    ):
        self.source = source
        self.watermarks = watermarks
        self.content = content
        self.vocabulary = vocabulary
        sizes = Counter(round(g.size, 1) for g in glyphs if g.text.strip())
        self.size = sizes.most_common(1)[0][0] if sizes else 10.0  # of the body text
        upright = [g for g in glyphs if g.upright]
        self.lines = make_lines(drawn_bullets(upright))
        self.blocks: list[Block] = []
        self.chips: list[Shape] = []
        self.areas: list[Box] = []  # coloured boxes that contain whole lines

    def take(self, kind: str, keep: str, region: Box, lines: list[Line]) -> None:
        self.lines = [line for line in self.lines if line not in lines]
        self.blocks.append(Block(kind, region, lines, keep))

    def inside(self, region: Box) -> list[Line]:
        return [line for line in self.lines if centre_in(line.box, region)]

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
                self.take("code", "程式碼或終端輸出", box, lines)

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
                    self.take("code", "程式碼或終端輸出", union(x.box for x in lines), lines)

    def find_tables(self, plumber_page: Any) -> None:
        for table in plumber_page.find_tables():
            if self._is_chart(plumber_page, table.bbox):
                self._take_chart(table.bbox)
                continue
            lines = self.inside(table.bbox)
            # One row is enough: a table may continue from the page before
            if max(sum(c is not None for c in row.cells) for row in table.rows) >= 2 and lines:
                self.take("table", "表格", tuple(table.bbox), lines)
                self.find_descriptions(self.blocks[-1], exact_cells(plumber_page, table.bbox))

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
            if line not in lines and touches(line.box, region, near):
                if is_symbol(line) or not re.search(
                    rf"\b[A-Za-z][a-z]{{4,}}\b|[{HAN}]{{4}}", line.text
                ):
                    lines.append(line)
        self.take("figure", "圖片或圖中文字", union([region, *(x.box for x in lines)]), lines)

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
                column.append((cell, make_lines(inside)))
        if any(g.text.strip() for g in glyphs):
            table.lines += make_lines(glyphs)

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
            for cell, texts in found:
                words = [0 if b.keep else len(ordinary_words(b)) for b in texts]
                # English names and terms are usual in Chinese, but not the other way round
                least = 1 if self.source.han else 2
                chosen = self.source.han or (descriptions and max(words) >= 3)
                if chosen or any(is_sentence(b) for b in texts):
                    for block, count in zip(texts, words, strict=True):
                        if count >= least:
                            block.kind, block.cell, block.centred = "cell", cell, centred
                            self.blocks.append(block)
                            table.lines = [x for x in table.lines if x not in block.lines]

    def find_aligned_columns(self) -> None:
        """Rows with three or more separate parts are probably a table without lines."""
        rows = [list(r) for _, r in groupby(self.lines, key=lambda line: round(line.baseline))]
        wide = [line for row in rows if len(row) >= 3 for line in row]
        if sum(len(row) >= 3 for row in rows) >= 2:
            self.take("table", "可能是表格，無法確定欄位", union(x.box for x in wide), wide)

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
                if not any(self._is_prose(line, box) for line in self.inside(box)):
                    regions.append(box)
                elif len(group) >= 30:  # a drawing with an explanation in the same frame
                    labels = self._labels(box)
                    if labels:
                        self.take("figure", "圖片或圖中文字", union(x.box for x in labels), labels)
        for box in regions:
            self.take("figure", "圖片或圖中文字", box, self.inside(box))

    def _is_watermark(self, box: Box) -> bool:
        return any(
            max(abs(a - b) for a, b in zip(box, x, strict=True)) < 1.1 for x in self.watermarks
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

    def find_margins(self, repeated: set[str]) -> None:
        height = self.content.height
        found = []
        for line in self.lines:
            if in_margin(line.box, height):
                row = [x for x in self.lines if abs(x.baseline - line.baseline) < 1]
                numbered = any(x.text.strip().isdigit() for x in row)
                if numbered or any(normalise(line.text) in text for text in repeated):
                    found.append(line)
        for line in found:
            self.take("margin", "頁首或頁尾", line.box, [line])

    def find_contents(self) -> None:
        for line in list(self.lines):
            if LEADERS.search(line.text):
                self.take("contents", "目錄", line.box, [line])

    # ------------------------------------------------------------ running text

    def area_of(self, line: Line) -> int | None:
        hits = [i for i, box in enumerate(self.areas) if within(line, box)]
        return hits[-1] if hits else None

    @staticmethod
    def pitch(lines: list[Line]) -> float:
        """The normal line distance as a multiple of the font size."""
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
        return min(ratios) if ratios else 1.35

    def paragraphs(
        self, lines: list[Line], edges: tuple[float, float] | None = None
    ) -> list[Block]:
        """Join lines to paragraphs.

        ``edges`` are the end of the longest line and the farthest place where a line can end,
        by default taken from the lines that start at the same place.
        """
        ratio = self.pitch(lines)
        groups: list[list[Line]] = []
        for line in lines:
            for group in reversed(groups):
                if self._continues(group, line, ratio, lines):
                    if is_new_line(group[-1], line, *(edges or self._edges(group[-1], lines))):
                        continue  # the author started a new line here
                    group.append(line)
                    break
            else:
                groups.append([line])
        return [self._text_block(group, ratio) for group in groups]

    def _edges(self, line: Line, lines: list[Line]) -> tuple[float, float]:
        """Look only at the lines right above and below. Others may belong to wider text."""
        same = [
            x
            for x in lines
            if abs(x.box[0] - line.box[0]) < 0.8 * line.size
            and abs(x.size - line.size) < 0.6
            and self.area_of(x) == self.area_of(line)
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
        most = 1.9 if runs_on(last, line) else (1.08 if ended else 1.13) * ratio
        if is_han(last.text[-1]):
            # Chinese sentences go on without a sign, but only after a full line
            column = [x.box[2] for x in lines if x.box[0] < last.box[2] and x.box[2] > last.box[0]]
            if last.box[2] < max(column) - 2.5 * line.size:
                return False
            if is_han(line.text[0]):
                most = max(most, 2.2 if last.text[-1] in "。：；！？" else 3.2)
        if not 0.5 * line.size < line.baseline - last.baseline <= most * line.size:
            return False
        if abs(line.size - last.size) > 0.6:
            return False
        if starts_item(line) and not self._only_looks_like_item(last, line, lines):
            return False
        if self.area_of(line) != self.area_of(last):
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
        outdent = left - line.box[0]  # positive if the first line is indented
        return -0.8 * line.size < outdent < 3 * line.size and line.box[0] < last.box[2]

    def _only_looks_like_item(self, last: Line, line: Line, lines: list[Line]) -> bool:
        """A sentence may break before "V. The" or "10. Then", which look like list items."""
        marker = line.text.split()[0].strip("().")
        if not marker.isalnum() or abs(line.box[0] - last.box[0]) > 0.3 * line.size:
            return False
        if re.search(r"[.:;!?。：；！？]$", last.text):
            return False
        if last.box[2] < self._edges(last, lines)[0] - 2 * line.size:
            return False
        starts = {x.text.split()[0].strip("().") for x in lines if starts_item(x)}
        if marker.isdigit():
            return marker != "1" and not {str(int(marker) - 1), str(int(marker) + 1)} & starts
        if len(marker) > 1 or marker in "aAiI":
            return False
        return not {chr(ord(marker) - 1), chr(ord(marker) + 1)} & starts

    def _text_block(self, lines: list[Line], ratio: float) -> Block:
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
            block.kind, block.keep = "formula", "公式"
            return block
        if len(lines) > 1 and not skip:
            block.indent = max(lines[0].box[0] - lines[1].box[0], 0)
            if block.indent < 0.8 * block.size:
                block.indent = 0
        while skip and pieces:
            skip -= len(pieces.pop(0)[0])
        while pieces and not pieces[0][0].strip():
            pieces.pop(0)
        if not pieces:
            block.keep = "只有編號或符號"
            return block
        make_markup(block, pieces, self.chips, self.content.links)
        # Hyphens at the end of a line are not in the text, but have to go as well
        used = set(block.glyphs)
        ends = [ink_of(line)[-1] for line in lines[:-1]]
        block.glyphs += [g for g in ends if g.text in "-\u2010\u00ad" and g not in used]
        if not WORD.search(re.sub(r"<[^>]*>", " ", block.source)):
            block.keep = "只有編號、代號或符號"
        elif len(lines) == 1 and is_symbol(lines[0]) and not re.search(f"[{HAN}]", text):
            block.keep = "只有編號、代號或符號"
        elif not has_words(re.sub(r"<[^>]*>", " ", block.source)):
            block.keep = "只有編號、代號或符號"
        if block.keep:
            return block
        chinese = len(re.findall(rf"[{HAN}]", block.source))
        words = len(re.findall(r"[A-Za-z]{2,}", re.sub(r"<[^>]*>", " ", block.source)))
        if chinese == 0 if self.source.han else chinese > 2 * words:
            block.keep = "不是原文的語言"
        elif re.search(r"\(cid:\d+\)|\ufffd", text):
            block.keep = "有無法辨識的字元"
        return block

    def set_space(self) -> None:
        """How far a translation may extend without running into anything."""
        content = self.content
        columns = [line.box for block in self.blocks if not block.keep for line in block.lines]
        solid = [
            s.bbox
            for s in content.shapes
            if s not in self.chips and not (s.curved and self._is_watermark(s.bbox))
        ]
        for block in self.blocks:
            if block.keep:
                continue
            first = next(g for g in block.glyphs if g.text.strip())
            left, top, right, bottom = first.bbox[0], *block.box[1:]
            if block.cell:
                around = [block.cell]
                others = [x.box for b in self.blocks if b is not block for x in b.lines]
                inner = [b for b in others if centre_in(b, block.cell)]
            else:
                around = [b for b in self.areas if within(block.lines[0], b)]
                inner = [b for b in solid if b not in around] + [
                    b.box for b in self.blocks if b is not block
                ]
            for area in around:
                right = max(right, area[2] - (left - area[0]))
            if not around:
                same = [c for c in columns if c[0] < right and c[2] > left]
                right = max([right, *(c[2] for c in same)])
            beside = [b for b in inner if b[1] < bottom and b[3] > top and b[0] >= block.box[2]]
            right = max(block.box[2], min([right, *(b[0] - 4 for b in beside)]))
            limits = [b[3] for b in around]
            limits += [b[1] for b in inner if b[1] >= bottom - 1 and b[0] < right and b[2] > left]
            floor = min([(1 - MARGIN) * content.height, *limits]) - 0.3 * block.size
            if block.centred and block.cell:
                edge = min(3, block.box[0] - block.cell[0])
                left, right = block.cell[0] + edge, block.cell[2] - edge
            block.space = (left, block.lines[0].baseline, right, max(bottom, floor))


# ---------------------------------------------------------------- text


def in_margin(box: Box, height: float) -> bool:
    return box[3] < MARGIN * height or box[1] > (1 - MARGIN) * height


def normalise(text: str) -> str:
    return re.sub(r"\d+", "#", " ".join(text.split()))


def marker_length(text: str, bold: bool) -> int:
    match = MARKER.match(text) or (HEADING_NUMBER.match(text) if bold else None)
    return match.end() if match else 0


def ordinary_words(block: Block) -> list[str]:
    """Words that are not names such as RP2040, clk_sys or GPIO."""
    text = re.sub(r"<[^>]*>", " ", block.source)
    english = re.findall(r"(?<![\w/.-])[A-Za-z]?[a-z]+(?![\w/]|[.-]\w)", text)
    return english + re.findall(rf"[{HAN}]{{1,2}}", text)  # most Chinese words have two letters


def has_words(text: str) -> bool:
    """Whether there is more than names and units such as USB, PIN39, mA or GPIOs."""
    word = rf"(?<![\w/])[A-Za-z][a-z]{{2,}}(?!\w)|[a-z]{{3}}|\b[A-Z]{{4,}}\b|[{HAN}]"
    return bool(re.search(word, text) or SENTENCE.search(text))


def is_sentence(block: Block) -> bool:
    """Whether a text in a table describes something, unlike a name or a short term."""
    words = ordinary_words(block)
    small = any(SENTENCE.fullmatch(w) or is_han(w[0]) for w in words)
    return not block.keep and len(words) >= 5 and small


def runs_on(last: Line, line: Line) -> bool:
    """Whether a sentence clearly goes on in the next line."""
    word = last.text.split()[-1]
    open_end = word[-1] in ",-\u2010\u00ad" or SENTENCE.fullmatch(word)
    return bool(open_end or (line.text[0].islower() and word[-1] not in ".:;!?"))


def is_new_line(last: Line, line: Line, longest: float, limit: float) -> bool:
    """Whether the author started a new line although the first word had space before."""
    ink = ink_of(line)
    end = ink[0].bbox[2]
    for text, glyph in line.pieces:
        if not text.strip():
            break
        if glyph:
            end = glyph.bbox[2]
            if is_han(text):  # Chinese can break after any letter
                break
    needed = last.box[2] + end - ink[0].bbox[0] + 0.5 * line.size
    if needed + 2 * line.size < longest:
        return True
    # The space may end before the cell does, so look at the text as well
    ended = re.search(r"[.:;!?。：；！？]$", last.text) and not line.text[0].islower()
    return needed < limit and bool(ended or re.match(r"\w+ ?[=:] ", line.text))


def starts_item(line: Line) -> bool:
    return marker_length(line.text, all_bold(line)) > 0


def label_ends(line: Line) -> list[float]:
    """Where text starts after a list marker or a label with a colon, at the start of a line."""
    found = []
    seen = ""
    for text, glyph in line.pieces:
        if len(seen.split()) > 4:
            break
        after = re.search(r"(?:^|\s)\S*(?::|\d[.)])\s$", seen)
        if glyph and text.strip() and after:
            found.append(glyph.bbox[0])
        seen += text
    return found


def content_start(line: Line) -> float:
    skip = marker_length(line.text, True)
    for text, glyph in line.pieces:
        if skip <= 0 and glyph and text.strip():
            return glyph.bbox[0]
        skip -= len(text)
    return line.box[0]


def join_lines(lines: list[Line], vocabulary: set[str]) -> list[tuple[str, Glyph | None]]:
    """Connect lines with a space, or without one after a hyphen or inside a path."""
    pieces: list[tuple[str, Glyph | None]] = []
    for line in lines:
        if pieces:
            before = "".join(t for t, _ in pieces[-40:])
            head = re.search(r"([A-Za-z]+)[-\u2010\u00ad]$", before)
            tail = re.match(r"[a-z]+|[A-Z]+(?![a-z])", line.text)
            if head and tail and head[1][-1].islower() == tail[0].islower():
                whole = (head[1] + tail[0]).lower()
                hyphenated = f"{head[1]}-{tail[0]}".lower()
                parts = {head[1].lower(), tail[0].lower()} <= vocabulary
                if hyphenated not in vocabulary and (whole in vocabulary or not parts):
                    if head[1].islower() or head[1].isupper() or whole in vocabulary:
                        pieces.pop()
            elif not (pieces[-1][1] and pieces[-1][1].mono and before[-1] in "/_-="):
                if not before.endswith("-") and not (is_han(before[-1]) and is_han(line.text[0])):
                    pieces.append((" ", None))
        pieces += line.pieces
    return pieces


def words_of(text: str) -> set[str]:
    """Words for deciding about hyphens. The last word of a line may be cut off."""
    words: set[str] = set()
    for line in text.splitlines():
        for word in line.split()[:-1]:
            if word.endswith("-"):  # cut off at the end of a line in the left column
                continue
            words.add(word.strip(".,;:()\"'“”‘’").lower())
            words.update(re.findall(r"[a-z]+", word.lower()))
    return words


def make_markup(
    block: Block, pieces: list[tuple[str, Glyph | None]], chips: list[Shape], links: list[Link]
) -> None:
    """Turn styled text into plain text with short tags that a model can keep."""

    def look(glyph: Glyph) -> tuple:
        chip = next((c for c in chips if centre_in(glyph.bbox, c.bbox)), None)
        link = next((x for x in links if centre_in(glyph.bbox, x.bbox)), None)
        colour = str(glyph.paint.fill)
        # Parts of one link or one word on a background may be spread over two lines
        target = str(link.annotation.get("/A") or link.annotation.get("/Dest")) if link else None
        # Signs without a meaning cannot be written with another font
        original = glyph.mono or bool(re.match(f"[{PRIVATE}]", glyph.text))
        return original, glyph.bold, colour, chip is not None, target

    runs: list[tuple[tuple, list[tuple[str, Glyph | None]]]] = []
    for text, glyph in pieces:
        if not text.strip() or glyph is None:
            if runs:
                runs[-1][1].append((text, glyph))
            continue
        key = look(glyph)
        if runs and runs[-1][0] == key:
            runs[-1][1].append((text, glyph))
        else:
            runs.append((key, [(text, glyph)]))

    # The normal look is the most common one, but never bold if there is a choice
    plain = [(k, run) for k, run in runs if not k[0] and k[4] is None]
    words = [(k, run) for k, run in plain if re.search(r"\w", "".join(t for t, _ in run))]
    light = [(k, run) for k, run in words if not k[1]]
    weight: Counter = Counter()
    for key, run in light or words or plain:
        weight[key] += len(run)
    normal = weight.most_common(1)[0][0] if weight else None

    block.glyphs = [g for _, g in pieces if g]
    mixed = re.search(rf"[a-z]{{2}}|[{HAN}]", "".join(t for t, _ in pieces))
    out = []
    for key, run in runs:
        text = "".join(t for t, _ in run)
        space = " " if text.endswith(" ") else ""
        text = text.strip()
        glyphs = [g for _, g in run if g]
        ink = [g for g in glyphs if g.text.strip()]
        link = next((x for x in links if centre_in(ink[0].bbox, x.bbox)), None)
        protected = key[0] or bool(link and ADDRESS.fullmatch(text))
        if key != normal and mixed and NAME.fullmatch(text) and text.lower() not in STRESSED:
            protected = True  # bold or coloured, so it is a field or register, not a word
        span = Span(ink, text, protected, key[1], ink[0].paint, link)
        span.boxes = [c for c in chips if any(centre_in(g.bbox, c.bbox) for g in ink)]
        if key == normal or (not protected and not re.search(r"\w", text)):
            if block.base is None and key == normal:
                block.base = span
            out.append(text + space)
            continue
        name = f"{'x' if protected else 'b'}{len(block.spans) + 1}"
        block.spans[name] = span
        out.append((f"<{name}/>" if protected else f"<{name}>{text}</{name}>") + space)
    if block.base is None:
        block.base = next(iter(block.spans.values()))
    block.source = "".join(out).strip()


# ---------------------------------------------------------------- entry point


def analyze(
    content: PageContent,
    glyphs: list[Glyph],
    plumber_page: Any,
    repeated: set[str],
    vocabulary: set[str],
    source: Language = LANGUAGES["en"],
    watermarks: set[Box] | None = None,
) -> list[Block]:
    """Sort the visible glyphs of a page into blocks.

    ``watermarks`` are rounded boxes of images and curves that pages around this one have too.
    """
    page = _Page(content, glyphs, vocabulary, source, watermarks or set())
    page.find_margins(repeated)
    page.find_backgrounds()
    page.find_tables(plumber_page)
    page.find_figures()
    page.find_code_lines()
    page.find_contents()
    page.find_aligned_columns()
    page.blocks += page.paragraphs(page.lines)
    page.set_space()
    turned = [g for g in glyphs if not g.upright and g.text.strip()]
    if turned:
        page.blocks.append(Block("turned", union(g.bbox for g in turned), [], "旋轉的文字"))
    blocks = sorted(page.blocks, key=lambda b: (b.box[1], b.box[0]))
    texts = [b for b in blocks if not b.keep]
    for block, following in pairwise(texts):
        if len(block.source.split()) <= SHORT and not source.han:
            block.context = re.sub(r"<[^>]*>", "", following.source)
    return blocks
