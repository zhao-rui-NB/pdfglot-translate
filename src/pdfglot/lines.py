"""Put the glyphs of a page together to lines, and tell how a line starts and ends."""

from __future__ import annotations

import re
import statistics
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from functools import partial
from itertools import pairwise, takewhile
from unicodedata import normalize

from .geometry import centre_in, union
from .model import Box, Glyph, Line, Shape
from .tex import EXTENSION, ROOT
from .tex import SYMBOLS as TEX_SYMBOLS

PRIVATE = r"\uf000-\uf0ff"  # signs of fonts such as Wingdings, which have no meaning as text
NO_MEANING = "\uf0ff"
BULLETS = rf"\-•◦▪‣●⚫⬤○■–—∙·①-⑳❶-❿◆◇★✧{PRIVATE}"
BULLET_SIGNS = re.compile(rf"[{BULLETS}]")
MARKER = re.compile(
    rf"(\(?(?:\d{{1,2}}|[a-zA-Z]|[ivx]{{1,4}})[.)]|\[(?:\d{{1,2}}|[a-zA-Z])\]|\(cid:\d+\)|[{BULLETS}])(?=\s|$)|\*{{1,3}}(?=[^\s*])"
    r"|>(?=\s+[A-Za-z])"  # and not a value such as "> 3 V"
)
CHAPTER = re.compile(r"(\d+(?:\.\d+)*|[A-Z](?:\.\d+)*)\s+(?=[A-Z][A-Za-z]+)")
HEADING_NUMBER = re.compile(r"(?:(?:\d+|[A-Z])(?:\.\d+)+\.?|\d+\.)(?=\s)")
# Small words that sentences need but names, values and most table entries do not have
SENTENCE = re.compile(
    r"\b(?:a|an|the|this|these|that|which|it|is|are|was|be|been|has|have|can|may|must|will|"
    r"should|does|not|of|to|in|on|at|by|for|from|with|and|or|if|when|while|then|than|as)\b",
    re.I,
)
LOOKALIKES = str.maketrans("ʼ˚∼⋅⁄◼◾\u2206\u2126", "’°~·/■▪ΔΩ", "\ufe0e\ufe0f") | {
    0xF020: " ",
    0xF0A0: " ",
}
# Fonts that hold only signs, although their letters may be called "a" or "@". Not Symbol itself,
# which has figures of its own.
MATH_LETTER = re.compile("[\u210e\U0001d400-\U0001d7ff]")  # slanted or bold ones of their own
SIGNS = re.compile(r"dingbat|webding|wingding|(?<!SegoeUI)(?<=[a-z])symbol", re.I)
# The Symbol font of PostScript, as programs write it when they do not know the meaning
SYMBOLS = {
    0xF000 + code: sign
    for code, sign in {
        0x2B: "+", 0x2D: "−", 0x3C: "<", 0x3D: "=", 0x3E: ">", 0x44: "Δ", 0x57: "Ω", 0x61: "α",
        0x62: "β", 0x6D: "µ", 0x70: "π", 0x71: "θ", 0x7E: "~", 0xA3: "≤", 0xB0: "°", 0xB1: "±",
        0xB3: "≥", 0xB4: "×", 0xB7: "•", 0xB9: "≠", 0xBB: "≈", 0xD7: "·",
    }.items()
}  # fmt: skip
BRACKET = re.compile(r"[()\[\]{}\ue000-\uf8ff]")  # large ones may be private signs
SUBSCRIPT = 8  # such as "standby"
SUPERSCRIPT = 6  # letters, as in (1)(2)
NOTES = re.compile(
    r"(?:\(\w\)){3,}|\(\w+ ?\d+\)|\d{1,2}(?:[,–-]\d{1,2})*|\[?\d{1,3}(?:[,–-]\d{1,3})*[\],]"
)  # more of them, (Note 1), a number such as 1 or 1,2,3, or a citation such as [16, 31]
ADDRESS = re.compile(r"(?:https?://|www\.)\S+|\S+@\S+\.\w+")
LABEL = re.compile(r"[A-Z]\w*(?: \w+){0,2}: ")  # as in "Sensor 2: 0 to 3 V"
ASSIGNMENT = re.compile(r"\S{1,20} ?(?:←|:=)")
REMARK = re.compile(  # but not the end of a sentence, as "tip."
    r"(?:Note|Remark|Caution|Warning|Important|Tip|NOTE|CAUTION|WARNING)s?(?: \d+)?[:.] ?(?=\S)"
)
CASE = re.compile(r"(?:if|for) \S+ ?[=<>≤≥≠\u0338]")
BESIDE_BORDER = 0.6  # width of a gap with a border in it, in letter sizes
GUTTER = 0.8  # smallest gap between text columns, as a multiple of the font size


