"""Use several processor cores for long documents: recognise pages and check the result.

Every process opens the file itself. A recognised page refers to fonts, links and colours of
the PDF. Such objects travel as their number in the file, which is the same everywhere.
"""

from __future__ import annotations

import multiprocessing
import os
import pickle
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor
from io import BytesIO
from typing import Any

import pikepdf
from pikepdf import Array, Dictionary, Name, String

FEW = 12  # pages that are done sooner than processes are started
CHUNK = 8  # neighbouring pages for one process, because it reads the pages around them too
MOST = 12  # processes, each needs about 200 MB


class _Pickler(pickle.Pickler):
    def persistent_id(self, value: Any) -> tuple[str, Any] | None:
        if not isinstance(value, pikepdf.Object):
            return None
        if value.is_indirect:
            return "number", value.objgen
        if isinstance(value, Array):
            return "array", list(value)
        if isinstance(value, Dictionary):
            return "dictionary", dict(value.items())
        if isinstance(value, Name):
            return "name", str(value)
        if isinstance(value, String):
            return "string", bytes(value)
        raise pickle.PicklingError(f"cannot hand over {type(value)}")


class _Unpickler(pickle.Unpickler):
    def __init__(self, data: bytes, pdf: pikepdf.Pdf):
        super().__init__(BytesIO(data))
        self.make = {
            "number": pdf.get_object,
            "array": Array,
            "dictionary": Dictionary,
            "name": Name,
            "string": String,
        }

    def persistent_load(self, pid: tuple[str, Any]) -> Any:
        kind, value = pid
        return self.make[kind](value)


def pack(value: Any) -> bytes:
    data = BytesIO()
    _Pickler(data, pickle.HIGHEST_PROTOCOL).dump(value)
    return data.getvalue()


def unpack(data: bytes, pdf: pikepdf.Pdf) -> Any:
    return _Unpickler(data, pdf).load()


def in_chunks(work: Callable, items: list, *arguments: Any) -> Iterator[tuple[list, Any]]:
    """Yield each part of ``items`` with ``work(part, *arguments)``, in order.

    The result is None if it has to be done here: for a few items, or if a process failed.
    """
    parts = [items[i : i + CHUNK] for i in range(0, len(items), CHUNK)]
    count = min((os.cpu_count() or 1) // 2, MOST, len(parts))
    if len(items) < FEW or count < 2:
        yield from ((part, None) for part in parts)
        return
    pool = ProcessPoolExecutor(count, multiprocessing.get_context("spawn"))
    try:
        futures = [pool.submit(work, part, *arguments) for part in parts]
        for part, future in zip(parts, futures, strict=True):
            try:
                result = future.result()
            except Exception:  # doing it here shows a real problem again
                result = None
            yield part, result
    finally:
        pool.shutdown(cancel_futures=True)


def one_by_one(parts: Iterable[tuple[list, Any]], here: Callable) -> Iterator[Any]:
    """The results of ``in_chunks`` item by item, with ``here(item)`` for those without one."""
    for part, results in parts:
        if results is None:
            for item in part:  # not map(), which takes a StopIteration for its end
                yield here(item)
        else:
            yield from results
