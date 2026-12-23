"""What was searched for in a document, and what was found."""

from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass, field
from typing import NamedTuple

MOST = 5000  # places in the list, more help nobody
BEFORE, AFTER = 14, 80  # characters around a place


class Hit(NamedTuple):
    """One place. ``index`` counts the places on the page or, in a translation, in the block."""

    page: int
    side: str
    block: str
    index: int
    before: str
    words: str
    after: str

    @property
    def key(self) -> tuple:
        return self[:4]


def make_hit(place: tuple, text: str, start: int, end: int) -> Hit:
    def one_line(part: str) -> str:
        return re.sub(r"[\s\0]+", " ", re.sub("[\x02\ufffe]", "-", part))

    first = max(start - BEFORE, 0)
    before = one_line(text[first:start])
    if first and text[first - 1 : first + 1].isascii() and " " in before:
        before = before[before.index(" ") :]  # not half a word
    before = before.lstrip()
    return Hit(*place, before, one_line(text[start:end]), one_line(text[end : end + AFTER]))


@dataclass
class Search:
    query: str = ""
    hits: list[Hit] = field(default_factory=list)  # in the order of the document
    current: Hit | None = None
    run: int = 0  # answers to an older question are ignored
    pages: int = 0  # searched so far
    done: bool = True
    more: bool = False  # there were too many
    fresh: list[Hit] | None = None  # when it is repeated, the old list stays until the end

    def start(self, query: str) -> None:
        self.run += 1
        self.pages, self.done = 0, not query
        if query == self.query and query:
            self.fresh = []
        else:
            self.query, self.hits, self.current, self.fresh = query, [], None, None
            self.more = False

    def add(self, hits: list[Hit], pages: int, done: bool, more: bool) -> None:
        self.pages, self.done = pages, done
        if self.fresh is None:
            self.hits += hits
        else:
            self.fresh += hits
        if done:
            self.more = more
            if self.fresh is not None:
                self.hits, self.fresh = self.fresh, None
                same = (hit for hit in self.hits if self.current and hit.key == self.current.key)
                self.current = next(same, None)

    def place(self) -> int | None:
        """Where the current one is in the list."""
        if not self.current:
            return None
        return next((n for n, hit in enumerate(self.hits) if hit.key == self.current.key), None)

    def step(self, step: int, page: int) -> Hit | None:
        """The next or the previous one, at first seen from the ``page``."""
        if not self.hits:
            return None
        place = self.place()
        if place is None:
            place = bisect_left(self.hits, page, key=lambda hit: hit.page) - (step > 0)
        return self.hits[(place + step) % len(self.hits)]
