"""One open PDF: what is known about it, and the process that works on it."""

from __future__ import annotations

import multiprocessing
import threading
from collections import Counter
from pathlib import Path
from queue import SimpleQueue

from pdfglot.model import PdfglotError
from pdfglot.pipeline import parse_pages
from pdfglot.session import Review

from .core import serve
from .search import Search
from .viewer import PageData, Position


class Tab:
    """Without a ``path`` nothing is open yet. Events go to the queue as (tab, name, values)."""

    def __init__(self, folder: Path, events: SimpleQueue, languages: tuple[str, str], mode: str):
        self.folder, self.events = folder, events
        self.languages = languages  # codes of the original and the translation
        self.forget(mode)
        self.start_core()

    def forget(self, mode: str) -> None:
        self.path: Path | None = None
        self.work: Path | None = None  # file in which the work is saved
        self.frames: list[tuple[float, float, float, float]] = []
        self.pages: dict[int, PageData] = {}
        self.versions = 0  # counts the changes of all pages
        self.position = Position(mode=mode)
        self.reviews: list[Review] = []
        self.finished: set[int] = set()
        self.active: dict[int, tuple[int, int]] = {}
        self.wanted: list[int] = []  # pages the person wants to have translated
        self.running = self.pausing = False
        self.page_range = ""
        self.asked: int | None = None  # page the core was asked for
        self.stale: set[int] = set()  # pages that look different now
        self.message = self.saved = ""
        self.search = Search()
        self.exported: float | None = None  # share of a running export

    # ------------------------------------------------------------ process

    def start_core(self) -> None:
        here, there = multiprocessing.Pipe()
        context = multiprocessing.get_context("spawn")
        self.process = context.Process(target=serve, args=(there, self.folder))
        self.process.start()
        there.close()  # so that the end of the process ends the connection
        self.pipe = here

        def listen() -> None:
            try:
                while True:
                    name, *values = here.recv()
                    self.events.put((self, name, values))
            except (EOFError, OSError):
                self.events.put((self, "gone", []))

        threading.Thread(target=listen, daemon=True).start()

    def send(self, *command: object) -> None:
        try:
            self.pipe.send(command)
        except OSError:
            pass  # the thread that listens notices it too

    # ------------------------------------------------------------ state

    def numbers(self) -> list[int]:
        """The chosen pages. Raises PdfglotError if the text makes no sense."""
        return parse_pages(self.page_range or None, len(self.frames))

    def pages_left(self) -> set[int]:
        try:
            return set(self.numbers()) - self.finished
        except PdfglotError:
            return set()

    def failed_pages(self) -> Counter[int]:
        return Counter(review.page for review in self.reviews if review.state == "failed")

    def work_label(self) -> str:
        if self.pausing:
            return "正在暫停"
        if self.running:
            return "暫停"
        if not self.pages_left():
            return "都翻好了"
        return "繼續翻譯" if self.finished else "開始翻譯"

    def status(self) -> str:
        if self.message:
            return self.message
        if self.pausing:
            return "正在暫停，等模型答完"
        if self.running:
            done = len(self.finished & set(self.wanted))
            return f"正在翻譯，完成 {done} / {len(self.wanted)} 頁"
        if self.frames:
            return f"已翻譯 {len(self.finished)} / {len(self.frames)} 頁"
        return ""

    def progress(self) -> float | None:
        """How far an export or the translation has come, 0 to 1."""
        if self.exported is not None:
            return self.exported
        if self.running and self.wanted:
            return len(self.finished & set(self.wanted)) / len(self.wanted)
        return None

    def edits(self) -> str:
        if not self.frames:
            return ""
        count = sum(review.state == "changed" for review in self.reviews)
        edits = f"你改過 {count} 段" if count else "還沒有修改"
        return "，".join(filter(None, [edits, self.saved]))