def readable(glyph: Glyph) -> str:
    """The usual sign for one that only looks the same, or that is a number of the Symbol font."""
    text = glyph.text
    if "symbol" in glyph.font_name.lower():
        text = text.translate(SYMBOLS)
    if MATH_LETTER.fullmatch(text):
        text = normalize("NFKC", text)
    if SIGNS.search(glyph.font_name) and re.fullmatch(r"[\w@]", text, re.ASCII):
        text = NO_MEANING
    return text.translate(LOOKALIKES) or text


def is_printed_twice(glyph: Glyph, other: Glyph) -> bool:
    """Some programs print a letter again a little beside itself, to make it look bold."""
    (x, y), (other_x, other_y) = glyph.origin, other.origin
    near = abs(x - other_x) < 0.2 * (glyph.bbox[2] - glyph.bbox[0])
    return glyph.text == other.text and near and abs(y - other_y) < 0.1 * glyph.size


def ink_of(line: Line) -> list[Glyph]:
    return [g for g in line.glyphs if g.text.strip()]


def is_raised(glyph: Glyph) -> bool:
    """Whether it is a superscript, such as the 2 of a square or a trademark sign."""
    return glyph.rise > 0.15 * glyph.size


def is_lowered(glyph: Glyph) -> bool:
    """Whether it is a subscript, such as the letters after the V of a voltage."""
    return glyph.rise < -0.08 * glyph.size


def all_bold(line: Line) -> bool:
    """Whether the line looks like a heading. Code words in a heading are not bold."""
    glyphs = [g for g in ink_of(line) if not g.mono and not is_raised(g)]
    return bool(glyphs) and all(g.bold for g in glyphs)


def mono_share(lines: list[Line]) -> float:
    ink = [g for line in lines for g in line.glyphs if g.text.strip()]
    return sum(g.mono for g in ink) / len(ink)


def is_symbol(line: Line) -> bool:
    """One word with letters of different sizes, such as I with a small "ref"."""
    sizes = [g.size for g in ink_of(line)]
    return " " not in line.text.strip() and max(sizes) > 1.15 * min(sizes)


def within(line: Line, box: Box) -> bool:
    """Whether a box is really behind the whole line."""
    return centre_in(line.box, box) and box[0] - 2 <= line.box[0] and line.box[2] <= box[2] + 2


def make_line(glyphs: list[Glyph]) -> Line:
    ink = [g for g in glyphs if g.text.strip()]
    pieces: list[tuple[str, Glyph | None]] = []
    last = None
    for glyph in glyphs:
        if not glyph.text.strip():
            if pieces and pieces[-1][0] != " ":
                pieces.append((" ", glyph))
            continue
        if last and is_printed_twice(last, glyph):
            pieces.append(("", glyph))  # not to be read twice, but it must go with the other one
            continue
        if last and pieces[-1][0] != " ":
            gap = glyph.bbox[0] - last.bbox[2]
            limit = 0.4 if glyph.mono and last.mono else 0.17
            size = min(glyph.size, last.size)
            if is_lowered(glyph) and not is_lowered(last) and last.text.isalpha():
                limit, size = 0.25, last.size  # some programs set an index a little apart
            if gap > limit * size:
                pieces.append((" ", None))
        pieces.append((readable(glyph), glyph))
        last = glyph
    while pieces[-1][0] == " ":
        pieces.pop()
    words = [g for g in ink if not g.mono] or ink  # code is often set a little smaller
    words = [g for g in words if not BRACKET.search(g.text)] or words  # they can be much larger
    words = [g for g in words if not (is_raised(g) or is_lowered(g))] or words
    return Line(
        glyphs=glyphs,
        box=union(g.bbox for g in ink),
        baseline=statistics.median(g.origin[1] for g in ink),
        size=Counter(round(g.size, 1) for g in words).most_common(1)[0][0],
        pieces=pieces,
    )


