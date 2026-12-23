"""A second process that works on the PDF, so that the window never has to wait.

Commands and events are tuples: a name and its values. A command ``x`` is done by the method
``do_x``. Everything about a document happens in ``pdfglot.session``.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from io import BytesIO
from multiprocessing.connection import Connection
from pathlib import Path
from queue import Empty, SimpleQueue

import pypdfium2 as pdfium

from pdfglot.client import Client
from pdfglot.model import PdfglotError
from pdfglot.session import Session, clear_work
from pdfglot.translate import Settings, Translator

from . import lmstudio
from .find import Pattern, text_of
from .messages import in_chinese
from .search import MOST, Hit, make_hit

SAVE_EVERY = 3.0  # seconds, while the model translates
SLICE = 0.1  # seconds of searching before something else gets its turn
WITHOUT_DOCUMENT = ("open", "models", "download", "try", "clear")
SAMPLE = "The supply voltage must not exceed 3.6 V."


def serve(connection: Connection, folder: Path) -> None:
    try:
        Core(connection, folder).run()
    except (EOFError, BrokenPipeError, KeyboardInterrupt):
        pass  # the window is gone


class Core:
    def __init__(self, connection: Connection, folder: Path):
        self.connection, self.folder = connection, folder
        self.session: Session | None = None
        self.work: Iterator | None = None  # the translation, if one is running
        self.finding: Iterator | None = None  # a search
        self.reader: pdfium.PdfDocument | None = None  # to search in
        self.texts: dict[int, str] = {}  # of the original pages
        self.commands: SimpleQueue = SimpleQueue()
        self.saved_at = 0.0
        self._sending = threading.Lock()
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        try:
            while True:
                self.commands.put(self.connection.recv())
        except (EOFError, OSError):
            self.commands.put(("quit",))

    def send(self, name: str, *values: object) -> None:
        with self._sending:
            self.connection.send((name, *values))

    def run(self) -> None:
        while True:
            try:
                busy = self.work or self.finding
                command = self.commands.get_nowait() if busy else self.commands.get()
            except Empty:
                if self.finding:
                    self._continue_finding()
                if self.work:
                    self._continue_work()
                continue
            name, *values = command
            if name == "quit":
                break
            if not self.session and name not in WITHOUT_DOCUMENT:
                continue  # the document has been closed in the meantime
            try:
                getattr(self, f"do_{name}")(*values)
            except (PdfglotError, OSError) as error:
                self.send("error", name, in_chinese(str(error)))
        self.do_close()

    # ------------------------------------------------------------ document

    def do_open(self, path: Path, settings: Settings) -> None:
        self.do_close()
        self.session = Session(path, self.folder, settings)
        session = self.session
        self.send("opened", path, session.path, session.frames(), set(session.finished),
                  session.document.is_english())
        self._report()

    def do_close(self) -> None:
        if self.session:
            self._stop_work()
            self.finding, self.texts = None, {}
            if self.reader:
                self.reader.close()
                self.reader = None
            self.session.save()
            self.session.close()
            self.session = None

    def do_clear(self, keep: set[Path]) -> None:
        """Delete saved work. It is done here so that a document just closed is saved before."""
        self.send("cleared", *clear_work(self.folder, keep))

    def do_settings(self, settings: Settings) -> None:
        self.session.settings = settings

    def do_view(self, number: int) -> None:
        views = self.session.views(number)
        data = None
        if any(view.state in ("translated", "changed") for view in views):
            file = BytesIO()
            self.session.write_page(number, file)
            data, views = file.getvalue(), self.session.views(number)  # now with their places
        self.send("page", number, data, [self._chinese(view) for view in views])

    @staticmethod
    def _chinese(view):
        return replace(view, reason=in_chinese(view.reason))

    # ------------------------------------------------------------ search

    def do_search(self, run: int, query: str) -> None:
        self.finding = self._find(run, query) if query else None

    def _continue_finding(self) -> None:
        try:
            next(self.finding)
        except StopIteration:
            self.finding = None

    def _find(self, run: int, query: str) -> Iterator[None]:
        """Look through the originals and the translations, and send what was found in parts."""
        pattern, translations = Pattern(query), self.session.translations()
        hits: list[Hit] = []
        found, count, end = 0, self.session.count, time.monotonic() + SLICE
        for number in range(1, count + 1):
            texts = [("original", "", self._text(number))]
            texts += [("translation", *block) for block in translations.get(number, ())]
            for side, name, text in texts:
                for index, (start, stop) in enumerate(pattern.spans(text)):
                    hits.append(make_hit((number, side, name, index), text, start, stop))
            many = found + len(hits) >= MOST
            if many or number == count or time.monotonic() > end:
                hits = hits[: MOST - found]
                found += len(hits)
                self.send("found", run, hits, number, many or number == count, many)
                if many:
                    return
                yield
                hits, end = [], time.monotonic() + SLICE

    def _text(self, number: int) -> str:
        if number not in self.texts:
            try:
                if not self.reader:
                    self.reader = pdfium.PdfDocument(self.session.source)
                self.texts[number] = text_of(self.reader, number - 1)
            except pdfium.PdfiumError:
                self.texts[number] = ""  # a broken page has nothing to find
        return self.texts[number]

    # ------------------------------------------------------------ translation

    def do_translate(self, numbers: list[int]) -> None:
        self._stop_work()
        self.work = self.session.translate(numbers)
        self._progress()

    def do_pause(self) -> None:
        self.session.paused = True

    def do_forget(self, numbers: list[int]) -> None:
        self._stop_work()
        self.session.forget(numbers)
        self._report()

    def _stop_work(self) -> None:
        if self.work:
            self.work.close()
            self.work, self.session.active = None, {}

    def _continue_work(self) -> None:
        try:
            number = next(self.work, "done")
        except (PdfglotError, OSError) as error:
            self.send("error", "translate", in_chinese(str(error)))
            number = "done"
        if number == "done":
            self.work, self.session.active = None, {}
            self.session.save()
            self._report()
        elif number:
            self.send("finished", number)
            if time.monotonic() - self.saved_at > SAVE_EVERY:
                self.session.save()
                self.saved_at = time.monotonic()
                self._report()
        self._progress()

    def _progress(self) -> None:
        session = self.session
        self.send("progress", dict(session.active), set(session.finished), self.work is not None)

    def _report(self) -> None:
        self.send("reviews", self.session.reviews())

    # ------------------------------------------------------------ one block

    def _changed(self, number: int, name: str, message: str | None = None) -> None:
        self.session.save()
        self.do_view(number)
        self.send("changed", number, name, message)
        self._report()

    def do_set_text(self, number: int, name: str, text: str) -> None:
        try:
            message = self.session.set_text(number, name, text)
        except PdfglotError as error:
            self.send("changed", number, name, in_chinese(str(error)))
        else:
            self._changed(number, name, message and f"提醒：{message}")

    def do_use(self, number: int, name: str) -> None:
        if self.session.use_translation(number, name):
            self._ask(self.session.ask, "accept", number, name)
        else:
            self._changed(number, name)

    def do_accept(self, number: int, name: str, answer: tuple) -> None:
        self.session.accept(number, name, *answer)
        self._changed(number, name, answer[1])

    def do_keep(self, number: int, name: str) -> None:
        self.session.keep_original(number, name)
        self._changed(number, name)

    def do_restore(self, number: int, name: str) -> None:
        self.session.restore(number, name)
        self._changed(number, name)

    def do_retry(self, number: int, name: str) -> None:
        self._ask(self.session.choices, "offer", number, name)

    def do_offer(self, number: int, name: str, texts: list[str]) -> None:
        choices = [(text, self.session.readable(number, name, text)) for text in texts]
        self.send("choices", number, name, choices)

    def do_choose(self, number: int, name: str, text: str) -> None:
        self.session.choose(number, name, text)
        self._changed(number, name)

    def _ask(self, ask: Callable, then: str, number: int, name: str) -> None:
        """Wait for the model in another thread, and go on here with its answer."""
        question, session = self.session.question(number, name), self.session

        def wait() -> None:
            try:
                answer = ask(question)
            except (PdfglotError, OSError) as error:
                self.send("unanswered", number, name, in_chinese(str(error)))
            else:
                self.commands.put(("if_open", session.path, then, number, name, answer))

        threading.Thread(target=wait, daemon=True).start()

    def do_if_open(self, path: Path, then: str, *values: object) -> None:
        if self.session and self.session.path == path:
            getattr(self, f"do_{then}")(*values)

    # ------------------------------------------------------------ export and server

    def do_export(self, target: Path, numbers: list[int], bilingual: bool) -> None:
        results = []
        for step in self.session.export(target, numbers, bilingual):
            if isinstance(step, tuple):
                self.send("exporting", *step)
            else:
                results = step
        failed = [review for review in self.session.reviews() if review.state == "failed"]
        self.send(
            "exported",
            target,
            sum(len(result.placed) for result in results),
            sum(review.page in numbers for review in failed),
            [result.number for result in results if result.damaged],
        )

    def do_models(self, url: str, key: str | None) -> None:
        def ask() -> None:
            try:
                self.send("models", url, Client(url, 10, key).models(), None)
            except (PdfglotError, OSError) as error:
                self.send("models", url, [], in_chinese(str(error)))

        threading.Thread(target=ask, daemon=True).start()

    def do_download(self, url: str, key: str | None) -> None:
        def wait() -> None:
            try:
                for share in lmstudio.download(url, key):
                    self.send("download", share)
                self.send("downloaded", None)
            except (PdfglotError, OSError) as error:
                self.send("downloaded", in_chinese(str(error)))

        threading.Thread(target=wait, daemon=True).start()

    def do_try(self, url: str, model: str | None, key: str | None) -> None:
        def ask() -> None:
            try:
                translator = Translator(Settings(url=url, model=model, key=key))
                self.send("tried", url, model, *translator.translate(SAMPLE))
            except (PdfglotError, OSError) as error:
                self.send("tried", url, model, None, in_chinese(str(error)))

        threading.Thread(target=ask, daemon=True).start()
