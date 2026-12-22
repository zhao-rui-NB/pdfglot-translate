"""The Chinese fonts that come with PDFGlot, embedded with only the letters in use."""

from __future__ import annotations

from functools import cache
from importlib.resources import files
from io import BytesIO
from typing import Any

import pikepdf
from fontTools import subset
from fontTools.ttLib import TTFont
from pikepdf import Array, Dictionary, Name, String

from .languages import is_han


class _Font:
    def __init__(self, name: str):
        self.name = name
        data = (files("pdfglot") / "fonts" / f"{name}.ttf").read_bytes()
        self.font = TTFont(BytesIO(data), lazy=True)
        self.cmap = self.font.getBestCmap()
        self.order = self.font.getReverseGlyphMap()
        self.widths = self.font["hmtx"].metrics
        self.em = self.font["head"].unitsPerEm
        self.used: dict[int, str] = {}  # glyph number to character
        self.object: Any = None


@cache
def _drawable() -> frozenset[int]:
    return frozenset(_Font("NotoSansTC-Regular").cmap)


def can_draw(text: str) -> bool:
    """Whether all signs exist in the fonts. Chinese letters are not looked at, they differ."""
    return all(ord(c) in _drawable() or is_han(c) for c in text)


class Fonts:
    """Regular and bold. The font objects are filled in by ``finish``."""

    def __init__(self, family: str = "NotoSansTC") -> None:
        self.fonts = {False: _Font(f"{family}-Regular"), True: _Font(f"{family}-Bold")}

    def has(self, text: str) -> bool:
        return all(ord(c) in self.fonts[False].cmap for c in text)

    def width(self, char: str, bold: bool) -> float:
        """Advance width for a font size of 1."""
        font = self.fonts[bold]
        return font.widths[font.cmap[ord(char)]][0] / font.em

    def encode(self, text: str, bold: bool) -> bytes:
        font = self.fonts[bold]
        codes = [font.order[font.cmap[ord(c)]] for c in text]
        font.used.update(zip(codes, text, strict=True))
        return b"".join(code.to_bytes(2, "big") for code in codes)

    def object(self, pdf: pikepdf.Pdf, bold: bool) -> Any:
        font = self.fonts[bold]
        if font.object is None:
            font.object = pdf.make_indirect(Dictionary(Type=Name.Font))
        return font.object

    def reset(self) -> None:
        """Forget what was drawn, to use the fonts for another file."""
        for font in self.fonts.values():
            font.used, font.object = {}, None

    def finish(self, pdf: pikepdf.Pdf) -> None:
        for font in self.fonts.values():
            if font.object is not None:
                _embed(pdf, font)


def _embed(pdf: pikepdf.Pdf, font: _Font) -> None:
    options = subset.Options(
        retain_gids=True, notdef_outline=True, name_IDs=[0, 13, 14], drop_tables=["OS/2"]
    )
    subsetter = subset.Subsetter(options)
    subsetter.populate(gids=[0, *font.used])
    small = TTFont(BytesIO((files("pdfglot") / "fonts" / f"{font.name}.ttf").read_bytes()))
    subsetter.subset(small)
    data = BytesIO()
    small.save(data)

    scale = 1000 / font.em
    head, metrics = font.font["head"], font.font["hhea"]
    name = Name(f"/PDFGLT+{font.name}")
    widths: list[Any] = []
    names = font.font.getGlyphOrder()
    for code in sorted(font.used):
        widths += [code, Array([round(font.widths[names[code]][0] * scale)])]
    descriptor = Dictionary(
        Type=Name.FontDescriptor,
        FontName=name,
        Flags=4,
        FontBBox=[round(v * scale) for v in (head.xMin, head.yMin, head.xMax, head.yMax)],
        ItalicAngle=0,
        Ascent=round(metrics.ascent * scale),
        Descent=round(metrics.descent * scale),
        CapHeight=733,
        StemV=80,
        FontFile2=pdf.make_stream(data.getvalue(), Length1=len(data.getvalue())),
    )
    font.object.update(
        Dictionary(
            Subtype=Name.Type0,
            BaseFont=name,
            Encoding=Name("/Identity-H"),
            DescendantFonts=[
                pdf.make_indirect(
                    Dictionary(
                        Type=Name.Font,
                        Subtype=Name.CIDFontType2,
                        BaseFont=name,
                        CIDSystemInfo=Dictionary(
                            Registry=String("Adobe"), Ordering=String("Identity"), Supplement=0
                        ),
                        CIDToGIDMap=Name.Identity,
                        DW=1000,
                        W=Array(widths),
                        FontDescriptor=pdf.make_indirect(descriptor),
                    )
                )
            ],
            ToUnicode=pdf.make_stream(_to_unicode(font.used)),
        )
    )


def _to_unicode(used: dict[int, str]) -> bytes:
    lines = [f"<{code:04x}> <{char.encode('utf-16-be').hex()}>" for code, char in used.items()]
    parts = [lines[i : i + 100] for i in range(0, len(lines), 100)]
    body = "\n".join(f"{len(p)} beginbfchar\n" + "\n".join(p) + "\nendbfchar" for p in parts)
    return (
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
        "1 begincodespacerange\n<0000> <ffff>\nendcodespacerange\n"
        f"{body}\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    ).encode()