def make_lines(
    glyphs: list[Glyph], borders: Sequence[Box] = (), bars: Sequence[Box] = ()
) -> list[Line]:
    """Group glyphs by baseline and split at wide gaps such as columns.

    ``borders`` are upright lines on the page and small drawings. No text goes on behind one.
    ``bars`` are thin level lines, of which some belong to a fraction.
    """
    rows: list[tuple[float, float, list[Glyph]]] = []
    for glyph in sorted(glyphs, key=lambda g: (g.origin[1], g.bbox[0])):
        found = None
        for number, (y, size, row) in enumerate(rows[-6:], max(len(rows) - 6, 0)):
            shift = abs(y - glyph.origin[1])
            # Sub- or superscript. Next to a large first letter of a chapter there is only text
            small = 0.3 * size < glyph.size < 0.85 * size and shift < 0.55 * size
            if shift <= 0.12 * max(size, glyph.size) or (small and glyph.text.strip()):
                new = replace(glyph, rise=y - glyph.origin[1]) if small else glyph
                lowered = small and glyph.origin[1] - y > 0.12 * size
                if lowered and (
                    not _has_room(glyph, row, size) or _is_exponent(glyph, glyphs, row)
                ):
                    continue  # it belongs to a letter of the next line, or to another column
                if not found or follows(glyph.bbox[0], row, size):  # not one of another column
                    found = number, new
        if found:
            y, size, row = rows[found[0]]
            row.append(found[1])
            if glyph.text.isalnum():  # bullets can be much smaller or larger than the text
                rows[found[0]] = y, max(size, glyph.size), row
        else:
            rows.append((glyph.origin[1], glyph.size, [glyph]))
    add_hanging(rows)
    add_superscripts(rows, bars)
    add_subscripts(rows)

    pieces = [part for _, _, row in rows for part in cut_at_borders(row, borders)]
    gutters = find_gutters(pieces)
    pieces = [part for row in pieces for part in _cut(row, partial(_is_gutter, gutters=gutters))]
    stretched = find_stretched(pieces)
    lines = []
    for number, row in enumerate(pieces):
        parts = [row] if number in stretched else _cut(row, _is_wide)
        lines += [make_line(p) for p in parts if any(g.text.strip() for g in p)]
    return sorted(lines, key=lambda line: (line.baseline, line.box[0]))


def _cut(row: list[Glyph], is_gap: Callable[[Glyph, Glyph], bool]) -> list[list[Glyph]]:
    """Split a row between two letters, but not behind a list marker."""
    parts: list[list[Glyph]] = [[]]
    last = None
    for glyph in sorted(row, key=lambda g: g.bbox[0]):
        if glyph.text.strip():
            if last and is_gap(last, glyph):
                text = "".join(g.text for g in parts[-1]).strip()
                near = glyph.bbox[0] - last.bbox[2] < 5 * glyph.size
                if not (MARKER.fullmatch(text) and near):
                    parts.append([])
            last = glyph
        parts[-1].append(glyph)
    return parts


def _is_gutter(left: Glyph, right: Glyph, gutters: list[float]) -> bool:
    start, end = left.bbox[2], right.bbox[0]
    return end - start > GUTTER * right.size and any(start <= x <= end for x in gutters)


def _is_wide(left: Glyph, right: Glyph) -> bool:
    letters = 1.8 * (6 if left.mono and right.mono else 1)
    return right.bbox[0] - left.bbox[2] > letters * max(left.size, right.size)


def hangs(glyph: Glyph) -> bool:
    """Whether it is a large sign of TeX, with its origin at the top."""
    if glyph.text in "ˆ˜":
        return False
    root = glyph.text == ROOT and TEX_SYMBOLS.search(glyph.font_name)
    return bool(root or EXTENSION.search(glyph.font_name))


