# Packs the desktop app with Python: pyinstaller packaging/pdfglot.spec
import sys
from importlib.metadata import version
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.win32 import versioninfo as v

sys.path.insert(0, SPECPATH)
from licences import collect
from pdfglot_desktop.look import ICON

build = Path(workpath)
build.mkdir(parents=True, exist_ok=True)

release = version("pdfglot-desktop")
numbers = tuple(int(n) for n in release.split(".")[:3]) + (0,)
about = {
    "FileDescription": "PDFGlot",
    "ProductName": "PDFGlot",
    "FileVersion": release,
    "ProductVersion": release,
    "LegalCopyright": "MIT License",
}
info = v.VSVersionInfo(
    ffi=v.FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[
        v.StringFileInfo([v.StringTable("040904B0", [v.StringStruct(*x) for x in about.items()])]),
        v.VarFileInfo([v.VarStruct("Translation", [0x409, 1200])]),
    ],
)

analysis = Analysis(
    ["start.py"],
    pathex=[str(Path(SPECPATH).parent / name) for name in ("src", "desktop")],
    datas=collect_data_files("pdfglot") + collect_data_files("pdfglot_desktop"),
    excludes=["pytest", "_pytest", "setuptools", "pip"],
)
packed = [name for name, *_ in (*analysis.pure, *analysis.binaries)]
collect(packed, build / "licences")
program = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    exclude_binaries=True,
    name="PDFGlot",
    console=False,
    icon=str(ICON),
    version=info,
    upx=False,  # makes virus scanners suspicious
)
COLLECT(program, analysis.binaries, analysis.datas, Tree(build / "licences", "licences"),
        name="PDFGlot", upx=False)
