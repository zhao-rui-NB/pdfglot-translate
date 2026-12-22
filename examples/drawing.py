"""Draws simple PDF pages, and remembers which texts a translation should change."""

import re
from pathlib import Path

import pikepdf
from pdfminer.fontmetrics import FONT_METRICS
from pikepdf import Array, Dictionary, Name, String

NORMAL, BOLD, CODE = "F1", "F2", "F3"
FONTS = {NORMAL: "Helvetica", BOLD: "Helvetica-Bold", CODE: "Courier"}
BLUE, GREY, BLACK = "0.1 0.35 0.65", "0.93 0.94 0.96", "0 0 0"
PORTRAIT, LANDSCAPE = (595, 842), (842, 595)
Run = tuple[str, str, str]  # font, colour, words


def width(words: str, size: float, font: str = NORMAL) -> float:
    metrics = FONT_METRICS[FONTS[font]][1]
    return size * sum(metrics.get(letter, 556) for letter in words) / 1000


def escaped(words: str) -> str:
    return re.sub(r"([\\()])", r"\\\1", words)


class Sheet:
    def __init__(self, size: tuple[int, int] = PORTRAIT, turned: bool = False):
        self.size, self.turned = size, turned
        self.out: list[str] = []
        self.links: list[tuple[float, float, float, float]] = []
        # Each should become one translated block. Numbers of chapters, code and names in
        # capitals are missing here, because they are held back from the model.
        self.sentences: list[str] = []
        self.fixed: list[str] = []  # must stay as they are

    # Single shapes

    def text(
        self, x: float, y: float, words: str, size: float = 9.5, font=NORMAL, color=BLACK
    ) -> None:
        self.out.append(f"BT {color} rg /{font} {size} Tf {x} {y} Td ({escaped(words)}) Tj ET")

    def box(self, x: float, y: float, w: float, h: float, fill: str | None = None) -> None:
        self.out.append(
            f"{fill} rg {x} {y} {w} {h} re f" if fill else f"0.6 w {x} {y} {w} {h} re S"
        )

    def line(self, x0: float, y0: float, x1: float, y1: float, color: str = BLACK) -> None:
        self.out.append(f"{color} RG 0.6 w {x0} {y0} m {x1} {y1} l S 0 0 0 RG")

    def arrow(self, x0: float, x1: float, y: float) -> None:
        self.line(x0, y, x1, y)
        self.out.append(f"0 0 0 rg {x1} {y} m {x1 - 6} {y + 3} l {x1 - 6} {y - 3} l f")

    # Text that is remembered

    def keep(self, x: float, y: float, words: str, size: float = 9, font=NORMAL) -> None:
        self.fixed.append(words)
        self.text(x, y, words, size, font)

    def heading(self, x: float, y: float, words: str, size: float = 14) -> float:
        self.sentences.append(re.sub(r"^\d+\.[\d.]* ", "", words))
        self.text(x, y, words, size, BOLD)
        return y - size - 8

    def paragraph(
        self, x: float, y: float, room: float, words: str, size: float = 9.5, pieces: bool = False
    ) -> float:
        """Break the text into lines. Returns the height for what comes next.

        ``**bold**``, ```code``` on grey and ``[link]`` are allowed inside. With ``pieces`` the
        letters are placed in small groups, as typesetting programs do.
        """
        self.sentences.append(re.sub(r"`.+?` |\*\*[A-Z]+\*\* |[*\[\]]", "", words))
        for runs in self._lines(words, room, size):
            self._runs(x, y, runs, size, pieces)
            y -= round(size * 1.35, 1)
        return y - size * 0.7

    def bullet(self, x: float, y: float, room: float, words: str) -> float:
        self.text(x, y, "\x95")
        return self.paragraph(x + 12, y, room - 12, words) + 3

    def code(self, x: float, y: float, room: float, lines: list[str]) -> float:
        bottom = y - 13 * len(lines) - 2
        self.box(x, bottom, room, y + 12 - bottom, GREY)
        for row, words in enumerate(lines):
            self.keep(x + 10, y - 4 - 13 * row, words, 9, CODE)
        return bottom - 20

    def table(
        self, x: float, y: float, widths: tuple[float, ...], rows: list[tuple[str, ...]]
    ) -> float:
        """The first row is the header. Cells that end with a full stop are sentences."""
        top, room = y, sum(widths)
        self.box(x, y - 18, room, 18, GREY)
        for number, row in enumerate(rows):
            self.line(x, y, x + room, y)
            left, lowest = x, y - 18
            for words, wide in zip(row, widths, strict=True):
                if words.endswith("."):
                    lowest = min(lowest, self.paragraph(left + 5, y - 12, wide - 10, words, 9) + 4)
                else:
                    self.keep(left + 5, y - 12, words, 9, NORMAL if number else BOLD)
                left += wide
            y = lowest
        self.line(x, y, x + room, y)
        for left in (x, *(x + sum(widths[: i + 1]) for i in range(len(widths)))):
            self.line(left, top, left, y)
        return y - 24

    def _lines(self, words: str, room: float, size: float) -> list[list[Run]]:
        lines: list[list[Run]] = [[]]
        used = 0.0
        for part in re.findall(r"\*\*.+?\*\*|`.+?`|\[.+?\]|[^*`\[]+", words):
            font, color = NORMAL, BLACK
            if part[0] in "*`[":
                font = {"*": BOLD, "`": CODE, "[": NORMAL}[part[0]]
                color = BLUE if part[0] == "[" else BLACK
                part = part.strip("*`[]")
            for word in re.findall(r"\S+ ?| ", part):
                if used + width(word.rstrip(), size, font) > room and word.strip():
                    lines.append([])
                    used = 0.0
                lines[-1].append((font, color, word))
                used += width(word, size, font)
        return lines

    def _runs(self, x: float, y: float, runs: list[Run], size: float, pieces: bool) -> None:
        left = x
        for font, _, words in runs:
            if font == CODE:
                self.box(left - 2, y - 3, width(words.rstrip(), size, font) + 4, size + 3.5, GREY)
            left += width(words, size, font)
        self.out.append(f"BT {x} {y} Td")
        for font, color, words in runs:
            shown = f"({escaped(words)}) Tj"
            if pieces:
                groups = [words[i : i + 3] for i in range(0, len(words), 3)]
                shown = "[" + " 4 ".join(f"({escaped(group)})" for group in groups) + "] TJ"
            self.out.append(f"{color} rg /{font} {size} Tf {shown}")
            if color == BLUE:
                link = (x, y - 2, x + width(words, size, font), y + size)
                if self.links and self.links[-1][1::2] == link[1::2] and self.links[-1][2] >= x - 1:
                    link = (self.links.pop()[0], *link[1:])  # the words of one link
                self.links.append(link)
            x += width(words, size, font)
        self.out.append("ET")


