"""Work on one PDF page by page, with changes by hand. The desktop app is built on this.

All calls must come from one thread. Only ``ask`` and ``choices`` may run in another one,
because they do not touch the PDF.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import asdict, dataclass, field, replace
from io import BytesIO
from pathlib import Path
from typing import Any

from . import __version__
from .answers import TAG, find_problem
from .document import Document, PageResult, clear_errors, fit
from .font import Fonts
from .languages import LANGUAGES
from .layout import Placed
from .model import Block, Box, PdfglotError
from .translate import Settings, Translator, split_spans

NOT_YET = "還沒翻譯"
# Files that a session writes: the work, half of it, and what could not be read
WORK = re.compile(r"[0-9a-f]{20}\.[\w-]+\.[\w-]+\.(json|new|damaged\.json)")
KEPT_PAGES = 30  # recognised pages in memory, each takes a few MB


@dataclass
class Entry:
    """What is known about one block, and what the person wants. This is what gets saved."""

    source: str
    text: str | None = None  # from the model, with tags
    own: str | None = None  # typed or chosen by the person, with tags
    original: bool = False  # the person wants to keep the original text
    use: bool = False  # the person wants a translation although the rules keep the text
    problem: str | None = None
    unanswered: bool = False  # the server did not answer, so it is tried again
    names: dict[str, str] = field(default_factory=dict)  # what the tags like <x1/> stand for

    @property
    def shown(self) -> str | None:
        """The translation on the page, or None for the original text."""
        return None if self.original else self.own or self.text

    @property
    def changed(self) -> bool:
        return self.own is not None or self.original or self.use


@dataclass(frozen=True)
class BlockView:
    """A block as the app shows it. ``state`` is one of translated, changed, original,
    failed, waiting and kept."""

    id: str
    page: int
    kind: str
    state: str
    box: Box
    placed: Box | None
    source: str
    text: str
    reason: str
    can_translate: bool
    is_part: bool


@dataclass(frozen=True)
class Review:
    """A block that a person may want to look at."""

    page: int
    id: str
    state: str  # failed, changed or lost
    source: str
    reason: str


@dataclass
class _Page:
    result: PageResult  # with all blocks; those to write are chosen for each writing
    blocks: dict[str, Block]
    parts: set[str]
    placed: dict[str, Placed] = field(default_factory=dict)


def saved_work(folder: Path) -> list[Path]:
    """All files with work in the folder. Other files there are none of our business."""
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.iterdir() if WORK.fullmatch(path.name))


def clear_work(folder: Path, keep: Iterable[Path] = ()) -> tuple[int, int]:
    """Delete saved work, but not that of open documents. Return how many went and stayed."""
    open_ones = {path.stem for path in keep}
    gone = stayed = 0
    for path in saved_work(folder):
        if path.stem in open_ones:
            continue
        try:
            path.unlink()
            gone += 1
        except OSError:
            stayed += 1
    return gone, stayed


class Session:
    def __init__(self, source: Path, folder: Path, settings: Settings):
        """Open a PDF, with the work from last time if ``folder`` has any."""
        with clear_errors():
            self.document = Document(source)
        self.settings = settings
        self.fonts = Fonts(settings.target.fonts)
        self.paused = False
        self.pages: dict[int, _Page] = {}
        self.entries: dict[int, dict[str, Entry]] = {}
        self.finished: set[int] = set()
        self.active: dict[int, tuple[int, int]] = {}  # pages in work: blocks done, all blocks
        self.lost: dict[int, dict[str, Entry]] = {}  # work whose block is not there any more
        self._texts: dict[tuple[str, str], str] = {}
        with source.open("rb") as file:
            self.digest = hashlib.file_digest(file, "sha256").hexdigest()
        name = f"{self.digest[:20]}.{settings.source.code}.{settings.target.code}.json"
        self.path = folder / name
        self._load()

    @property
    def source(self) -> Path:
        return self.document.source

    @property
    def count(self) -> int:
        return self.document.count

    def frames(self) -> list[Box]:
        """The visible part of each page, in the coordinates of the blocks."""
        return [tuple(map(float, page.cropbox)) for page in self.document.plumber.pages]

    def close(self) -> None:
        self.document.close()

    # ------------------------------------------------------------ saved work

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            pages = {
                int(number): {name: Entry(**entry) for name, entry in entries.items()}
                for number, entries in data["pages"].items()
            }
            lost = {
                int(number): {name: Entry(**entry) for name, entry in entries.items()}
                for number, entries in data["lost"].items()
            }
            finished = {int(number) for number in data["finished"]}
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            # Do not overwrite it: somebody may be able to rescue the work
            aside = self.path.with_suffix(".damaged.json")
            os.replace(self.path, aside)
            raise PdfglotError(f"上次的進度讀不出來，已改名保留在 {aside}") from error
        self.entries, self.lost, self.finished = pages, lost, finished

    def save(self) -> None:
        """Write to a second file first, so that a crash never leaves half a file."""
        data = {
            "version": __version__,
            "source": str(self.source),
            "finished": sorted(self.finished),
            "pages": _as_data(self.entries),
            "lost": _as_data(self.lost),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".new")
        with new.open("w", encoding="utf-8", newline="\n") as file:
            json.dump(data, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(new, self.path)

    # ------------------------------------------------------------ pages and blocks

    def page(self, number: int) -> _Page:
        """Recognise a page and find the saved work of its blocks."""
        if number in self.pages:
            self.pages[number] = self.pages.pop(number)  # now the newest
            self._make_room()
            return self.pages[number]
        with clear_errors():
            result = self.document.recognise(number, self.settings.source, with_parts=True)
        return self._add(result)

    def _add(self, result: PageResult) -> _Page:
        number = result.number
        blocks: dict[str, Block] = {}
        parts: set[str] = set()
        seen: Counter[str] = Counter()
        for whole in result.blocks:
            for block in (whole, *whole.parts):
                name = _name(block, seen)
                blocks[name] = block
                if block is not whole:
                    parts.add(name)
        page = _Page(result, blocks, parts)
        saved = self.entries.get(number, {})
        entries = {}
        for name, block in blocks.items():
            entry = saved.pop(name, None)
            if entry or block.can_translate:
                entries[name] = entry or Entry(block.source)
                entries[name].names = {
                    tag: span.text for tag, span in block.spans.items() if span.protected
                }
        for name, entry in saved.items():
            if entry.changed:  # never put old work on another block
                self.lost.setdefault(number, {})[name] = entry
        self.entries[number] = entries
        self.pages[number] = page
        self._make_room()
        return page

    def _make_room(self) -> None:
        """Forget the oldest recognised pages. Their entries stay."""
        *old, _ = self.pages
        for number in [n for n in old if n not in self.active][: 1 - KEPT_PAGES or None]:
            del self.pages[number]

    def _wanted(self, number: int, name: str) -> bool:
        """Whether the block should have a translation."""
        page, entry = self.page(number), self.entries[number].get(name)
        block = page.blocks[name]
        if entry is None or entry.original or not block.can_translate:
            return False
        return entry.use or not block.keep

    def views(self, number: int) -> list[BlockView]:
        page = self.page(number)
        return [self.view(number, name) for name in page.blocks]

    def view(self, number: int, name: str) -> BlockView:
        page = self.page(number)
        block, entry = page.blocks[name], self.entries[number].get(name)
        state, reason = "kept", str(block.keep or "")
        text = plain(entry.own or entry.text or "", block) if entry else ""
        if page.result.skipped:
            reason = page.result.skipped
        if entry and entry.original:
            state, reason = "original", "你選擇保留原文"
        elif entry and self._wanted(number, name):
            reason = entry.problem or ""
            if entry.shown is None:
                state = "failed" if entry.problem else "waiting"
            else:
                state = "changed" if entry.own or entry.use else "translated"
        placed = page.placed.get(name)
        return BlockView(
            id=name,
            page=number,
            kind=block.kind,
            state=state,
            box=block.box,
            placed=placed.box if placed else None,
            source=plain(block.source, block) if block.source else _raw(block),
            text=text,
            reason=reason,
            can_translate=block.can_translate,
            is_part=name in page.parts,
        )

    def reviews(self) -> list[Review]:
        """What needs a look, also on pages that were not opened again yet."""
        found = []
        for number in sorted({*self.entries, *self.lost}):
            for name, entry in self.entries.get(number, {}).items():
                source = without_marks(entry.source)
                if entry.problem and entry.shown is None and not entry.original:
                    found.append(Review(number, name, "failed", source, entry.problem))
                elif entry.changed:
                    reason = "保留原文" if entry.original else entry.problem or "你改過"
                    found.append(Review(number, name, "changed", source, reason))
            for name, entry in self.lost.get(number, {}).items():
                source = without_marks(entry.source)
                found.append(Review(number, name, "lost", source, "找不到原本的段落，沒有套用"))
        return found

    def translations(self) -> dict[int, list[tuple[str, str]]]:
        """Name and text of all blocks with a translation, also on pages not opened again yet."""
        return {
            number: [
                (name, _readable(entry.shown, entry.names))
                for name, entry in entries.items()
                if entry.shown is not None
            ]
            for number, entries in self.entries.items()
        }

    # ------------------------------------------------------------ translate

    def translate(self, numbers: Iterable[int]) -> Iterator[int | None]:
        """Translate pages and yield the number of each finished one, None now and then.

        Set ``paused`` to stop after the requests that are already on their way.
        """
        self.paused = False
        translator = Translator(self.settings, self.fonts.has)
        waiting: dict[tuple[str, str], list[tuple[int, str]]] = {}
        ready: list[int] = []
        self.active = {}

        def done(number: int) -> None:
            count, total = self.active[number]
            self.active[number] = count + 1, total
            if count + 1 == total:
                ready.append(number)

        def sources() -> Iterator[tuple[str, str]]:
            for number in numbers:
                if self.paused:
                    return
                page = self.page(number)
                needed = [name for name in page.blocks if self._needs_model(number, name)]
                self.active[number] = 0, len(needed)
                if not needed:
                    ready.append(number)
                for name in needed:
                    if self.paused:
                        return
                    block = page.blocks[name]
                    source = block.source, block.context
                    if source in self._texts:
                        self.accept(number, name, self._texts[source], None)
                        done(number)
                        continue
                    same = waiting.setdefault(source, [])
                    same.append((number, name))
                    if len(same) == 1:
                        yield source

        def finish() -> Iterator[int]:
            while ready:
                number = ready.pop(0)
                self.finished.add(number)
                del self.active[number]
                yield number

        with closing(translator.answers(sources())) as answers:
            for answer in answers:
                if answer:
                    if answer.text is not None:
                        self._texts[answer.source] = answer.text
                    for number, name in waiting.pop(answer.source, []):
                        self.accept(number, name, answer.text, answer.problem, answer.answered)
                        done(number)
                yield from finish()
                if answer is None:
                    yield None
        yield from finish()
        self.active = {}

    def _needs_model(self, number: int, name: str) -> bool:
        entry = self.entries[number].get(name)
        if entry is None or not self._wanted(number, name) or entry.shown is not None:
            return False
        return entry.problem is None or entry.unanswered

    def accept(
        self, number: int, name: str, text: str | None, problem: str | None, answered: bool = True
    ) -> None:
        """Take over an answer of the model."""
        entry = self.entries[number][name]
        entry.text, entry.problem, entry.unanswered = text, problem, not answered
        if text is not None:
            entry.problem = self._misfit(number, name, text)
            if entry.problem:
                entry.text = None

    def _misfit(self, number: int, name: str, text: str) -> str | None:
        """Why a text cannot be put on the page, or None."""
        block = replace(self.page(number).blocks[name], problem=None)
        block.translation = split_spans(text, block)
        fit(block, self.fonts)
        return block.problem

    def forget(self, numbers: Iterable[int]) -> None:
        """Drop the translations of the model. What the person did stays."""
        for number in numbers:
            self.finished.discard(number)
            for entry in self.entries.get(number, {}).values():
                entry.text, entry.problem, entry.unanswered = None, None, False
        self._texts.clear()

    # ------------------------------------------------------------ changes by hand

    def set_text(self, number: int, name: str, text: str) -> str | None:
        """Use the text a person typed. Return a warning, or raise if it cannot be used.

        An empty text keeps the original.
        """
        entry, block = self._entry(number, name)
        text = " ".join(text.split())
        if not text:
            self.keep_original(number, name)
            return None
        tagged = with_tags(text, entry.own or entry.text, block)
        problem = self._misfit(number, name, tagged)
        if problem:
            raise PdfglotError(f"{problem}，所以還沒套用")
        entry.own = tagged if tagged != entry.text else None
        entry.original, entry.problem = False, None
        entry.use = entry.use or bool(block.keep)
        return self._warning(tagged, block) if entry.own else None

    def _warning(self, tagged: str, block: Block) -> str | None:
        """What may be wrong with a typed text. The person decides."""
        gone = [
            span.text
            for name, span in block.spans.items()
            if span.protected and f"<{name}/>" not in tagged
        ]
        if gone:
            return f"譯文少了 {'、'.join(gone)}"
        source, text = plain(block.source, block), plain(tagged, block)
        return find_problem(source, text, self.settings.target)

    def use_translation(self, number: int, name: str) -> bool:
        """Show the translation. Return whether the model has to be asked for one."""
        entry, block = self._entry(number, name)
        entry.original, entry.use = False, entry.use or bool(block.keep)
        if entry.shown is None:
            entry.problem = None
        return entry.shown is None

    def keep_original(self, number: int, name: str) -> None:
        entry, block = self._entry(number, name)
        entry.use = False
        entry.original = not block.keep

    def restore(self, number: int, name: str) -> None:
        """Undo everything a person did to the block."""
        entry, _ = self._entry(number, name)
        entry.own, entry.original, entry.use = None, False, False

    def question(self, number: int, name: str) -> tuple[str, str]:
        """The text and context for ``ask`` and ``choices``, which may run in another thread."""
        _, block = self._entry(number, name)
        return block.source, block.context

    def ask(self, question: tuple[str, str]) -> tuple[str | None, str | None]:
        """One translation, or None and the reason. Pass both to ``accept``."""
        return Translator(self.settings, self.fonts.has).translate(*question)

    def choices(self, question: tuple[str, str]) -> list[str]:
        """Ask the model in several ways. Pass one of the answers to ``choose``."""
        return Translator(self.settings, self.fonts.has).choices(*question)

    def readable(self, number: int, name: str, text: str) -> str:
        return plain(text, self.page(number).blocks[name])

    def choose(self, number: int, name: str, text: str) -> None:
        """Use one of the ``choices``."""
        entry, block = self._entry(number, name)
        problem = self._misfit(number, name, text)
        if problem:
            raise PdfglotError(f"{problem}，所以還沒套用")
        if entry.text is None:
            entry.text = text
        entry.own = text if text != entry.text else None
        entry.original, entry.problem = False, None
        entry.use = entry.use or bool(block.keep)

    def _entry(self, number: int, name: str) -> tuple[Entry, Block]:
        block = self.page(number).blocks[name]
        if not block.can_translate:
            raise PdfglotError("這段文字不能翻譯")
        return self.entries[number][name], block

    # ------------------------------------------------------------ results

    def _prepare(self, number: int) -> PageResult:
        """The page with exactly the blocks that have a translation now."""
        page = self.page(number)
        page.placed = {}
        chosen = []
        for name, block in page.blocks.items():
            entry = self.entries[number].get(name)
            if entry and self._wanted(number, name):
                block = replace(block, keep=None, problem=None)
                if entry.shown is None:
                    block.problem = entry.problem or NOT_YET
                else:
                    block.translation = split_spans(entry.shown, block)
                    placed = fit(block, self.fonts)
                    if placed:
                        page.placed[name] = placed
            elif name in page.parts:
                continue  # already in the block it is a part of
            elif entry and entry.original:
                block = replace(block, problem="保留原文")
            chosen.append(block)
        return replace(page.result, blocks=chosen, placed=[])

    def write_page(self, number: int, target: Path | BytesIO) -> None:
        """Save one page as it looks now, to show it."""
        result = self._prepare(number)
        self.fonts.reset()
        self.document.write_page(result, target, self.fonts)

    def export(
        self, target: Path, numbers: list[int], bilingual: bool = True
    ) -> Iterator[tuple[int, int] | list[PageResult]]:
        """Write the PDF. Yields how many pages of how many are ready, and at last the results."""
        if target.exists() and target.samefile(self.source):
            raise PdfglotError("不能覆蓋原本的 PDF，請換一個檔名")
        # A page without a translation is copied as it is, without recognising it
        translated = [
            number
            for number in numbers
            if any(entry.shown is not None for entry in self.entries.get(number, {}).values())
        ]
        prepared = {n: self._prepare(n) for n in translated if n in self.pages}
        others = [number for number in translated if number not in prepared]
        with clear_errors():
            for result in self.document.recognise_all(others, self.settings.source, True):
                self._add(result)
                prepared[result.number] = self._prepare(result.number)
                yield len(prepared), len(translated)
        results = [prepared.get(number) or PageResult(number) for number in numbers]
        self.fonts.reset()
        new = target.with_name(target.name + ".new")
        try:
            with clear_errors():
                self.document.write(results, new, self.fonts, bilingual)
            os.replace(new, target)
        finally:
            new.unlink(missing_ok=True)
        yield results


# ---------------------------------------------------------------- texts


def _as_data(pages: dict[int, dict[str, Entry]]) -> dict[int, dict[str, Any]]:
    """Leave out blocks nothing happened to. The next time they are found again."""
    data = {}
    for number, entries in pages.items():
        known = {
            name: asdict(entry)
            for name, entry in entries.items()
            if entry.text is not None or entry.problem or entry.changed
        }
        if known:
            data[number] = known
    return data


def _raw(block: Block) -> str:
    return "\n".join(line.text for line in block.lines)


def _name(block: Block, seen: Counter[str]) -> str:
    """The same for the same text at the same place, whatever else is on the page."""
    box = [round(v) for v in block.box]
    text = json.dumps([block.kind, block.source or _raw(block), box])
    name = hashlib.sha256(text.encode()).hexdigest()[:12]
    seen[name] += 1
    return name if seen[name] == 1 else f"{name}-{seen[name]}"


def without_marks(source: str) -> str:
    return " ".join(TAG.sub(" … ", re.sub(r"</?b\d+>", "", source)).split())


def plain(text: str, block: Block) -> str:
    """A text with tags as a person reads it."""
    return _readable(text, {tag: span.text for tag, span in block.spans.items()})


def _readable(text: str, names: dict[str, str]) -> str:
    text = re.sub(r"<(x\d+)/>", lambda match: names.get(match[1], "…"), text)
    return re.sub(r"</?b\d+>", "", text)


def with_tags(text: str, before: str | None, block: Block) -> str:
    """Give a typed text the styles again: words that were special before still are."""
    phrases = []  # (tag, text) in the order they appear
    for match in re.finditer(r"<(x\d+)/>|<(b\d+)>(.*?)</\2>", before or block.source):
        if match[1]:
            phrases.append((match[1], block.spans[match[1]].text))
        else:
            phrases.append((match[2], match[3]))
    taken: list[tuple[int, int, str]] = []
    position = 0
    for tag, phrase in phrases:
        for start in (position, 0):  # mostly the order stays the same
            match = _find(phrase, text, start, taken)
            if match:
                break
        if match:
            taken.append((*match, tag))
            position = match[1]
    out, position = [], 0
    for start, end, tag in sorted(taken):
        inner = text[start:end]
        out += [text[position:start], f"<{tag}/>" if tag[0] == "x" else f"<{tag}>{inner}</{tag}>"]
        position = end
    return "".join([*out, text[position:]])


def _find(
    phrase: str, text: str, start: int, taken: list[tuple[int, int, str]]
) -> tuple[int, int] | None:
    if not phrase:
        return None
    pattern = re.escape(phrase)
    if re.match(r"[A-Za-z0-9_]", phrase):
        pattern = r"(?<![A-Za-z0-9_])" + pattern
    if re.search(r"[A-Za-z0-9_]$", phrase):
        pattern += r"(?![A-Za-z0-9_])"
    for match in re.compile(pattern).finditer(text, start):
        if all(match.end() <= a or match.start() >= b for a, b, _ in taken):
            return match.span()
    return None


def settings_for(source: str, target: str, **others: Any) -> Settings:
    return Settings(source=LANGUAGES[source], target=LANGUAGES[target], **others)
