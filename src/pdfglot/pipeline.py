"""Run the processing steps in order. The command line only calls this module."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

import pdfplumber
import pikepdf
import pypdfium2 as pdfium
from pikepdf import Array, Dictionary, Name
from PIL import ImageChops

from .analyze import analyze, in_margin, normalise, rounded, words_of
from .check import SCALE, changed_outside, compare_pages, is_drawn, render
from .font import Fonts
from .languages import LANGUAGES, Language
from .layout import Placed, TextItem, place
from .model import (
    Block,
    Box,
    Glyph,
    PageCheck,
    PageContent,
    Paint,
    PdfglotError,
    UnsupportedPage,
)
from .progress import ProgressFile, progress_path
from .reader import read_page
from .translate import Settings, Translator
from .writer import Canvas, draw_placed, make_bilingual, move_links, remove

NEIGHBOURS = 3  # pages before and after that are searched for running headers
Progress = Callable[[str], None]


@dataclass
class PageResult:
    number: int
    blocks: list[Block] = field(default_factory=list)
    placed: list[tuple[Block, Placed]] = field(default_factory=list)
    skipped: str | None = None
    # Whether anything changed outside of the translated blocks
    damaged: bool = False
    # Links removed because they lead to a page that is not part of the output
    lost_links: int = 0


def parse_pages(spec: str | None, count: int) -> list[int]:
    """Turn "8-10,21" into [8, 9, 10, 21]. No value means every page."""
    if not spec:
        return list(range(1, count + 1))
    pages: set[int] = set()
    for part in spec.split(","):
        first, dash, last = part.strip().partition("-")
        if not first.isdecimal() or (dash and not last.isdecimal()):
            raise PdfglotError(f"cannot understand the page range {spec!r}, use e.g. 8-10,21")
        start, end = int(first), int(last or first)
        if not 1 <= start <= end <= count:
            raise PdfglotError(f"page range {part.strip()!r} is outside this {count}-page file")
        pages.update(range(start, end + 1))
    return sorted(pages)


@contextmanager
def open_pdf(source: Path, target: Path) -> Iterator[tuple[Any, pikepdf.Pdf]]:
    if not source.is_file():
        raise PdfglotError(f"file not found: {source}")
    if target.exists():
        raise PdfglotError(f"output already exists, choose another name: {target}")
    try:
        with pikepdf.open(source):  # gives clearer errors than pdfplumber
            pass
        with pdfplumber.open(source) as plumber, pikepdf.open(source) as pdf:
            yield plumber, pdf
    except pikepdf.PasswordError as error:
        raise PdfglotError("the file is password protected") from error
    except pikepdf.PdfError as error:
        raise PdfglotError(f"the file cannot be read as a PDF: {error}") from error


def visible_glyphs(plumber_page: Any, page: pikepdf.Page, glyphs: list[Glyph]) -> list[Glyph]:
    """The glyphs that can be edited and really show up on the page.

    Text can also be covered, cut off or drawn in the colour of its background. Drawing
    it again on top would reveal it, so test on a copy what disappears without the text.
    """
    editable = [glyph for glyph in glyphs if glyph.editable]
    images = []
    with pikepdf.new() as copy:
        copy.pages.append(page)
        for gone in ([], editable):
            remove(copy, copy.pages[0], gone)
            data = BytesIO()
            copy.save(data)
            with pdfium.PdfDocument(data.getvalue()) as document:
                images.append(render(document, 0))
    change = ImageChops.difference(*images)
    corner = plumber_page.cropbox[:2]
    drawn = {glyph for glyph in editable if is_drawn(change, glyph, SCALE, corner)}
    # Spaces are never drawn, so they follow the text they belong to
    used = {(glyph.source.path, glyph.source.instruction) for glyph in drawn}
    return [
        glyph
        for glyph in editable
        if glyph in drawn
        or (glyph.text.isspace() and (glyph.source.path, glyph.source.instruction) in used)
    ]


def roundtrip(source: Path, target: Path, pages: str | None = None) -> list[PageCheck]:
    """Remove all text from the pages, write the same text back and compare the result."""
    checks = []
    with open_pdf(source, target) as (plumber, pdf):
        count = len(pdf.pages)
        for number in parse_pages(pages, count):
            check = PageCheck(number)
            checks.append(check)
            plumber_page, page = plumber.pages[number - 1], pdf.pages[number - 1]
            try:
                content = read_page(plumber_page, page)
                glyphs = visible_glyphs(plumber_page, page, content.glyphs)
                check.glyphs = len(glyphs)
                remove(pdf, page, glyphs)
                canvas = Canvas(pdf, page, content)
                canvas.glyphs(glyphs)
                canvas.finish()
            except UnsupportedPage as error:
                check.skipped = str(error)
            plumber_page.close()
        target.parent.mkdir(parents=True, exist_ok=True)
        pdf.save(target)

    if compare_pages(source, target, checks) != count:
        raise PdfglotError("the number of pages changed")
    return checks


class _Neighbours:
    """What the pages around a page say about running headers and hyphens."""

    def __init__(self, plumber: Any):
        self.plumber = plumber
        self.cache: dict[int, tuple[set[str], set[str], set[Box]]] = {}

    def _read(self, number: int) -> tuple[set[str], set[str], set[Box]]:
        if number not in self.cache:
            page = self.plumber.pages[number - 1]
            height = float(page.height)
            margin = {
                normalise(line["text"])
                for line in page.extract_text_lines(return_chars=False)
                if in_margin((0, line["top"], 0, line["bottom"]), height)
            }
            pictures = (*page.images, *page.curves)
            boxes = [(i["x0"], i["top"], i["x1"], i["bottom"]) for i in pictures]
            images = {rounded(box) for box in boxes}
            self.cache[number] = margin, words_of(page.extract_text() or ""), images
        return self.cache[number]

    def about(self, number: int) -> tuple[set[str], set[str], set[Box]]:
        first = max(1, number - NEIGHBOURS)
        last = min(len(self.plumber.pages), number + NEIGHBOURS)
        for old in [n for n in self.cache if n < first]:
            del self.cache[old]
        found = [self._read(n) for n in range(first, last + 1)]
        texts = Counter(text for margin, _, _ in found for text in margin)
        images = Counter(box for _, _, boxes in found for box in boxes)
        return (
            {text for text, n in texts.items() if n > 1},
            set().union(*(words for _, words, _ in found)),
            {box for box, n in images.items() if n > 1},
        )


def _recognise(
    plumber: Any, pdf: pikepdf.Pdf, numbers: list[int], progress: Progress, language: Language
) -> list[tuple[PageResult, PageContent | None]]:
    neighbours = _Neighbours(plumber)
    found: list[tuple[PageResult, PageContent | None]] = []
    for number in numbers:
        progress(f"reading page {number}")
        result, content = PageResult(number), None
        plumber_page, page = plumber.pages[number - 1], pdf.pages[number - 1]
        try:
            content = read_page(plumber_page, page)
            glyphs = visible_glyphs(plumber_page, page, content.glyphs)
            repeated, vocabulary, images = neighbours.about(number)
            result.blocks = analyze(
                content, glyphs, plumber_page, repeated, vocabulary, language, images
            )
        except UnsupportedPage as error:
            result.skipped = str(error)
        plumber_page.close()
        found.append((result, content))
    return found


def _plain(red: float, green: float, blue: float) -> Paint:
    fill = ("rg", (red, green, blue)), ("RG", (red, green, blue))
    return Paint(fill=fill)


GREEN, RED, ORANGE = _plain(0.1, 0.55, 0.2), _plain(0.8, 0.15, 0.15), _plain(0.9, 0.5, 0)


def inspect(
    source: Path,
    target: Path,
    pages: str | None = None,
    progress: Progress = lambda text: None,
    language: Language = LANGUAGES["en"],
) -> list[PageResult]:
    """Mark on the original pages what would be translated. Does not use a model."""
    with open_pdf(source, target) as (plumber, pdf):
        fonts = Fonts()
        numbers = parse_pages(pages, len(pdf.pages))
        found = _recognise(plumber, pdf, numbers, progress, language)
        for result, content in found:
            if content is None:
                continue
            canvas = Canvas(pdf, pdf.pages[result.number - 1], content)
            for block in result.blocks:
                _mark(canvas, block, fonts)
            canvas.finish()
        fonts.finish(pdf)
        _save(pdf, target, numbers)
    return [result for result, _ in found]


def _mark(canvas: Canvas, block: Block, fonts: Fonts) -> None:
    def grow(box: Box, by: float) -> Box:
        return box[0] - by, box[1] - by, box[2] + by, box[3] + by

    if block.keep:
        label, paint = f"不翻：{block.keep}", RED
    else:
        label, paint = (
            {"item": "翻譯：清單", "heading": "翻譯：標題", "cell": "翻譯：表格"}.get(
                block.kind, "翻譯"
            ),
            GREEN,
        )
    canvas.box(grow(block.box, 1.5), paint, line=0.7)
    width = sum(fonts.width(c, False) for c in label) * 5
    x = min(block.box[2] + 3, canvas.content.width - width - 3)
    canvas.box((x - 1, block.box[1] - 1, x + width + 1, block.box[1] + 5.5), paint)
    white = Paint(fill=(("g", (1,)),))
    canvas.text(TextItem(label, x, block.box[1] + 4, 5, False, white), fonts)
    for span in block.spans.values():
        if span.protected:
            for glyph in span.glyphs:
                box = glyph.bbox
                canvas.box((box[0], box[3], box[2], box[3] + 1), ORANGE)


def translate(
    source: Path,
    target: Path,
    pages: str | None = None,
    settings: Settings | None = None,
    bilingual: bool = True,
    progress: Progress = lambda text: None,
) -> list[PageResult]:
    """Translate the running text. ``target`` contains only the chosen pages."""
    settings = settings or Settings()
    fonts = Fonts(settings.target.fonts)
    with open_pdf(source, target) as (plumber, pdf), pikepdf.open(source) as original:
        numbers = parse_pages(pages, len(pdf.pages))
        progress_file = ProgressFile(progress_path(target))
        translator = Translator(settings, fonts.has, progress_file)
        found = _recognise(plumber, pdf, numbers, progress, settings.source)
        blocks = [b for result, _ in found for b in result.blocks if not b.keep]
        try:
            complete = translator.translate_blocks(
                blocks, lambda done, total: progress(f"translating {done}/{total}")
            )
        finally:
            progress_file.close()

        links = {}
        for result, content in found:
            if content is None:
                continue
            page = pdf.pages[result.number - 1]
            links[result.number] = [Dictionary(a) for a in page.obj.get("/Annots", [])]
            _write_page(pdf, page, content, result, fonts)
        fonts.finish(pdf)

        # Check before the pages are put side by side
        single = BytesIO()
        pdf.save(single)
        for result, content in found:
            if content is not None:
                result.damaged = changed_outside(
                    source,
                    single.getvalue(),
                    result.number - 1,
                    [b.box for b, _ in result.placed] + [p.box for _, p in result.placed],
                    plumber.pages[result.number - 1].cropbox[:2],
                )
        if len(numbers) < len(pdf.pages):
            kept = {pdf.pages[n - 1].obj.objgen for n in numbers}
            for result, _ in found:
                annotations = pdf.pages[result.number - 1].obj.get("/Annots", [])
                result.lost_links = sum(_leads_away(a, kept) for a in annotations)
        if bilingual:
            for number in numbers:
                page = pdf.pages[number - 1]
                before = links.get(number, list(page.obj.get("/Annots", [])))
                make_bilingual(page, original.pages[number - 1], before, pdf)
        _save(pdf, target, numbers)
        if complete:
            progress_file.delete()
    return [result for result, _ in found]


def _write_page(
    pdf: pikepdf.Pdf, page: pikepdf.Page, content: PageContent, result: PageResult, fonts: Fonts
) -> None:
    for block in result.blocks:
        if block.keep or block.problem:
            continue
        text = "".join(t for t, _ in block.translation)
        if not fonts.has(text):
            block.problem = "字型缺少譯文裡的字"
            continue
        placed = place(block, fonts)
        if placed is None:
            block.problem = "譯文放不進原本的位置"
            continue
        result.placed.append((block, placed))
    glyphs = [g for block, _ in result.placed for g in block.glyphs]
    boxes = {
        shape for block, _ in result.placed for span in block.spans.values() for shape in span.boxes
    }
    remove(pdf, page, glyphs, boxes)
    canvas = Canvas(pdf, page, content)
    draw_placed(canvas, [placed for _, placed in result.placed], fonts)
    canvas.finish()
    move_links(pdf, page, content, result.placed)


def _save(pdf: pikepdf.Pdf, target: Path, numbers: list[int]) -> None:
    """Save the chosen pages only."""
    root = pdf.Root
    # The tags describe the English text and its old order
    for key in ("/StructTreeRoot", "/MarkInfo"):
        if key in root:
            del root[key]
    if len(numbers) < len(pdf.pages):
        kept = [pdf.pages[n - 1].obj for n in numbers]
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
