# Packs the desktop app with Python: pyinstaller packaging/pdfglot.spec
import sys
from importlib.metadata import version
from pathlib import Path

from PIL import Image
from PyInstaller.utils.hooks import collect_data_files

sys.path.insert(0, SPECPATH)
from licences import collect
from pdfglot_desktop.look import ICON

build = Path(workpath)
build.mkdir(parents=True, exist_ok=True)
release = version("pdfglot-desktop")


def windows_info():
    from PyInstaller.utils.win32 import versioninfo as v

    numbers = tuple(int(n) for n in release.split(".")[:3]) + (0,)
    about = {
        "FileDescription": "PDFGlot",
        "ProductName": "PDFGlot",
        "FileVersion": release,
        "ProductVersion": release,
        "LegalCopyright": "MIT License",
    }
    texts = [v.StringStruct(*x) for x in about.items()]
    return v.VSVersionInfo(
        ffi=v.FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            v.StringFileInfo([v.StringTable("040904B0", texts)]),
            v.VarFileInfo([v.VarStruct("Translation", [0x409, 1200])]),
        ],
    )


analysis = Analysis(
    ["start.py"],
    pathex=[str(Path(SPECPATH).parent / name) for name in ("src", "desktop")],
    datas=collect_data_files("pdfglot") + collect_data_files("pdfglot_desktop"),
    hiddenimports=["PIL._tkinter_finder"],  # Pillow looks for it only on Linux
    # readline is under the GPL, and a window has no use for it
    excludes=["pytest", "_pytest", "setuptools", "pip", "readline"],
)
packed = [name for name, *_ in (*analysis.pure, *analysis.binaries)]
collect(packed, [Path(place) for _, place, _ in analysis.binaries], build / "licences")
program = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    exclude_binaries=True,
    name="PDFGlot",
    console=False,
    icon=str(ICON) if sys.platform == "win32" else None,
    version=windows_info() if sys.platform == "win32" else None,
    upx=False,  # makes virus scanners suspicious
)
folder = COLLECT(program, analysis.binaries, analysis.datas,
                 Tree(build / "licences", "licences"), name="PDFGlot", upx=False)
with Image.open(ICON) as icon:
    icon.size = max(icon.info["sizes"])
    icon.convert("RGBA").save(build / "pdfglot.png")
if sys.platform == "darwin":
    with Image.open(build / "pdfglot.png") as icon:
        icon.resize((512, 512), Image.Resampling.LANCZOS).save(build / "pdfglot.icns")
    BUNDLE(
        folder,
        name="PDFGlot.app",
        icon=str(build / "pdfglot.icns"),
        bundle_identifier="io.github.zhao-rui-nb.pdfglot",
        version=release,
        info_plist={
            "NSHighResolutionCapable": True,
            "NSRequiresAquaSystemAppearance": False,
            "CFBundleDocumentTypes": [
                {
                    "CFBundleTypeName": "PDF",
                    "CFBundleTypeRole": "Editor",
                    "LSHandlerRank": "Alternate",
                    "LSItemContentTypes": ["com.adobe.pdf"],
                }
            ],
        },
    )