def add_hanging(rows: list[tuple[float, float, list[Glyph]]]) -> None:
    """The large signs of TeX hang down from their origin instead of standing on the line."""
    for _, _, row in list(rows):
        for glyph in sorted((g for g in row if hangs(g)), key=lambda g: g.bbox[0]):
            x0, _, x1, bottom = glyph.bbox
            usual = (
                0.5 * (bottom - glyph.origin[1]) / glyph.size + 0.25
            )  # in the middle of the line
            hosts = []
            for base, size, line in rows:
                drop = (base - glyph.origin[1]) / glyph.size
                ink = [g for g in line if g.text.strip() and (g.rise or not hangs(g))]
                beside = any(
                    max(x0 - g.bbox[2], g.bbox[0] - x1) < 0.5 * size
                    for g in ink
                    if g.size > 0.85 * size or g.rise
                )
                if abs(drop - usual) < 0.4 and size > 0.85 * glyph.size and beside:
                    hosts.append((abs(drop - usual), base, line))
            if hosts:
                _, base, line = min(hosts, key=lambda host: host[0])
                row.remove(glyph)
                line.append(replace(glyph, rise=base - glyph.origin[1]))
    rows[:] = [entry for entry in rows if entry[2]]


def add_superscripts(
    rows: list[tuple[float, float, list[Glyph]]], bars: Sequence[Box] = ()
) -> None:
    """Superscripts stand higher than their line, so they were sorted into rows of their own."""
    largest = [max((g.size for g in row if g.text.strip()), default=0) for _, _, row in rows]
    for number, (y, _, row) in enumerate(rows):
        for (base, _, line), size in zip(rows[number + 1 :], largest[number + 1 :], strict=True):
            if base - y > 0.7 * size:
                if base - y > 2 * largest[number] + 20:
                    break  # the rows are sorted by height
                continue
            if base - y < 0.12 * size:
                continue
            ink = [g.bbox for g in line if g.text.strip()]
            level = [g.bbox for g in line if g.text.strip() and not is_lowered(g)]
            for group in _groups(row, 0.25 * size):
                if max(g.size for g in group) >= 0.95 * size:
                    continue
                start, end = group[0].bbox[0], group[-1].bbox[2]
                # Longer ones are lines of small text next to something large
                text = "".join(g.text for g in group)
                # A number with nothing behind it can belong to the next column
                inside = any(0 <= box[0] - end < 0.6 * size for box in level)
                wide = NOTES.fullmatch(text) and (inside or not text.isdigit())
                if wide and any(_is_upper_half(group, bar, level, size) for bar in bars):
                    wide = False
                gap = 0.6 if wide else 0.3
                note = MARKER.fullmatch(text) and ink  # as (1) before the text of a footnote
                if (
                    (len(group) <= SUPERSCRIPT or NOTES.fullmatch(text))
                    and (
                        any(-0.35 * size < start - box[2] < gap * size for box in ink)
                        or (note and 0 < min(box[0] for box in ink) - end < 1.5 * size)
                    )
                    and not any(start < (box[0] + box[2]) / 2 < end for box in level)
                ):
                    for glyph in group:
                        row.remove(glyph)
                        line.append(replace(glyph, rise=base - glyph.origin[1]))
                    ink += [glyph.bbox for glyph in group]  # the next one may stand behind it


def _is_upper_half(group: list[Glyph], bar: Box, level: list[Box], size: float) -> bool:
    """Whether a small number stands on the bar of a fraction, beside the rest of its line."""
    start, end = group[0].bbox[0], group[-1].bbox[2]
    on_it = bar[0] - 1 < start and end < bar[2] + 1 and 0 < bar[1] - group[0].origin[1] < 0.6 * size
    return on_it and not any(bar[0] < (box[0] + box[2]) / 2 < bar[2] for box in level)


def add_subscripts(rows: list[tuple[float, float, list[Glyph]]]) -> None:
    """Lower letters that were not sorted into their line are in rows of their own, too."""
    for number, (y, _, row) in enumerate(rows):
        for base, line_size, line in rows[max(0, number - 6) : number]:
            if not 0.12 * line_size < y - base <= 0.35 * line_size:
                continue
            for group in _groups(row, 0.25 * line_size):
                if group[0].size > 1.15 * line_size or len(group) > SUBSCRIPT:
                    continue
                if follows(group[0].bbox[0], line, line_size):
                    for glyph in group:
                        row.remove(glyph)
                        line.append(replace(glyph, rise=base - glyph.origin[1]))


