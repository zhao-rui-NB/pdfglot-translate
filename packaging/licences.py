"""Collect the licences of everything that is packed with the app."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from importlib.metadata import distribution, packages_distributions
from pathlib import Path

ROOT = Path(__file__).parents[1]
WORDS = ("LICEN", "COPYING", "NOTICE", "AUTHORS")


def collect(modules: list[str], libraries: list[Path], target: Path) -> None:
    """``modules``: names of the packed modules and libraries, ``libraries``: where those are.

    Fails if a licence is missing."""
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    shutil.copy(ROOT / "LICENSE", target / "PDFGlot.txt")
    shutil.copy(ROOT / "src/pdfglot/fonts/OFL.txt", target / "Noto Sans fonts.txt")
    shutil.copy(ROOT / "src/pdfglot/letters/LICENSE.txt", target / "OpenCC letters.txt")
    python = Path(sys.base_prefix)
    if sys.platform != "win32":
        python /= f"lib/python{sys.version_info.major}.{sys.version_info.minor}"
    shutil.copy(python / "LICENSE.txt", target / "Python.txt")
    shutil.copy(Path(__file__).with_name("Tcl and Tk.txt"), target)
    if sys.platform == "linux":
        collect_system(libraries, target / "system")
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


def collect_system(libraries: list[Path], target: Path) -> None:
    """Libraries of the Linux system. Its packages say what their licences are."""
    target.mkdir()
    packages = set()
    for file in libraries:
        for path in (file, file.resolve()):  # /lib is a link to /usr/lib
            found = subprocess.run(["dpkg", "-S", path], capture_output=True, text=True)
            if found.returncode == 0:
                packages.add(found.stdout.split(":")[0])
                break
        else:
            if file.is_relative_to("/usr") or file.is_relative_to("/lib"):
                raise SystemExit(f"no package has the library {file}")
    for name in sorted(packages):
        shutil.copy(Path("/usr/share/doc") / name / "copyright", target / f"{name}.txt")
