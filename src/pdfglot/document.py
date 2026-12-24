"""An open PDF: recognise its pages, put translations on them and save the result."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pdfplumber
import pikepdf
import pypdfium2 as pdfium
from pikepdf import Array, Dictionary, Name
from PIL import Image, ImageChops

from .analyze import NEAR_MARGIN, analyze, in_margin, normalise
from .check import SCALE, changed_outside, is_drawn, render
from .font import Fonts
from .geometry import centre_in, rounded
from .languages import is_english
from .layout import Placed, place
from .markup import words_of
from .model import (
    Around,
    Block,
    Box,
    Glyph,
    PageContent,
    PdfglotError,
    Shape,
    Source,
    UnsupportedPage,
)
from .reader import read_page
from .workers import in_chunks, one_by_one, pack, unpack
from .writer import Canvas, draw_placed, make_bilingual, move_links, remove

NEIGHBOURS = 3  # pages before and after that are searched for running headers
MANY = 3  # pages with the same text at the same height
# These may continue at the top of many pages, and still belong to the text
TITLE = re.compile(r"(?:table|figure|fig\.|表|圖|图)#|.*\(?continued", re.I)


@dataclass
class PageResult:
    number: int
    content: PageContent | None = None  # None for a page that stays as it is
    blocks: list[Block] = field(default_factory=list)
    placed: list[tuple[Block, Placed]] = field(default_factory=list)
    skipped: str | None = None
    # Whether anything changed outside of the translated blocks
    damaged: bool = False
    # Links removed because they lead to a page that is not part of the output
    lost_links: int = 0


@contextmanager
def clear_errors() -> Iterator[None]:
    try:
        yield
    except pikepdf.PasswordError as error:
        raise PdfglotError("the file is password protected") from error
    except pikepdf.PdfError as error:
        raise PdfglotError(f"the file cannot be read as a PDF: {error}") from error


class Document:
    """The original file. Its pages are only changed for the time of writing a result."""

    def __init__(self, source: Path):
        if not source.is_file():
            raise PdfglotError(f"file not found: {source}")
        self.source = source
        with clear_errors():
            self.pdf = pikepdf.open(source)  # first, it gives clearer errors than pdfplumber
        self.plumber = pdfplumber.open(source)
        self.count = len(self.pdf.pages)
        self._neighbours = _Neighbours(self.plumber)

    def __enter__(self) -> Document:
        return self

    def __exit__(self, *error: object) -> None:
        self.close()

    def close(self) -> None:
        self.plumber.close()
        self.pdf.close()

    def is_english(self) -> bool:
        """Judged by a few pages from the whole file."""
        try:
            with pdfium.PdfDocument(self.source) as document:
                pages = sorted({round(i * (len(document) - 1) / 7) for i in range(8)})
                texts = [document[number].get_textpage().get_text_range() for number in pages]
        except pdfium.PdfiumError:
            return True  # a damaged page, which says nothing about the language
        return is_english(" ".join(texts))

    def recognise(self, number: int, with_parts: bool = False) -> PageResult:
        """Find the blocks of a page. ``with_parts`` also divides what stays as it is."""
        result = PageResult(number)
        plumber_page, page = self.plumber.pages[number - 1], self.pdf.pages[number - 1]
        try:
            content = read_page(plumber_page, page)
            glyphs = visible_glyphs(plumber_page, page, content)
            around = self._neighbours.about(number)
            result.blocks = analyze(content, glyphs, plumber_page, around, with_parts=with_parts)
            result.content = content
        except UnsupportedPage as error:
            result.skipped = str(error)
        plumber_page.close()
        return result

    def recognise_all(self, numbers: list[int], with_parts: bool = False) -> Iterator[PageResult]:
        """Recognise many pages, on several processor cores if it is worth it."""
        parts = in_chunks(_recognise_part, numbers, self.source, with_parts)
        unpacked = ((part, data and unpack(data, self.pdf)) for part, data in parts)
        return one_by_one(unpacked, lambda number: self.recognise(number, with_parts))

    def write_page(self, result: PageResult, target: Path | BytesIO, fonts: Fonts) -> None:
        """Save one translated page as a file of its own."""
        with self._borrowed(), pikepdf.new() as single:
            page = self.pdf.pages[result.number - 1]
            put_translation(self.pdf, page, result, fonts)
            fonts.finish(self.pdf)
            single.pages.append(page)
            single.save(target)

    def write(self, results: list[PageResult], target: Path, fonts: Fonts, bilingual: bool) -> None:
        """Save the pages in ``results``, and note in them what was lost or changed."""
        pdf, numbers = self.pdf, [result.number for result in results]
        with self._borrowed(), pikepdf.open(self.source) as original:
            links = {}
            for result in results:
                page = pdf.pages[result.number - 1]
                links[result.number] = [Dictionary(a) for a in page.obj.get("/Annots", [])]
                put_translation(pdf, page, result, fonts)
            fonts.finish(pdf)

            # Check before the pages are put side by side
            self._check([result for result in results if result.content is not None])
            if len(numbers) < len(pdf.pages):
                kept = {pdf.pages[n - 1].obj.objgen for n in numbers}
                for result in results:
                    annotations = pdf.pages[result.number - 1].obj.get("/Annots", [])
                    result.lost_links = sum(_leads_away(a, kept) for a in annotations)
            if bilingual:
                for number, before in links.items():
                    make_bilingual(pdf.pages[number - 1], original.pages[number - 1], before, pdf)
            save(pdf, target, numbers)
        with pikepdf.open(target) as written:
            if len(written.pages) != len(set(numbers)):
                raise PdfglotError(f"{len(set(numbers)) - len(written.pages)} pages are missing")

    def _check(self, results: list[PageResult]) -> None:
        """Note which pages changed outside of the translated blocks."""
        pages = []
        for result in results:
            boxes = [b.box for b, _ in result.placed] + [p.box for _, p in result.placed]
            boxes += [bar.bbox for b, _ in result.placed for bar in b.bars]
            corner = self.plumber.pages[result.number - 1].cropbox[:2]
            pages.append((result.number - 1, boxes, corner))
        with TemporaryDirectory() as folder:
            after = Path(folder) / "after.pdf"
            self.pdf.save(after)
            parts = in_chunks(changed_outside, pages, self.source, after)
            damaged = one_by_one(parts, lambda page: changed_outside([page], self.source, after)[0])
            for result, is_damaged in zip(results, damaged, strict=True):
                result.damaged = is_damaged

    @contextmanager
    def _borrowed(self) -> Iterator[None]:
        """Undo all changes afterwards, so that the recognised pages can be written again.

        The writer never changes an object of the file itself. It gives a page new objects.
        """
        root = _entries(self.pdf.Root)
        pages = [(page.obj, _entries(page.obj)) for page in self.pdf.pages]
        try:
            yield
        finally:
            _put_back(self.pdf.Root, root)
            if [page.obj.objgen for page in self.pdf.pages] != [obj.objgen for obj, _ in pages]:
                del self.pdf.pages[:]
                for obj, _ in pages:
                    self.pdf.pages.append(pikepdf.Page(obj))
            for obj, before in pages:
                before.pop("/Parent", None)  # belongs to the page tree
                _put_back(obj, before, "/Parent")


def _recognise_part(numbers: list[int], source: Path, with_parts: bool) -> bytes:
    """Runs in another process."""
    with Document(source) as document:
        return pack([document.recognise(number, with_parts) for number in numbers])


def _entries(obj: Any) -> dict[str, Any]:
    """Without those that refer to a missing object. They mean the same as no entry."""
    return {key: value for key, value in obj.items() if value is not None}


def _put_back(obj: Any, before: dict[str, Any], *ignored: str) -> None:
    for key in list(obj.keys()):
        if key not in before and key not in ignored:
            del obj[key]
    for key, value in before.items():
        obj[key] = value


def visible_glyphs(plumber_page: Any, page: pikepdf.Page, content: PageContent) -> list[Glyph]:
    """The glyphs that can be edited and really show up on the page.

    Text can also be covered, cut off or drawn in the colour of its background. Drawing
    it again on top would reveal it, so test on a copy what disappears without the text.
    """
    editable = [glyph for glyph in content.glyphs if glyph.editable]
    bare = _without(page, editable)
    corner = plumber_page.cropbox[:2]
    change = ImageChops.difference(_without(page, []), bare)
    drawn = {glyph for glyph in editable if is_drawn(change, glyph, SCALE, corner)}
    covered = covered_glyphs(drawn, content.shapes)
    for group in doubtful_glyphs(drawn, covered):
        # Other text has changed the picture at the same place, so draw these alone
        others = [glyph for glyph in editable if glyph not in group]
        change = ImageChops.difference(_without(page, others), bare)
        parts = {x: _middle(x) if x in covered else _down_to_baseline(x) for x in group}
        drawn -= {x for x, part in parts.items() if not is_drawn(change, part, SCALE, corner)}
    # Spaces are never drawn, so they follow the text they belong to
    used = {(glyph.source.path, glyph.source.instruction) for glyph in drawn}
    return [
        glyph
        for glyph in editable
        if glyph in drawn
        or (glyph.text.isspace() and (glyph.source.path, glyph.source.instruction) in used)
    ]


def _without(page: pikepdf.Page, glyphs: list[Glyph]) -> Image.Image:
    """The picture of a page after some glyphs have been removed."""
    with pikepdf.new() as copy:
        copy.pages.append(page)
        remove(copy, copy.pages[0], glyphs)
        data = BytesIO()
        copy.save(data)
    with pdfium.PdfDocument(data.getvalue()) as document:
        return render(document, 0)


def _middle(glyph: Glyph) -> Glyph:
    """The middle of a glyph. The end of a "g" may look out below the box that covers it."""
    x0, y0, x1, y1 = glyph.bbox
    rest = 0.25 * (y1 - y0)
    return replace(glyph, bbox=(x0, y0 + rest, x1, y1 - rest))


def _down_to_baseline(glyph: Glyph) -> Glyph:
    """A glyph with its baseline, which is far outside its box in fonts with wrong measures."""
    x0, y0, x1, y1 = glyph.bbox
    return replace(glyph, bbox=(x0, min(y0, glyph.origin[1]), x1, max(y1, glyph.origin[1])))


def _order(source: Source) -> tuple[int, ...]:
    return *source.path, source.instruction


def covered_glyphs(glyphs: set[Glyph], shapes: list[Shape]) -> set[Glyph]:
    """Glyphs that may be hidden, because an area was filled after they had been drawn."""
    return {
        glyph
        for shape in shapes
        if shape.filled
        for glyph in glyphs
        if centre_in(glyph.bbox, shape.bbox) and _order(glyph.source) < _order(shape.source)
    }


def doubtful_glyphs(glyphs: set[Glyph], covered: set[Glyph]) -> list[set[Glyph]]:
    """Covered glyphs and those that share their place with other text.

    Only one of two texts at the same place may show up, so they are in different groups.
    """
    beside: dict[tuple[int, ...], set[tuple[int, ...]]] = {}
    for one, other in overlapping([glyph for glyph in glyphs if glyph.text.strip()]):
        first, second = _order(one.source), _order(other.source)
        if first != second:
            beside.setdefault(first, set()).add(second)
            beside.setdefault(second, set()).add(first)
    groups: list[set[tuple[int, ...]]] = []
    for run in sorted({*beside, *(_order(glyph.source) for glyph in covered)}):
        free = (group for group in groups if not group & beside.get(run, set()))
        group = next(free, None)
        if group is None:
            groups.append(group := set())
        group.add(run)
    return [{glyph for glyph in glyphs if _order(glyph.source) in group} for group in groups]


def overlapping(glyphs: list[Glyph]) -> Iterator[tuple[Glyph, Glyph]]:
    """Pairs of glyphs that cover more than a little of each other."""
    glyphs = sorted(glyphs, key=lambda glyph: glyph.bbox[0])
    for number, one in enumerate(glyphs):
        x0, y0, x1, y1 = one.bbox
        for other in glyphs[number + 1 :]:
            a0, b0, a1, b1 = other.bbox
            if a0 >= x1:
                break
            height = min(y1, b1) - max(y0, b0)
            if height > 0.1 * min(y1 - y0, b1 - b0):
                if min(x1, a1) - a0 > 0.1 * min(x1 - x0, a1 - a0):
                    yield one, other


class _Neighbours:
    """What the pages around a page say about running headers and hyphens."""

    def __init__(self, plumber: Any):
        self.plumber = plumber
        self.cache: dict[int, tuple[set[str], set[tuple[str, int]], set[str], set[Box]]] = {}

    def _read(self, number: int) -> tuple[set[str], set[tuple[str, int]], set[str], set[Box]]:
        if number not in self.cache:
            page = self.plumber.pages[number - 1]
            height = float(page.height)
            margin, near = set(), set()
            for line in page.extract_text_lines(return_chars=False):
                box, text = (0, line["top"], 0, line["bottom"]), normalise(line["text"])
                if in_margin(box, height):
                    margin.add(text)
                elif in_margin(box, height, NEAR_MARGIN) and not TITLE.match(text):
                    near.add((text, round((line["top"] + line["bottom"]) / 2)))
            pictures = (*page.images, *page.curves)
            boxes = [(i["x0"], i["top"], i["x1"], i["bottom"]) for i in pictures]
            images = {rounded(box) for box in boxes}
            self.cache[number] = margin, near, words_of(page.extract_text() or ""), images
        return self.cache[number]

    def about(self, number: int) -> Around:
        first = max(1, number - NEIGHBOURS)
        last = min(len(self.plumber.pages), number + NEIGHBOURS)
        for old in [n for n in self.cache if not first <= n <= last]:
            del self.cache[old]
            self.plumber.pages[old - 1].close()  # gives back the memory
        margins, near, words, images = zip(
            *(self._read(n) for n in range(first, last + 1)), strict=True
        )
        return Around(
            margin=_on_pages(2, margins),
            running=_on_pages(MANY, near),
            vocabulary=set().union(*words),
            images=_on_pages(2, images),
        )


def _on_pages(least: int, pages: Iterable[set]) -> set:
    """What at least so many pages have."""
    count = Counter(item for page in pages for item in page)
    return {item for item, n in count.items() if n >= least}


def fit(block: Block, fonts: Fonts) -> Placed | None:
    """Find the place for the translation of a block, or note in it why there is none."""
    if not fonts.has("".join(text for text, _ in block.translation)):
        block.problem = "字型缺少譯文裡的字"
        return None
    placed = place(block, fonts)
    if placed is None:
        block.problem = "譯文放不進原本的位置"
    return placed


def put_translation(pdf: pikepdf.Pdf, page: pikepdf.Page, result: PageResult, fonts: Fonts) -> None:
    result.placed = []
    if result.content is None:
        return
    for block in result.blocks:
        if not block.keep and not block.problem:
            placed = fit(block, fonts)
            if placed:
                result.placed.append((block, placed))
    glyphs = [g for block, placed in result.placed for g in (*block.glyphs, *placed.removed)]
    boxes = {
        shape for block, _ in result.placed for span in block.spans.values() for shape in span.boxes
    }
    boxes.update(bar for block, _ in result.placed for bar in block.bars)
    remove(pdf, page, glyphs, boxes)
    canvas = Canvas(pdf, page, result.content)
    draw_placed(canvas, [placed for _, placed in result.placed], fonts)
    canvas.finish()
    move_links(pdf, page, result.content, result.placed)


def save(pdf: pikepdf.Pdf, target: Path, numbers: Iterable[int]) -> None:
    """Save the chosen pages only."""
    root, numbers = pdf.Root, set(numbers)
    # The tags describe the English text and its old order
    for key in ("/StructTreeRoot", "/MarkInfo"):
        if key in root:
            del root[key]
    if len(numbers) < len(pdf.pages):
        kept = [pdf.pages[n - 1].obj for n in sorted(numbers)]
        ids = {page.objgen for page in kept}
        for page in kept:
            if "/Annots" in page:
                page.Annots = Array([a for a in page.Annots if not _leads_away(a, ids)])
        for key in ("/Outlines", "/PageLabels", "/OpenAction", "/Dests", "/Names"):
            if key in root:
                del root[key]
        for index in reversed(range(len(pdf.pages))):
            if index + 1 not in numbers:
                del pdf.pages[index]
    target.parent.mkdir(parents=True, exist_ok=True)
    pdf.remove_unreferenced_resources()
    pdf.save(target)


def _leads_away(annotation: Any, kept: set) -> bool:
    """Whether a link goes to a page that is not part of the output."""
    action = annotation.get("/A", {})
    target = annotation.get("/Dest", action.get("/D"))
    if target is None or action.get("/S", Name.GoTo) != Name.GoTo:
        return False
    if isinstance(target, Array) and len(target) and isinstance(target[0], Dictionary):
        return target[0].objgen not in kept
    return True  # named targets are not carried over to an excerpt