def _has_room(glyph: Glyph, row: list[Glyph], size: float) -> bool:
    """Whether a small letter stands close behind another one, and not under one."""
    x0, _, x1, _ = glyph.bbox
    ink = [g.bbox for g in row if g.text.strip()]
    near = any(-0.3 * size < x0 - box[2] < 0.5 * size for box in ink)
    middle = (x0 + x1) / 2
    return near and not any(
        box[0] < middle < box[2] or x0 - 0.1 * glyph.size < box[0] < middle for box in ink
    )


def _is_exponent(glyph: Glyph, glyphs: list[Glyph], row: list[Glyph]) -> bool:
    """Whether a letter of the next line ends closer to a small one than those of this row."""

    def gap(others: Iterable[Glyph]) -> float:
        return min((abs(glyph.bbox[0] - g.bbox[2]) for g in others if g.text.strip()), default=99)

    size = glyph.size / 0.7
    below = (g for g in glyphs if 0.2 < (g.origin[1] - glyph.origin[1]) / size < 0.7)
    letters = (g for g in below if g.size > 1.15 * glyph.size and re.match(r"[\w)\]]", g.text))
    return gap(letters) < min(0.06 * size, gap(row))


def follows(x: float, row: list[Glyph], size: float) -> bool:
    """Whether something at ``x`` touches the end of a letter in the row, maybe a slanted one."""
    return any(-0.2 * size < x - g.bbox[2] < 0.12 * size for g in row if g.text.strip())


def _groups(row: list[Glyph], gap: float) -> list[list[Glyph]]:
    """Letters that stand close together."""
    groups: list[list[Glyph]] = []
    for glyph in sorted((g for g in row if g.text.strip()), key=lambda g: g.bbox[0]):
        if groups and glyph.bbox[0] - groups[-1][-1].bbox[2] < gap:
            groups[-1].append(glyph)
        else:
            groups.append([glyph])
    return groups


def find_gutters(rows: list[list[Glyph]]) -> list[float]:
    """Positions of narrow gaps between text columns, as in two-column papers.

    A gap between words can be as wide as a gutter, but not at the same place in most rows.
    """
    gaps: list[tuple[int, float, float]] = []
    extents, sizes = {}, {}
    for number, row in enumerate(rows):
        ink = sorted((g for g in row if g.text.strip()), key=lambda g: g.bbox[0])
        if not ink:
            continue
        left, right = ink[0].bbox[0], max(g.bbox[2] for g in ink)
        extents[number] = left, right
        sizes[number] = ink[0].size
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
        beside = {n for n, a, b in gaps if a <= x <= b}
        # Rows of columns that are not at the same height have only one of them
        near = 3 * statistics.median(sizes[n] for n in beside)
        ending = {n for n, (_, right) in extents.items() if x - near < right < x}
        starting = {n for n, (left, _) in extents.items() if x < left < x + near}
        open_rows = len(beside)
        if min(len(ending), len(starting)) + open_rows >= 6:
            beside |= ending | starting
        crossing = sum(
            n not in beside and extents[n][0] < x < extents[n][1]
            for n in range(min(beside), max(beside) + 1)
            if n in extents
        )
        if len(beside) >= max(8, (3 if open_rows >= 8 else 10) * crossing):
            found.append(x)
        gaps = [g for g in gaps if not g[1] <= x <= g[2]]
    return found


def cut_at_borders(row: list[Glyph], borders: Sequence[Box]) -> list[list[Glyph]]:
    """Split a row where an upright line or a small drawing stands between two words.

    Lines of a chart also run through its labels, so the gap has to be wider than a space.
    """
    row = sorted(row, key=lambda g: g.bbox[0])
    ink = [g for g in row if g.text.strip()]
    if not ink:
        return [row]
    y = statistics.median(g.origin[1] for g in ink)
    size = ink[0].size
    near = [(x0, x1) for x0, top, x1, bottom in borders if top < y and y - 0.3 * size < bottom]
    parts: list[list[Glyph]] = [[]]
    last = None
    for glyph in row:
        if glyph.text.strip():
            wide = last and glyph.bbox[0] - last.bbox[2] > BESIDE_BORDER * glyph.size
            if wide and any(
                last.bbox[2] - 1 <= x0 and x1 <= glyph.bbox[0] + 1
                for x0, x1 in near
                if x0 < x1 or last.text != ","
            ):
                parts.append([])
            last = glyph
        parts[-1].append(glyph)
    return parts


