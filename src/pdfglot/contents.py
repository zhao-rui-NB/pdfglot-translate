"""Find the entries of a table of contents: a title, dots or a gap, and a page number.

Only the title is translated. The number of the chapter, the dots and the page stay.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from itertools import pairwise
from statistics import median

from .geometry import union
from .lines import MARKER, all_bold, ink_of
from .model import Box, Glyph, Leader, Line

LEADERS = re.compile(r"(?:[.·] ?){5,}|(?:… ?){3,}")
MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
# "3", "2.1", "A.1", "10." before a title, but not the day of a date
NUMBER = re.compile(
    rf"(?!\d{{1,2}} (?i:{MONTH}) \d{{4}})"
    r"(?:(?:\d+|[A-Z])(?:[.-]\d+)+\.?|\d+(?=\s)|(?:\d+|[A-Z])\.)(?=\s|(?<=\.)[A-Z][a-z])"
)
LABEL = re.compile(
    r"(?:table|figure|fig\.|section|chapter|appendix|表|圖|图) ?\w+(?:[.-]\w+)*[.:]?(?=\s|$)", re.I
)
HEADING = re.compile(r"(?:table of )?contents|list of (?:figures|tables)|目\s*[錄录次]", re.I)
FEW_DOTS = re.compile(r"(?:\s+|(?=\.))((?:\. ?)*)(\d{1,4})$")
LEAST = 5  # rows without dots; fewer could be anything with a number behind it
MOST_LINES = 4  # of one title


@dataclass(eq=False)
class Entry:
    title: list[Line]
    leader: Leader
    rest: Box  # dots and page number
    used: list[Line] = field(default_factory=list)  # the lines of the page it was made of


def find_entries(lines: list[Line]) -> list[Entry]:
    dotted = [line for line in lines if LEADERS.search(line.text)]
    others = [line for line in lines if line not in dotted]
    entries = [entry for line in dotted for entry in _with_dots(line, others)]
    entries += _with_few_dots(entries, others) if len(entries) >= LEAST else _without_dots(others)
    _measure_dots(entries)
    taken = [line for entry in entries for line in entry.used]
    free = [line for line in lines if line not in taken]
    for entry in entries:
        _add_lines_above(entry, free)
        _take_number(entry, free)
    return [entry for entry in entries if not _is_disturbed(entry, free)]


def _measure_dots(entries: list[Entry]) -> None:
    """The distance between dots. A long title may leave only one, so look at the others too."""
    steps = {}
    for entry in entries:
        starts = [dot.origin[0] for dot in entry.leader.dots]
        if len(starts) >= 3:
            steps[id(entry)] = median(b - a for a, b in pairwise(starts))
    for entry in entries:
        if entry.leader.dots and steps:
            entry.leader.step = steps.get(id(entry)) or median(steps.values())


def _part(line: Line, start: int, end: int | None = None) -> Line | None:
    """The letters from one place in the text to another."""
    pieces, at = [], 0
    for piece in line.pieces:
        if at >= start and (end is None or at < end):
            pieces.append(piece)
        at += len(piece[0])
    while pieces and not pieces[-1][0].strip():
        pieces.pop()
    while pieces and not pieces[0][0].strip():
        pieces.pop(0)
    glyphs = [glyph for _, glyph in pieces if glyph]
    if not glyphs:
        return None
    return replace(line, glyphs=glyphs, box=union(g.bbox for g in glyphs), pieces=pieces)


def _join(left: Line, right: Line) -> Line:
    """Two parts of one line with a gap between them."""
    box = union([left.box, right.box])
    pieces = [*left.pieces, (" ", None), *right.pieces]
    return replace(right, glyphs=[*left.glyphs, *right.glyphs], box=box, pieces=pieces)


def _with_dots(line: Line, others: list[Line]) -> list[Entry]:
    """Usually one entry. Two columns can be so close that they are one line."""
    found, start = [], 0
    for match in LEADERS.finditer(line.text):
        title, dots = _part(line, start, match.start()), _part(line, *match.span())
        page = re.match(r"\s*\S*", line.text[match.end() :])
        start = match.end() + page.end()
        after = _part(line, match.end(), start)
        rest = union([dots.box, after.box]) if after else dots.box
        if title:
            leader = Leader(ink_of(dots), _stop(title, ink_of(dots)))
            found.append(Entry([title], leader, rest, [line]))
        elif above := _above(line, others):  # the title fills its line, and the dots follow below
            others.remove(above)
            found.append(Entry([above], Leader([], rest[2]), rest, [line, above]))
    return found


def _above(line: Line, others: list[Line]) -> Line | None:
    for other in others:
        close = 0.5 * line.size < line.baseline - other.baseline < 2 * line.size
        if close and abs(other.box[0] - line.box[0]) < line.size:
            return other
    return None


def _stop(title: Line, dots: list[Glyph]) -> float:
    """Some dots have to be left before the page number."""
    return max(title.box[2], dots[max(len(dots) - 3, 0)].bbox[0])


def _with_few_dots(entries: list[Entry], others: list[Line]) -> list[Entry]:
    """Titles so long that there is hardly room for dots, between the other entries."""
    found = []
    for line in others:
        match = FEW_DOTS.search(line.text)
        title = match and _part(line, 0, match.start())
        if not title:
            continue
        near = [
            entry
            for entry in entries
            if abs(entry.rest[2] - line.box[2]) < 1.5
            and abs(entry.title[-1].baseline - line.baseline) < 6 * line.size
        ]
        if near and re.search(r"[A-Za-z]{2}|[\u4e00-\u9fff]", title.text):
            number, dots = _part(line, match.start(2)), _part(line, *match.span(1))
            ink = ink_of(dots) if dots else []
            leader = Leader(ink, _stop(title, ink) if ink else title.box[2])
            rest = union([number.box, *(g.bbox for g in ink)])
            found.append(Entry([title], leader, rest, [line]))
    return found


def _without_dots(lines: list[Line]) -> list[Entry]:
    """Rows with a title at the left, and page numbers that end at the same place at the right."""
    rows = []
    for line in lines:
        match = re.search(r"(?:^|\s)(\d{1,4})$", line.text)
        number = match and _part(line, match.start(1))
        if not number:
            continue
        beside = [x for x in lines if x is not line and abs(x.baseline - line.baseline) < 2]
        if match.start():
            beside.append(_part(line, 0, match.start()))
        beside.sort(key=lambda x: x.box[0])
        if len(beside) == 2 and _is_number(beside[0]):
            beside.pop(0)
        if len(beside) == 1 and beside[0].box[2] < number.box[0]:
            used = [line] if match.start() else [line, beside[0]]
            if re.search(r"[A-Za-z]{2}|[\u4e00-\u9fff]", beside[0].text):
                rows.append((beside[0], number, used))
    found = []
    while rows:
        edge = rows[0][1].box[2]
        column = [row for row in rows if abs(row[1].box[2] - edge) < 1.5]
        rows = [row for row in rows if row not in column]
        column = _rising(column)
        numbered = sum(_has_number(title, lines) for title, _, _ in column)
        named = any(HEADING.fullmatch(line.text.strip()) for line in lines)
        if len(column) >= LEAST and (named or 2 * numbered >= len(column)):
            for title, number, used in column:
                stop = max(title.box[2], number.box[0] - title.size)
                found.append(Entry([title], Leader([], stop), number.box, used))
    return found


def _rising(rows: list[tuple[Line, Line, list[Line]]]) -> list[tuple[Line, Line, list[Line]]]:
    """The longest run of rows whose page numbers never fall. Values in a table do."""
    runs: list[list] = [[]]
    for row in sorted(rows, key=lambda row: row[1].baseline):
        if runs[-1] and int(runs[-1][-1][1].text) > int(row[1].text):
            runs.append([])
        runs[-1].append(row)
    return max(runs, key=len)


def _add_lines_above(entry: Entry, free: list[Line]) -> None:
    """A long title starts in lines that have no page number."""
    while len(entry.title) < MOST_LINES:
        first = entry.title[0]
        if any(x.match(first.text) for x in (NUMBER, LABEL, MARKER)) or _before(first, free):
            return
        word = first.text.split()[0]
        needed = (first.box[2] - first.box[0]) * len(word) / len(first.text)
        for line in free:
            wide = line.box[2] + needed > line.box[0] + 0.6 * (entry.leader.stop - line.box[0])
            if (
                0.5 * first.size < first.baseline - line.baseline < 1.7 * first.size
                and abs(line.size - first.size) < 0.6
                and all_bold(line) == all_bold(first)
                and line.box[0] - 1 < first.box[0] < line.box[2]
                and wide
            ):
                entry.title.insert(0, line)
                entry.used.append(line)
                free.remove(line)
                break
        else:
            return


def _is_number(line: Line) -> bool:
    match = NUMBER.match(line.text + " ")
    return bool(match) and match.end() == len(line.text)


def _before(first: Line, free: list[Line]) -> Line | None:
    """The number of a chapter or table is a line of its own if a wide gap follows it."""
    for line in free:
        if 0 < first.box[0] - line.box[2] < 6 * first.size:
            if abs(line.baseline - first.baseline) < 1:
                if _is_number(line) or LABEL.fullmatch(line.text):
                    return line
    return None


def _has_number(title: Line, lines: list[Line]) -> bool:
    return bool(NUMBER.match(title.text) or _before(title, lines))


def _take_number(entry: Entry, free: list[Line]) -> None:
    """The number of a chapter stays, so it is not part of the title.

    A label such as "Table 3." is translated, but the text after it starts where it did.
    """
    first, leader = entry.title[0], entry.leader
    before = _before(first, free)
    if before:
        entry.used.append(before)
        free.remove(before)
        if _is_number(before):
            leader.number = before.glyphs
        else:
            leader.tab = first.box[0]
            entry.title[0] = _join(before, first)
        return
    match = NUMBER.match(first.text) or MARKER.match(first.text)
    title = match and _part(first, match.end())
    if title:
        leader.number = _part(first, 0, match.end()).glyphs
        entry.title[0] = title
    elif label := LABEL.match(first.text):
        parts = _part(first, 0, label.end()), _part(first, label.end())
        if parts[1] and parts[1].box[0] - parts[0].box[2] > 0.6 * first.size:
            leader.tab = parts[1].box[0]


def _is_disturbed(entry: Entry, free: list[Line]) -> bool:
    """Whether something else is written into the line, such as a raised 2 that was not joined."""
    last = entry.title[-1]
    row = (entry.title[0].box[0], last.box[1], max(entry.rest[0], last.box[2]), last.box[3])
    return any(
        row[0] < (x.box[0] + x.box[2]) / 2 < row[2]
        and row[1] < x.baseline <= row[3]
        and abs(x.baseline - last.baseline) > 0.5
        for x in free
    )
