"""Draws pages in a thread of its own. PDFium is only used there.

PDFium must never run in two threads at once, so a process has only one renderer at a time.
"""

from __future__ import annotations

import threading
from collections.abc import Hashable
from dataclasses import dataclass
from pathlib import Path
from queue import SimpleQueue

import pypdfium2 as pdfium


@dataclass(frozen=True)
class Job:
    key: Hashable
    source: Path | bytes
    index: int
    scale: float


class Renderer(threading.Thread):
    """Finished pictures appear in ``finished`` as (key, picture)."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.finished: SimpleQueue = SimpleQueue()
        self._jobs: list[Job] = []
        self._change = threading.Condition()
        self._stopped = False
        self._path: Path | None = None
        self._document: pdfium.PdfDocument | None = None
        self.start()

    def want(self, jobs: list[Job]) -> None:
        """Replace what is waiting, the most important first."""
        with self._change:
            self._jobs = jobs
            self._change.notify()

    def stop(self) -> None:
        """Finish the picture that is being drawn, and end."""
        with self._change:
            self._stopped = True
            self._change.notify()
        self.join(5)

    def run(self) -> None:
        while True:
            with self._change:
                while not self._jobs and not self._stopped:
                    self._change.wait()
                if self._stopped:
                    break
                job = self._jobs.pop(0)
            try:
                picture = self._draw(job)
            except (pdfium.PdfiumError, OSError):
                picture = None
            self.finished.put((job.key, picture))
        if self._document:
            self._document.close()

    def _draw(self, job: Job):
        if isinstance(job.source, bytes):
            with pdfium.PdfDocument(job.source) as document:
                return self._picture(document, job)
        if job.source != self._path:
            if self._document:
                self._document.close()
            self._document, self._path = pdfium.PdfDocument(job.source), job.source
        return self._picture(self._document, job)

    @staticmethod
    def _picture(document: pdfium.PdfDocument, job: Job):
        page = document[job.index]
        picture = page.render(scale=job.scale).to_pil().convert("RGB")
        page.close()
        return picture