def find_stretched(rows: list[list[Glyph]]) -> set[int]:
    """Rows of justified text with few words, so that the spaces between them are very wide.

    Such a row starts and ends exactly like the full line right above it. The next line is full
    as well, or it begins with a word that was too long for the row. TeX makes the space after a
    sentence much wider than the others, which are not even wide then.
    """
    found, shapes = set(), []
    for number, row in enumerate(rows):
        words = _groups(row, 0.2 * max((g.size for g in row), default=0))
        if len(words) > 1 and MARKER.fullmatch("".join(g.text for g in words[0])):
            words = words[1:]
        if words:
            size = words[0][0].size
            spaces = [(b[0].bbox[0] - a[-1].bbox[2]) / size for a, b in pairwise(words)] or [0]
            ended = [word[-1].text in ".:?!" for word in words[:-1]] or [False]
            width = words[0][-1].bbox[2] - words[0][0].bbox[0]
            shape = words[0][0].bbox[0], words[-1][-1].bbox[2], words[0][0].origin[1], size
            shapes.append((number, *shape, spaces, ended, width))
    for number, left, right, y, size, spaces, ended, _ in shapes:
        if not 1.8 < max(spaces) < 8:
            continue
        inside = [space for space, last in zip(spaces, ended, strict=True) if not last]
        after = [space for space, last in zip(spaces, ended, strict=True) if last]
        # Between columns only one gap is wide
        even = min(spaces) >= 0.6 * max(spaces)
        tex = len(inside) > 1 and 0.4 < min(inside) and max(inside) < min(1.8, 1.7 * min(inside))
        tex = tex and max(after) < 3.5 * max(inside)
        near = [
            (other_y - y, abs(x1 - right) < 1, max(other) <= 1.8, width)
            for _, x0, x1, other_y, _, other, _, width in shapes
            if abs(x0 - left) < 1 and 0 < abs(other_y - y) < 1.6 * size
        ]
        above = [(same, full) for distance, same, full, _ in near if distance < 0]
        below = [(same, full, width) for distance, same, full, width in near if distance > 0]
        room = (sum(spaces) - 0.25 * len(spaces)) * size
        if even and any(same and full for same, full in above):
            if any((same and full) or width > room for same, full, width in below) or (
                not below and len(spaces) >= 3
            ):
                found.add(number)
        elif tex and any(same for _, same, *_ in near):
            if any(same or width > room for same, _, width in below):
                found.add(number)
    return found


def drawn_bullets(glyphs: list[Glyph]) -> list[Glyph]:
    """Old programs draw a list marker as a full stop, much larger than the text after it."""
    result = []
    ink = sorted((g for g in glyphs if g.text.strip()), key=lambda g: g.bbox[0])
    for glyph in glyphs:
        if glyph.text == ".":
            (x, y), size = glyph.origin, glyph.size
            first = bisect_right(ink, x, key=lambda g: g.bbox[0])
            near = takewhile(lambda g, end=x + 1.5 * size: g.bbox[0] < end, ink[first:])
            row = [g.size for g in near if abs(g.origin[1] - y) < 0.12 * size]
            if row and 2 * max(row) < size:
                box = glyph.bbox[0], y - 0.15 * size, glyph.bbox[2], y
                glyph = replace(glyph, text="•", bbox=box)
        result.append(glyph)
    return result


def cut_at_bullets(lines: list[Line]) -> list[Line]:
    """Split a line that runs up to a list marker of the next column, below or above others."""
    starts = Counter((ink_of(x)[0].text, round(x.box[0])) for x in lines)
    result = []
    for line in lines:
        words = [n for n, g in enumerate(line.glyphs) if g.text.isalnum()]
        cut = [
            number
            for number, g in enumerate(line.glyphs)
            if BULLET_SIGNS.fullmatch(g.text)
            and g.text not in "-–—"
            and starts[g.text, round(g.bbox[0])] >= 3
            and words
            and number > words[0]
        ]
        parts = [line.glyphs[a:b] for a, b in pairwise([0, *cut, len(line.glyphs)])]
        parts = [part for part in parts if any(g.text.strip() for g in part)]
        result += [make_line(part) for part in parts] if len(parts) > 1 else [line]
    return result