def save(sheets: list[Sheet], path: Path) -> None:
    pdf = pikepdf.new()
    fonts = Dictionary(
        {
            f"/{key}": Dictionary(
                Type=Name.Font,
                Subtype=Name.Type1,
                BaseFont=Name(f"/{name}"),
                Encoding=Name.WinAnsiEncoding,
            )
            for key, name in FONTS.items()
        }
    )
    for sheet in sheets:
        (wide, high), content = sheet.size, "\n".join(sheet.out)
        if sheet.turned:  # an upright page that is shown lying, as often used for wide tables
            content = f"q 0 1 -1 0 {high} 0 cm\n{content}\nQ"
        page = pdf.add_blank_page(page_size=(high, wide) if sheet.turned else (wide, high))
        page.Contents = pdf.make_stream(content.encode("latin-1"))
        page.Resources = Dictionary(Font=fonts)
        if sheet.turned:
            page.Rotate = 90
        if sheet.links:
            page.Annots = Array(
                pdf.make_indirect(
                    Dictionary(
                        Type=Name.Annot,
                        Subtype=Name.Link,
                        Rect=Array([round(at, 2) for at in link]),
                        Border=Array([0, 0, 0]),
                        A=Dictionary(S=Name.URI, URI=String("https://example.com")),
                    )
                )
                for link in sheet.links
            )
    pdf.save(path)
