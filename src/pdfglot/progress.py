"""Keeps finished translations in a file, so that a stopped run can continue."""

from __future__ import annotations

import json
from pathlib import Path


def progress_path(target: Path) -> Path:
    return target.with_suffix(".pdfglot-progress.jsonl")


class ProgressFile:
    """One line per translation. The file is created with the first one."""

    def __init__(self, path: Path):
        self.path = path
        self.texts: dict[str, str] = {}
        self._file = None
        if not path.exists():
            return
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                entry = json.loads(line)
                key, text = entry["key"], entry["text"]
            except (ValueError, KeyError, TypeError):
                continue  # the last line is cut if the computer was switched off
            if isinstance(key, str) and isinstance(text, str):
                self.texts[key] = text

    def add(self, key: str, text: str) -> None:
        if self._file is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._file = self.path.open("a", encoding="utf-8", newline="\n")
            if self._file.tell():
                self._file.write("\n")  # the line before may be cut
        self._file.write(json.dumps({"key": key, "text": text}, ensure_ascii=False) + "\n")
        self._file.flush()
        self.texts[key] = text

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def delete(self) -> None:
        self.close()
        self.path.unlink(missing_ok=True)