def marker_length(text: str, bold: bool) -> int:
    if re.fullmatch(r"([-–•*]) .+ \1", text):
        return 0  # decoration on both sides of a title
    match = MARKER.match(text) or (HEADING_NUMBER.match(text) if bold else None)
    return match.end() if match else 0


def starts_item(line: Line) -> bool:
    return marker_length(line.text, all_bold(line)) > 0


def label_ends(line: Line) -> list[float]:
    """Where text starts after a list marker, a label with a colon or the number of a row."""
    found = []
    seen = ""
    end = line.box[0]
    gaps: list[float] = []
    second = None  # where the second word starts
    for text, glyph in line.pieces:
        if glyph and text.strip():
            start = glyph.bbox[0]
            if seen.endswith(" "):
                gaps.append(start - end)
                second = second or start
                row = re.fullmatch(r"\d+\s", seen) and gaps[-1] > 0.7 * line.size
                colon = re.search(r"(?:^|\s)\S*(?::|\d[.)])\s$", seen)
                if (row or colon) and len(seen.split()) <= 4:
                    found.append(start)
            end = glyph.bbox[2]
        seen += text
    # A label without a colon, as "Caution", has a wider gap than there is between other words
    if len(gaps) > 2 and re.match(r"[A-Z][A-Za-z]+\s", seen):
        if gaps[0] > max(0.7 * line.size, 1.2 * max(gaps[1:])):
            found.append(second)
    return found


def text_beside_label(lines: list[Line]) -> float:
    """How far the text begins to the right of a label such as "NOTE:", if it has its own column."""
    first, *others = lines
    for start in label_ends(first):
        if others and all(abs(line.box[0] - start) < 0.3 * line.size for line in others):
            return start - first.box[0]
    if not others:
        before = [g for g in ink_of(first) if g.text == ":"][:1]
        after = [x for x in label_ends(first)[:1] if before and x > before[0].bbox[2]]
        if after and after[0] - before[0].bbox[2] > 0.7 * first.size:
            return after[0] - first.box[0]
        if number := CHAPTER.match(first.text):
            ink = ink_of(first)
            last, start = ink[number.end(1) - 1], ink[number.end(1)]
            if start.bbox[0] - last.bbox[2] > 0.7 * first.size:
                return start.bbox[0] - first.box[0]
    return 0


def content_start(line: Line) -> float:
    skip = marker_length(line.text, True)
    for text, glyph in line.pieces:
        if skip <= 0 and glyph and text.strip():
            return glyph.bbox[0]
        skip -= len(text)
    return line.box[0]


def runs_on(last: Line, line: Line) -> bool:
    """Whether a sentence clearly goes on in the next line."""
    word = last.text.split()[-1]
    open_end = word[-1] in ",-\u2010\u00ad" or SENTENCE.fullmatch(word)
    return bool(open_end or (line.text[0].islower() and word[-1] not in ".:;!?"))


def begins_sentence(last: Line, line: Line) -> bool:
    """Whether a line seems to begin a sentence, and not to go on with a name as "Serial Number"."""
    return bool(re.match(r"[A-Z][a-z]+ [a-z]", line.text)) and not last.text.split()[-1].istitle()


def end_with_next_word(last: Line, line: Line) -> float:
    """Where the last line would end if the first word of this one were still on it."""
    ink = ink_of(line)
    end = ink[0].bbox[2]
    for text, glyph in line.pieces:
        if not text.strip():
            break
        if glyph:
            end = glyph.bbox[2]
    return last.box[2] + end - ink[0].bbox[0] + 0.5 * line.size


