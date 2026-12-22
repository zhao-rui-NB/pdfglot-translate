"""The commands: run the processing steps in order. The command line only calls this module."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .check import compare_pages
from .document import Document, PageResult, clear_errors, save, visible_glyphs
from .font import Fonts
from .languages import LANGUAGES, Language
from .layout import TextItem
from .model import Block, Box, PageCheck, Paint, PdfglotError, UnsupportedPage
from .progress import ProgressFile, progress_path
from .reader import read_page
from .translate import Settings, Translator
from .writer import Canvas, remove

Progress = Callable[[str], None]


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
def _open(source: Path, target: Path) -> Iterator[Document]:
    if source.is_file() and target.exists():
        raise PdfglotError(f"output already exists, choose another name: {target}")
    with clear_errors(), Document(source) as document:
        yield document


def _recognise(
    document: Document, numbers: list[int], progress: Progress, language: Language
) -> list[PageResult]:
    results = []
    for result in document.recognise_all(numbers, language):
        progress(f"reading page {result.number}")
        results.append(result)
    if [result.number for result in results] != numbers:
        raise PdfglotError(f"{len(numbers) - len(results)} pages were lost while reading")
    return results


# ---------------------------------------------------------------- translate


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
    with _open(source, target) as document:
        numbers = parse_pages(pages, document.count)
        progress_file = ProgressFile(progress_path(target))
        translator = Translator(settings, fonts.has, progress_file)
        results = _recognise(document, numbers, progress, settings.source)
        blocks = [b for result in results for b in result.blocks if not b.keep]
        try:
            complete = translator.translate_blocks(
                blocks, lambda done, total: progress(f"translating {done}/{total}")
            )
        finally:
            progress_file.close()
        document.write(results, target, fonts, bilingual)
        if complete:
            progress_file.delete()
    return results


# ---------------------------------------------------------------- inspect


def _plain(red: float, green: float, blue: float) -> Paint:
    return Paint(fill=(("rg", (red, green, blue)), ("RG", (red, green, blue))))


GREEN, RED, ORANGE = _plain(0.1, 0.55, 0.2), _plain(0.8, 0.15, 0.15), _plain(0.9, 0.5, 0)
WHITE = Paint(fill=(("g", (1,)),))
MARKS = {"item": "翻譯：清單", "heading": "翻譯：標題", "cell": "翻譯：表格"}


def inspect(
    source: Path,
    target: Path,
    pages: str | None = None,
    progress: Progress = lambda text: None,
    language: Language = LANGUAGES["en"],
) -> list[PageResult]:
    """Mark on the original pages what would be translated. Does not use a model."""
    fonts = Fonts()
    with _open(source, target) as document:
        numbers = parse_pages(pages, document.count)
        results = _recognise(document, numbers, progress, language)
        for result in results:
            if result.content is not None:
                page = document.pdf.pages[result.number - 1]
                canvas = Canvas(document.pdf, page, result.content)
                for block in result.blocks:
                    _mark(canvas, block, fonts)
                canvas.finish()
        fonts.finish(document.pdf)
        save(document.pdf, target, numbers)
    return results


def _mark(canvas: Canvas, block: Block, fonts: Fonts) -> None:
    def grow(box: Box, by: float) -> Box:
        return box[0] - by, box[1] - by, box[2] + by, box[3] + by

    if block.keep:
        label, paint = f"不翻：{block.keep}", RED
    else:
        label, paint = MARKS.get(block.kind, "翻譯"), GREEN
    canvas.box(grow(block.box, 1.5), paint, line=0.7)
    width = sum(fonts.width(c, False) for c in label) * 5
    x = min(block.box[2] + 3, canvas.content.width - width - 3)
    canvas.box((x - 1, block.box[1] - 1, x + width + 1, block.box[1] + 5.5), paint)
    canvas.text(TextItem(label, x, block.box[1] + 4, 5, False, WHITE), fonts)
    for span in block.spans.values():
        if span.protected:
            for glyph in span.glyphs:
                box = glyph.bbox
                canvas.box((box[0], box[3], box[2], box[3] + 1), ORANGE)


# ---------------------------------------------------------------- roundtrip


def roundtrip(source: Path, target: Path, pages: str | None = None) -> list[PageCheck]:
    """Remove all text from the pages, write the same text back and compare the result."""
    checks = []
    with _open(source, target) as document:
        for number in parse_pages(pages, document.count):
            check = PageCheck(number)
            checks.append(check)
            plumber_page = document.plumber.pages[number - 1]
            page = document.pdf.pages[number - 1]
            try:
                content = read_page(plumber_page, page)
                glyphs = visible_glyphs(plumber_page, page, content.glyphs)
                check.glyphs = len(glyphs)
                remove(document.pdf, page, glyphs)
                canvas = Canvas(document.pdf, page, content)
                canvas.glyphs(glyphs)
                canvas.finish()
            except UnsupportedPage as error:
                check.skipped = str(error)
            plumber_page.close()
        target.parent.mkdir(parents=True, exist_ok=True)
        document.pdf.save(target)

    if compare_pages(source, target, checks) != document.count:
        raise PdfglotError("the number of pages changed")
    return checks
