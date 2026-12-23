"""Settings that are still there the next time. The API key is never among them."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from pdfglot.languages import LANGUAGES
from pdfglot.translate import Settings


def data_folder() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PDFGlot"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/PDFGlot"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "pdfglot"


@dataclass
class Preferences:
    theme: str = "system"  # system, light or dark
    bilingual: bool = True  # exported file: original left, translation right
    marks: bool = False
    zoom: int = 100  # percent, of the whole interface
    view: str = "joined"  # how original and translation are shown, see viewer.SIDES
    left: int = 240  # width of the columns, at a scale of 100 %
    right: int = 290
    editor: bool = True  # whether the right column is open
    url: str = Settings.url
    model: str = ""  # empty: the only one that is loaded
    workers: int = 0  # texts to translate at the same time, 0: as many as the server takes
    target: str = "zh-TW"  # language, see pdfglot.languages
    glossary: str = ""
    guided: bool = False  # whether the guide of the first start is done
    recent: list[str] = field(default_factory=list)
    width: int = 1360  # of the window, at a scale of 100 %
    height: int = 820

    @classmethod
    def load(cls, path: Path) -> Preferences:
        result = cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return result
        for item in fields(cls):
            value = data.get(item.name) if isinstance(data, dict) else None
            if type(value) is type(getattr(result, item.name)):
                setattr(result, item.name, value)
        if result.target not in LANGUAGES:  # older versions could also translate into English
            result.target = cls.target
        return result

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        new = path.with_suffix(".new")
        new.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(new, path)

    def opened(self, path: Path) -> None:
        name = str(path)
        self.recent = [name, *(old for old in self.recent if old != name)][:8]

    def forget_opened(self) -> None:
        """Whoever has opened files is not new, so the guide must not come back."""
        self.recent, self.guided = [], self.guided or bool(self.recent)