def is_new_line(
    last: Line, line: Line, longest: float, limit: float, unfinished: bool = False
) -> bool:
    """Whether the author started a new line although the first word had space before.

    Space at the end of a long line says nothing if its sentence is clearly ``unfinished``.
    """
    word = last.text.split()[-1]
    if ADDRESS.fullmatch(line.text) and (
        ADDRESS.fullmatch(last.text)
        or ("@" in line.text and not (word[-1] in ":,;(" or SENTENCE.fullmatch(word)))
    ):
        return True
    if last.text.endswith(":") and line.text.endswith(":") and not line.text[0].islower():
        return True  # one label below the other
    for start in (LABEL, ASSIGNMENT):
        if start.match(last.text) and start.match(line.text):
            return True  # an entry with a label below another one, or two steps of a program
    if REMARK.match(line.text):
        return True
    if CASE.match(last.text) and CASE.match(line.text):
        return True  # the conditions beside a large brace
    if unfinished:
        return False
    needed = end_with_next_word(last, line)
    if needed + 2 * line.size < longest:
        return True
    # The space may end before the cell does, so look at the text as well
    ended = re.search(r"[.:;!?。：；！？]$", last.text) and not line.text[0].islower()
    return needed < limit and bool(ended or re.match(r"\w+ ?[=:] ", line.text))


def is_unfinished(last: Line, line: Line, lines: list[Line]) -> bool:
    """Whether a long line has nothing behind it, and its sentence goes on below."""
    if not line.text[0].islower() or re.match(r"\w+ ?[=:] ", line.text):
        return False
    behind = any(
        x.box[0] >= last.box[2] and abs(x.baseline - last.baseline) < 0.3 * last.size for x in lines
    )
    return len(last.text.split()) >= 8 and runs_on(last, line) and not behind


def is_under(shape: Shape, glyph: Glyph) -> bool:
    """Whether a thin line is where a letter would be underlined."""
    x0, top, x1, bottom = shape.bbox
    depth = (top + bottom) / 2 - glyph.origin[1]
    return x0 - 1 < (glyph.bbox[0] + glyph.bbox[2]) / 2 < x1 + 1 and 0 < depth < 0.25 * glyph.size


def find_underlines(shapes: list[Shape], lines: list[Line]) -> list[Shape]:
    """Thin bars below whole words. A bar may consist of pieces, which can end inside a word.

    Borders are longer than the words, and the bar over a name with an active-low signal
    belongs to the line below it.
    """
    thin = [
        shape
        for shape in shapes
        if shape.filled
        and shape.bbox[3] - shape.bbox[1] <= 2
        and shape.bbox[2] - shape.bbox[0] >= 2 * (shape.bbox[3] - shape.bbox[1])
    ]
    bars: list[list[Shape]] = []
    for shape in sorted(thin, key=lambda s: (round(s.bbox[1]), s.bbox[0])):
        last = bars[-1][-1].bbox if bars else (0, 0, 0, 0)
        if abs(shape.bbox[1] - last[1]) < 0.5 and -1 < shape.bbox[0] - last[2] < 1:
            bars[-1].append(shape)
        else:
            bars.append([shape])
    found = []
    for bar in bars:
        x0, x1 = bar[0].bbox[0], bar[-1].bbox[2]
        y = (bar[0].bbox[1] + bar[0].bbox[3]) / 2
        depths = [((y - line.baseline) / line.size, line) for line in lines]
        if any(0 < d < 0.25 and fits_words(line, x0, x1, 0.3) for d, line in depths) and not any(
            -1.2 < d < -0.6 and fits_words(line, x0, x1, 0.15) for d, line in depths
        ):
            found += bar
    return found


def fits_words(line: Line, x0: float, x1: float, near: float) -> bool:
    """Whether words start and end at these places. ``near`` is a multiple of the size."""
    near *= line.size
    glyphs = sorted((g for g in line.glyphs if g.text.strip()), key=lambda g: g.bbox[0])
    starts = ends = False
    for before, glyph, after in zip([None, *glyphs], glyphs, [*glyphs[1:], None], strict=False):
        first = not before or not (before.text + glyph.text).isalnum() or _apart(before, glyph)
        last = not after or not (glyph.text + after.text).isalnum() or _apart(glyph, after)
        starts |= first and abs(glyph.bbox[0] - x0) < near
        # Often the space behind the last word has a line too
        ends |= last and glyph.bbox[2] - near < x1 < glyph.bbox[2] + 3 * near
    return starts and ends


def _apart(left: Glyph, right: Glyph) -> bool:
    return right.bbox[0] - left.bbox[2] > 0.15 * left.size
