"""Data shared by the processing steps."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from math import hypot
from typing import Any

Matrix = tuple[float, float, float, float, float, float]
# x0, top, x1, bottom as seen on the displayed page, origin at the top left
Box = tuple[float, float, float, float]


class PdfglotError(Exception):
    """An error with a message meant for the person running the tool."""


class UnsupportedPage(PdfglotError):
    """The page uses something we cannot edit safely, so it must stay unchanged."""


@dataclass(frozen=True, slots=True)
class Source:
    """Where a glyph comes from, so that exactly this glyph can be removed later.

    ``path`` lists the instruction indexes of the ``Do`` operators that lead to the
    form XObject containing the glyph. It is empty for text in the page itself.
    """

    path: tuple[int, ...]
    instruction: int
    index: int


@dataclass(frozen=True)
class Paint:
    """The graphics state needed to draw a glyph with its original look."""

    # (operator, operands) that select the fill colour, in order
    fill: tuple[tuple[str, tuple[Any, ...]], ...] = ()
    color_space: Any = None
    # ExtGState dictionaries in the order they were applied
    states: tuple[Any, ...] = ()
    # 0 fills letters. 2 also draws their outline, which programs use as a simple bold
    render_mode: int = 0
    stroke: tuple[tuple[str, tuple[Any, ...]], ...] = ()
    stroke_space: Any = None
    line_width: float = 0
    pattern: bool = False  # filled with a pattern, which cannot be drawn again


@dataclass(frozen=True, eq=False, slots=True)
class Glyph:
    text: str
    bbox: Box
    # Start of the baseline on the displayed page, origin at the top left
    origin: tuple[float, float]
    upright: bool
    font_name: str
    code: bytes
    font: Any
    font_size: float
    # Places the glyph in the page's own (unrotated) coordinate system
    matrix: Matrix
    # Advance width as a fraction of the font size, without extra spacing
    width: float
    # TJ adjustment that moves the text position as far as drawing the glyph would
    skip: float
    paint: Paint
    source: Source
    # False for text that may be invisible: on a layer that can be switched off, or
    # not drawn with a plain fill. Redrawing it could make it appear, so leave it.
    editable: bool = True
    mono: bool = False
    bold: bool = False
    rise: float = 0  # above the line it belongs to, negative for a subscript
    stack: Stack | None = None  # the small formula in a sentence that it is a part of

    @property
    def size(self) -> float:
        """Font size as seen on the page."""
        return self.font_size * hypot(self.matrix[2], self.matrix[3])


@dataclass(frozen=True, eq=False, slots=True)
class Shape:
    """A filled or stroked path."""

    bbox: Box
    filled: bool
    curved: bool
    paint: Paint
    source: Source
    ends: tuple[tuple[float, float], ...] = ()  # of a single straight line
    strokes: tuple[tuple[tuple[float, float], ...], ...] = ()  # of several ones, both ends of each


@dataclass(frozen=True, eq=False, slots=True)
class Stack:
    """A small formula in a sentence whose parts stand above each other."""

    box: Box
    shapes: tuple[Shape, ...]  # such as the bar of a fraction


@dataclass(frozen=True, eq=False)
class Link:
    bbox: Box
    annotation: Any


@dataclass
class PageContent:
    number: int
    width: float
    height: float
    glyphs: list[Glyph]
    shapes: list[Shape]
    images: list[Box]
    links: list[Link]
    # From page coordinates to the displayed page with the origin at the bottom left
    view: Matrix


@dataclass(eq=False)
class Line:
    glyphs: list[Glyph]
    box: Box
    baseline: float
    size: float
    # The text with the glyph behind each character, None for a space that was added
    pieces: list[tuple[str, Glyph | None]]

    @property
    def text(self) -> str:
        return "".join(text for text, _ in self.pieces)


@dataclass(eq=False)
class Span:
    """Part of a block that looks different from the rest or must not be translated."""

    glyphs: list[Glyph]
    text: str
    protected: bool
    bold: bool
    paint: Paint
    link: Link | None = None
    # Backgrounds drawn behind this text only
    boxes: list[Shape] = field(default_factory=list)
    underline: Shape | None = None
    stack: Stack | None = None


@dataclass
class Around:
    """What a page has in common with the pages before and after it."""

    margin: set[str]  # texts in the margins of several pages
    running: set[tuple[str, int]]  # texts near the margins, at the same height on many pages
    vocabulary: set[str]
    images: set[Box]


@dataclass(eq=False)
class Leader:
    """What stands around a title in a table of contents and stays."""

    dots: list[Glyph]  # between the title and the page number, empty if there is only a gap
    stop: float  # the title has to end before this place
    number: list[Glyph] = field(default_factory=list)  # of the chapter, before the title
    step: float = 0  # from one dot to the next
    tab: float | None = None  # where the text after a label such as "Table 3." starts


class Keep(StrEnum):
    """Why a block stays as it is, as shown in the report."""

    PROGRAM = "程式碼或終端輸出"
    TABLE = "表格"
    COLUMNS = "可能是表格，無法確定欄位"
    FIGURE = "圖片或圖中文字"
    MARGIN = "頁首或頁尾"
    NOTICE = "商標或版權標示"
    CONTENTS = "目錄裡不用翻譯的部分"
    FORMULA = "公式"
    MARKER = "只有編號或符號"
    CODE = "只有編號、代號或符號"
    SYNTAX = "指令的寫法"
    UNCHANGED = "名稱或公式，模型沒有更動"
    LANGUAGE = "不是英文"
    UNREADABLE = "有無法辨識的字元"
    TURNED = "旋轉的文字"


@dataclass(eq=False)
class Block:
    kind: str
    box: Box
    lines: list[Line]
    # Why the block stays as it is, or None if it will be translated
    keep: Keep | None = None
    # Everything below is only set for blocks to translate
    glyphs: list[Glyph] = field(default_factory=list)
    source: str = ""  # text for the model, with <b1>…</b1> and <x1/> for the spans
    context: str = ""  # following text, given to the model with very short blocks
    spans: dict[str, Span] = field(default_factory=dict)
    base: Span | None = None
    names: dict[str, list[Span]] = field(default_factory=dict)  # each place with a subscript
    bars: list[Shape] = field(default_factory=list)  # under words or in formulas, drawn again
    size: float = 0
    pitch: float = 0
    cell: Box | None = None  # the table cell the text belongs to
    centred: bool = False  # in its cell, or in its column if it has no cell
    at_right: bool = False  # its lines end below each other and start anywhere
    indent: float = 0  # of the first line
    tab: float = 0  # where the text beside a label such as "NOTE:" begins
    leader: Leader | None = None  # only for a title in a table of contents
    # Where the translation may go: left, first baseline, right, bottom
    space: Box = (0, 0, 0, 0)
    # Result: text and the span it belongs to
    translation: list[tuple[str, Span]] = field(default_factory=list)
    problem: str | None = None
    # Texts inside a kept table or drawing. They stay too, unless a person chooses otherwise
    parts: list[Block] = field(default_factory=list)

    @property
    def can_translate(self) -> bool:
        """Whether it can be translated if a person asks for it."""
        never = (Keep.MARKER, Keep.UNREADABLE, Keep.PROGRAM)
        return bool(self.source) and self.keep not in never


# Words written in capitals to stress them. Other words in capitals are taken for names.
STRESSED = frozenset(
    "not must no never always only all any both and or if into before after note notes "
    "warning caution important tip danger".split()
)

# Headings that many documents have. Next to one of them, capitals are only a way to write headings
SECTIONS = frozenset(
    "abstract application applications conclusion contents datasheet description disclaimer "
    "example examples features figure instructions introduction overview references revision "
    "specifications summary table".split()
)

# Overlapping letters blend in a different order when text is redrawn. Differences up
# to this size (of 255) are far below what can be seen.
INVISIBLE_DIFFERENCE = 16


@dataclass
class PageCheck:
    """Comparison of one page before and after processing."""

    number: int
    glyphs: int = 0
    changed_pixels: int = 0
    # Largest difference of a colour channel, 0 to 255
    max_difference: int = 0
    text_matches: bool = True
    skipped: str | None = None

    @property
    def looks_same(self) -> bool:
        return (
            self.skipped is None
            and self.max_difference <= INVISIBLE_DIFFERENCE
            and self.text_matches
        )

    @property
    def identical(self) -> bool:
        return self.looks_same and self.changed_pixels == 0
