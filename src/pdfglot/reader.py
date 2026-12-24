"""Read every glyph of a page together with the place it is drawn in the PDF.

pdfplumber supplies the text, font metrics and position. A walk over the same content
stream supplies the character code, font object and instruction behind each glyph.
Both visit glyphs in drawing order, so they can be paired one to one. If they ever
disagree, the page is reported as unsupported instead of being edited on a guess.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from math import hypot
from typing import Any

import pikepdf
from pdfminer.pdftypes import resolve1

from .geometry import IDENTITY, bounds, multiply, overlap, to_display, upright_view
from .model import Box, Glyph, Link, Matrix, PageContent, Paint, Shape, Source, UnsupportedPage
from .tex import read_sign

SHOW_TEXT = {"Tj", "TJ", "'", '"'}
SETS_POSITION = {"BT", "Tm", "Td", "TD", "T*", "'", '"'}
MAX_FORM_DEPTH = 12
PATH_POINTS = {"m": 1, "l": 1, "c": 3, "v": 2, "y": 2}
FILLS = {"f", "F", "f*", "B", "B*", "b", "b*"}
STROKES = {"S", "s"}
FILL_COLOURS = {"g", "rg", "k", "cs", "sc", "scn"}
STROKE_COLOURS = {"G", "RG", "K", "CS", "SC", "SCN"}
# "bx" and "medi" are used by LaTeX fonts such as CMBX10 and NimbusRomNo9L-Medi
BOLD_FONT = re.compile(r"bold|black|heavy|demi|(?:cm|sf|ec)bx|medi(?:ital)?$", re.I)
MONO_FONT = re.compile(r"mono|courier|consol|menlo|typewriter|cmtt|inconsolata", re.I)
POSITION_TOLERANCE = 0.5  # points
UNNAMED = (b"\x7f", b"\x81", b"\x8d", b"\x8f", b"\x90", b"\x9d")


@dataclass
class _State:
    ctm: Matrix = IDENTITY
    font: Any = None
    size: float = 0
    char_space: float = 0
    word_space: float = 0
    scale: float = 1
    leading: float = 0
    rise: float = 0
    paint: Paint = Paint()
    stroke: tuple = ()
    stroke_space: Any = None
    line_width: float = 1
    optional: bool = False  # inside a layer that may be hidden
    clip: Box | None = None  # nothing outside of it is shown


# The Symbol font of Adobe has its own encoding, which pdfplumber does not know
SYMBOL = dict(
    zip(
        b"ABGDEZHQIKLMNXOPRSTUFCYWabgdezhqiklmnxoprstufcywVJj",
        "ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩαβγδεζηθικλμνξοπρστυφχψωςϑφ",
        strict=True,
    )
) | {
    0x2D: "−", 0xA3: "≤", 0xA5: "∞", 0xB0: "°", 0xB1: "±", 0xB3: "≥", 0xB4: "×",
    0xB6: "∂", 0xB7: "•", 0xB8: "÷", 0xB9: "≠", 0xBA: "≡", 0xBB: "≈", 0xBC: "…",
    0xAC: "←", 0xAE: "→", 0xD2: "®", 0xD3: "©", 0xD4: "™", 0xD5: "∏", 0xD6: "√",
    0xD7: "⋅", 0xE5: "∑", 0xF2: "∫",
}  # fmt: skip


def _set_fill(state: _State, op: str, args: Any, resources: Any) -> None:
    select, space, pattern = (), None, False
    if op == "cs":
        space = resources.get("/ColorSpace", {}).get(str(args[0]))
    elif op in ("sc", "scn"):  # a colour in the space chosen before
        select = tuple(f for f in state.paint.fill if f[0] == "cs")
        space = state.paint.color_space
        pattern = any(isinstance(a, pikepdf.Name) for a in args)
    fill = (*select, (op, tuple(args)))
    state.paint = replace(state.paint, fill=fill, color_space=space, pattern=pattern)


def _set_stroke(state: _State, op: str, args: Any, resources: Any) -> None:
    select, space = (), None
    if op == "CS":
        space = resources.get("/ColorSpace", {}).get(str(args[0]))
    elif op in ("SC", "SCN"):
        select = tuple(f for f in state.stroke if f[0] == "CS")
        space = state.stroke_space
    state.stroke, state.stroke_space = (*select, (op, tuple(args))), space


def has_one_width(font: Any, used: set[str]) -> bool:
    """Whether the Latin letters are equally wide, although the font does not say so.

    Letters that the document does not use may have another width, so ``used`` is looked up.
    """
    first = int(font.get("/FirstChar", 0))
    widths = {chr(code): float(w) for code, w in enumerate(font.get("/Widths", []), first) if w}
    letters = {x: width for x, width in widths.items() if x.isascii() and x.isalpha()}
    if len(letters) < 10 or not used:
        return False
    usual, count = Counter(letters.values()).most_common(1)[0]
    return count > 0.8 * len(letters) and all(letters.get(x) == usual for x in used)


def symbol_text(font: Any, code: bytes, text: str) -> str | None:
    """The meaning of a letter in the Symbol font, if the PDF does not tell it or is wrong.

    This font has no Latin letters. Some programs still name the letter that has the same
    code in other fonts, so that a "µ" seems to be an "m", which makes 300 µs to 300 ms.
    """
    try:
        name = str(font.get("/BaseFont", "")).lstrip("/").split("+")[-1]
    except UnicodeDecodeError:  # some programs write Chinese font names in an old encoding
        return None
    if name not in ("Symbol", "SymbolMT") or text in SYMBOL.values():
        return None
    if len(text) == 1 and (ord(text) < 0x100 or 0xF000 <= ord(text) < 0xF100):
        return SYMBOL.get(ord(text) & 0xFF)  # the code itself can be the number of a glyph
    return SYMBOL.get(code[0]) if len(code) == 1 and "/ToUnicode" not in font else None


def is_unnamed_bullet(font: Any, code: bytes, text: str) -> bool:
    """Codes without a character in the Windows alphabet show a bullet."""
    return (
        text.startswith("(cid:") and code in UNNAMED and font.get("/Encoding") == "/WinAnsiEncoding"
    )


def own_width(font: Any, code: bytes) -> float:
    """The width that the font gives for a code, which pdfplumber ignores for common fonts."""
    try:
        return float(font.Widths[code[0] - int(font.FirstChar)]) / 1000
    except (AttributeError, IndexError, KeyError):
        return 0


def split_codes(font: Any, data: bytes) -> list[bytes]:
    """Split a shown string into character codes."""
    if font.get("/Subtype") != "/Type0":
        return [data[i : i + 1] for i in range(len(data))]
    if font.get("/Encoding") != "/Identity-H":
        raise UnsupportedPage("a font uses a character encoding that is not supported yet")
    if len(data) % 2:
        raise UnsupportedPage("a text string is damaged")
    return [data[i : i + 2] for i in range(0, len(data), 2)]


class _Walker:
    def __init__(self, chars: list[dict], view: Matrix, size: tuple[float, float], layers: bool):
        self.width, self.height = size
        self.shapes: list[Shape] = []
        self.looks: dict[str, tuple[bool, bool]] = {}
        self.chars = chars
        self.layers = layers  # text in a layer may be hidden
        self.view = view  # from page coordinates to those pdfplumber reports
        self.comparable = True
        self.positioned = True  # no glyph drawn yet since the position was set
        self.glyphs: list[Glyph] = []

    def walk(self, stream: Any, resources: Any, state: _State, path: tuple[int, ...] = ()) -> None:
        if len(path) > MAX_FORM_DEPTH:
            raise UnsupportedPage("form objects are nested too deeply")
        stack: list[_State] = []
        tm = line = IDENTITY
        points: list[tuple[float, float]] = []
        strokes: list[tuple[tuple[float, float], ...]] = []
        curved = clips = False
        # For each open marked-content section, whether it starts a layer
        marked: list[bool] = []
        always_optional = state.optional

        for index, instruction in enumerate(pikepdf.parse_content_stream(stream)):
            op = str(instruction.operator)
            args = instruction.operands
            if op in ("BT", "Tm"):
                self.comparable = True
            elif op == '"':  # pdfplumber misses the line break of this operator
                self.comparable = False
            if op in SETS_POSITION:
                self.positioned = self.comparable

            if op in ("BMC", "BDC"):
                marked.append(args[0] == pikepdf.Name.OC)
            elif op == "EMC":
                if marked:
                    marked.pop()
            elif op in SHOW_TEXT:
                state.optional = always_optional or self.layers and any(marked)
                if op == '"':
                    state.word_space, state.char_space = float(args[0]), float(args[1])
                if op in "'\"":
                    tm = line = multiply((1, 0, 0, 1, 0, -state.leading), line)
                items = args[0] if op == "TJ" else [args[-1]]
                tm = self._show(items, state, tm, Source(path, index, 0))
            elif op in PATH_POINTS:
                values = [float(v) for v in args]
                points += [
                    to_display(values[i], values[i + 1], state.ctm, self.view, self.height)
                    for i in range(0, len(values), 2)
                ]
                curved = curved or op in "cvy"
                if op == "l":
                    strokes.append(tuple(points[-2:]))
            elif op == "re":
                x, y, w, h = (float(v) for v in args)
                points += [
                    to_display(px, py, state.ctm, self.view, self.height)
                    for px, py in ((x, y), (x + w, y), (x, y + h), (x + w, y + h))
                ]
            elif op in FILLS or op in STROKES or op == "n":
                if points and op != "n":
                    box = bounds(points)
                    source = Source(path, index, 0)
                    paint = state.paint if op in FILLS else self._outlined(state)
                    ends = tuple(points) if len(points) == 2 and op in STROKES else ()
                    several = tuple(strokes) if len(strokes) > 1 and op in STROKES else ()
                    shown = overlap(box, state.clip) if state.clip else box
                    if shown:
                        # What is wider than the page is a background, and keeps its size
                        background = shown == state.clip and box[2] - box[0] > self.width
                        box = box if background else shown
                        self.shapes.append(
                            Shape(box, op in FILLS, curved, paint, source, ends, several)
                        )
                if points and clips:  # nothing is drawn outside of this path from now on
                    box = bounds(points)
                    state.clip = overlap(box, state.clip or box) or (0, 0, 0, 0)
                points, strokes, curved, clips = [], [], False, False
            elif op in ("W", "W*"):
                clips = True
            elif op == "q":
                stack.append(replace(state))
            elif op == "Q":
                if stack:
                    state = stack.pop()
            elif op == "cm":
                state.ctm = multiply(_matrix(args), state.ctm)
            elif op == "BT":
                tm = line = IDENTITY
            elif op == "Tm":
                tm = line = _matrix(args)
            elif op in ("Td", "TD"):
                if op == "TD":
                    state.leading = -float(args[1])
                tm = line = multiply((1, 0, 0, 1, float(args[0]), float(args[1])), line)
            elif op == "T*":
                tm = line = multiply((1, 0, 0, 1, 0, -state.leading), line)
            elif op == "Tf":
                state.font = resources["/Font"][str(args[0])]
                state.size = float(args[1])
            elif op == "Tc":
                state.char_space = float(args[0])
            elif op == "Tw":
                state.word_space = float(args[0])
            elif op == "Tz":
                state.scale = float(args[0]) / 100
            elif op == "TL":
                state.leading = float(args[0])
            elif op == "Ts":
                state.rise = float(args[0])
            elif op == "Tr":
                state.paint = replace(state.paint, render_mode=int(args[0]))
            elif op in FILL_COLOURS:
                _set_fill(state, op, args, resources)
            elif op in STROKE_COLOURS:
                _set_stroke(state, op, args, resources)
            elif op == "w":
                state.line_width = float(args[0])
            elif op == "gs":
                extra = resources["/ExtGState"][str(args[0])]
                if "/Font" in extra:
                    raise UnsupportedPage("a graphics state selects a font")
                state.paint = replace(state.paint, states=(*state.paint.states, extra))
            elif op == "Do":
                form = resources["/XObject"][str(args[0])]
                if form.get("/Subtype") == "/Form":
                    optional = self.layers and (any(marked) or "/OC" in form)
                    inner = replace(state, optional=always_optional or optional)
                    matrix = _matrix(form.get("/Matrix", IDENTITY))
                    inner.ctm = multiply(matrix, state.ctm)
                    self.walk(form, form.get("/Resources", resources), inner, (*path, index))

    def _show(self, items: Any, state: _State, tm: Matrix, source: Source) -> Matrix:
        if state.font is None or state.size == 0:
            raise UnsupportedPage("text is drawn without a usable font")
        position = 0
        paint = self._outlined(state) if state.paint.render_mode == 2 else state.paint
        plain = paint.render_mode in (0, 2) and not paint.pattern
        for item in items:
            if not isinstance(item, pikepdf.String):
                move = -float(item) / 1000 * state.size * state.scale
                tm = multiply((1, 0, 0, 1, move, 0), tm)
                continue
            for code in split_codes(state.font, bytes(item)):
                if len(self.glyphs) >= len(self.chars):
                    raise UnsupportedPage("the text could not be matched to the page content")
                char = self.chars[len(self.glyphs)]
                mono, bold = self._look(state.font, char["fontname"])
                width = char["adv"] / (state.size * state.scale)
                text, missing = symbol_text(state.font, code, char["text"]) or char["text"], 0
                if is_unnamed_bullet(state.font, code, text):
                    text = "•"
                    missing = 0 if width else own_width(state.font, code)
                    width += missing
                spacing = state.char_space + (state.word_space if code == b" " else 0)
                local = (state.scale, 0, 0, 1, 0, state.rise)
                matrix = multiply(multiply(local, tm), state.ctm)
                dx, dy = self._offset(char, matrix, state)
                origin = to_display(0, 0, matrix, self.view, self.height)
                top, bottom = char["top"] - dy, char["bottom"] - dy
                sign = read_sign(char["fontname"], code, text)
                if sign:
                    size = state.size * hypot(matrix[2], matrix[3])
                    text = sign[0]
                    top, bottom = origin[1] - sign[1] * size, origin[1] + sign[2] * size
                self.glyphs.append(
                    Glyph(
                        text=text,
                        bbox=(
                            char["x0"] + dx,
                            top,
                            char["x1"] + dx + missing * state.size * abs(matrix[0]),
                            bottom,
                        ),
                        origin=origin,
                        upright=char["upright"] and abs(char["matrix"][0]) > abs(char["matrix"][1]),
                        font_name=char["fontname"],
                        code=code,
                        font=state.font,
                        font_size=state.size,
                        matrix=matrix,
                        width=width,
                        skip=-1000 * (width + spacing / state.size),
                        paint=paint,
                        source=replace(source, index=position),
                        editable=not state.optional and plain,
                        mono=mono,
                        bold=bold or paint.render_mode == 2,
                    )
                )
                position += 1
                move = (width * state.size + spacing) * state.scale
                tm = multiply((1, 0, 0, 1, move, 0), tm)
        return tm

    @staticmethod
    def _outlined(state: _State) -> Paint:
        """The paint for letters with an outline. Its width is given on the page."""
        width = state.line_width * hypot(state.ctm[0], state.ctm[1])
        values = [a for op, operands in state.stroke if op != "CS" for a in operands]
        usable = not any(isinstance(a, pikepdf.Name) for a in values)
        return replace(
            state.paint,
            stroke=state.stroke,
            stroke_space=state.stroke_space,
            line_width=width,
            pattern=state.paint.pattern or not usable,
        )

    def _look(self, font: Any, name: str) -> tuple[bool, bool]:
        """Whether a font is monospaced and bold, from its name, its description and its widths."""
        if name not in self.looks:
            inner = font.DescendantFonts[0] if "/DescendantFonts" in font else font
            about = inner.get("/FontDescriptor", {})
            flags = int(about.get("/Flags", 0))
            heavy = flags & 1 << 18 or float(about.get("/FontWeight", 400)) >= 600
            mono = bool(MONO_FONT.search(name) or flags & 1)
            if not mono and "symbol" not in name.lower():
                texts = {char["text"] for char in self.chars if char["fontname"] == name}
                mono = has_one_width(font, {x for x in texts if x.isascii() and x.isalpha()})
            self.looks[name] = mono, bool(BOLD_FONT.search(name) or heavy)
        return self.looks[name]

    def _offset(self, char: dict, matrix: Matrix, state: _State) -> tuple[float, float]:
        """How far the glyph really is from where pdfplumber reports it.

        pdfplumber forgets the letter spacing after the last glyph of a string, so its
        positions drift within a line. The first glyph after a position is set must
        agree, otherwise glyphs and characters are not paired correctly.
        """
        x, y = multiply(matrix, self.view)[4:]
        dx, dy = x - char["matrix"][4], y - char["matrix"][5] - state.rise
        if state.rise and abs(dx) + abs(dy) > POSITION_TOLERANCE:
            return 0, 0  # raised text on turned or scaled pages: keep the reported place
        if self.positioned and abs(dx) + abs(dy) > POSITION_TOLERANCE:
            raise UnsupportedPage("the text positions could not be confirmed")
        self.positioned = False
        return dx, dy


def _links(page: pikepdf.Page, view: Matrix, height: float) -> list[Link]:
    links = []
    for annotation in page.obj.get("/Annots", []):
        if annotation.get("/Subtype") == "/Link" and "/Rect" in annotation:
            x0, y0, x1, y1 = (float(v) for v in annotation.Rect)
            corners = [to_display(x, y, IDENTITY, view, height) for x, y in ((x0, y0), (x1, y1))]
            links.append(Link(bounds(corners), annotation))
    return links


def _matrix(values: Any) -> Matrix:
    a, b, c, d, e, f = (float(v) for v in values)
    return (a, b, c, d, e, f)


def hides_layers(catalog: dict) -> bool:
    """Whether some layers are hidden when the PDF is opened, or are not even declared.

    Then the layers may replace each other, such as one for each language. Without a hidden
    one they only come from the program that made the PDF, and their text is ordinary text.
    """
    layers = resolve1(catalog.get("OCProperties"))
    if not layers:
        return True
    start = resolve1(layers.get("D")) or {}
    normal = getattr(resolve1(start.get("BaseState")), "name", "ON") == "ON"
    return bool(resolve1(start.get("OFF"))) or not normal


def read_page(plumber_page: Any, page: pikepdf.Page) -> PageContent:
    """Read one page. Raises UnsupportedPage if it cannot be edited safely."""
    chars = plumber_page.chars
    view = upright_view(page.mediabox, plumber_page.rotation)
    width, height = float(plumber_page.width), float(plumber_page.height)
    walker = _Walker(chars, view, (width, height), hides_layers(plumber_page.pdf.doc.catalog))
    try:
        walker.walk(page, page.resources, _State())
    except (KeyError, ValueError, IndexError, TypeError, pikepdf.PdfError) as error:
        raise UnsupportedPage(f"the page content could not be read ({error})") from error
    if len(walker.glyphs) != len(chars):
        raise UnsupportedPage("the text could not be matched to the page content")
    return PageContent(
        number=plumber_page.page_number,
        width=width,
        height=height,
        glyphs=walker.glyphs,
        shapes=walker.shapes,
        images=[(i["x0"], i["top"], i["x1"], i["bottom"]) for i in plumber_page.images],
        links=_links(page, view, height),
        view=view,
    )
