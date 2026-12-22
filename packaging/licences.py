"""Collect the licences of everything that is packed with the app."""

from __future__ import annotations

import re
import shutil
import sys
from importlib.metadata import distribution, packages_distributions
from pathlib import Path

ROOT = Path(__file__).parents[1]
WORDS = ("LICEN", "COPYING", "NOTICE", "AUTHORS")


def collect(modules: list[str], target: Path) -> None:
    """``modules``: names of the packed modules and libraries. Fails if a licence is missing."""
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    shutil.copy(ROOT / "LICENSE", target / "PDFGlot.txt")
    shutil.copy(ROOT / "src/pdfglot/fonts/OFL.txt", target / "Noto Sans fonts.txt")
    shutil.copy(ROOT / "src/pdfglot/letters/LICENSE.txt", target / "OpenCC letters.txt")
    shutil.copy(Path(sys.base_prefix) / "LICENSE.txt", target / "Python, Tcl and Tk.txt")
    owners = packages_distributions()
    names = {name for module in modules for name in owners.get(re.split(r"[./\\]", module)[0], [])}
    if not {"pikepdf", "pillow", "pypdfium2", "tkinterdnd2"} <= names:
        raise SystemExit(f"parts of the app are missing, found only {sorted(names)}")
    for name in sorted(names - {"pdfglot-translate", "pdfglot-desktop"} | {"pyinstaller"}):
        found = [
            file
            for file in distribution(name).files or []
            if ".dist-info" in file.parts[0]
            and ("licenses" in file.parts or any(word in file.name.upper() for word in WORDS))
        ]
        if not found:
            raise SystemExit(f"no licence found for {name}")
        for file in found:
            place = target / name / "/".join(p for p in file.parts[1:] if p != "licenses")
            place.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(file.locate(), place)
