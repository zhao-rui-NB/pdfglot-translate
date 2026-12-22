"""Read every glyph of a page together with the place it is drawn in the PDF.

pdfplumber supplies the text, font metrics and position. A walk over the same content
stream supplies the character code, font object and instruction behind each glyph.
Both visit glyphs in drawing order, so they can be paired one to one. If they ever
disagree, the page is reported as unsupported instead of being edited on a guess.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from math import hypot
from typing import Any

import pikepdf

from .model import Box, Glyph, Link, Matrix, PageContent, Paint, Shape, Source, UnsupportedPage

IDENTITY: Matrix = (1, 0, 0, 1, 0, 0)
SHOW_TEXT = {"Tj", "TJ", "'", '"'}
SETS_POSITION = {"BT", "Tm", "Td", "TD", "T*", "'", '"'}
MAX_FORM_DEPTH = 12
PATH_POINTS = {"m": 1, "l": 1, "c": 3, "v": 2, "y": 2}
FILLS = {"f", "F", "f*", "B", "B*", "b", "b*"}
STROKES = {"S", "s"}
# "bx" and "medi" are used by LaTeX fonts such as CMBX10 and NimbusRomNo9L-Medi
BOLD_FONT = re.compile(r"bold|black|heavy|demi|(?:cm|sf|ec)bx|medi(?:ital)?$", re.I)
MONO_FONT = re.compile(r"mono|courier|consol|menlo|typewriter|cmtt|inconsolata", re.I)
POSITION_TOLERANCE = 0.5  # points


def multiply(m: Matrix, n: Matrix) -> Matrix:
    """Apply ``m`` first, then ``n``."""
    a, b, c, d, e, f = m
    g, h, i, j, k, n5 = n
    return (
        a * g + b * i,
        a * h + b * j,
        c * g + d * i,
        c * h + d * j,
        e * g + f * i + k,
        e * h + f * j + n5,
    )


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
    optional: bool = False  # inside a layer that can be switched off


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


def symbol_text(font: Any, code: bytes) -> str | None:
    """The meaning of a code in the Symbol font, if the PDF itself does not tell it."""
    if font.get("/Subtype") == "/Type0":
        return None
    try:
        name = str(font.get("/BaseFont", "")).lstrip("/").split("+")[-1]
    except UnicodeDecodeError:  # some programs write Chinese font names in an old encoding
        return None
    if name != "Symbol" or "/ToUnicode" in font or "/Encoding" in font or len(code) != 1:
        return None
    return SYMBOL.get(code[0])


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
    def __init__(self, chars: list[dict], view: Matrix, height: float):
        self.height = height
        self.shapes: list[Shape] = []
        self.looks: dict[str, tuple[bool, bool]] = {}
        self.chars = chars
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
        curved = False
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
                state.optional = always_optional or any(marked)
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
                    self.shapes.append(Shape(box, op in FILLS, curved, state.paint, source))
                points, curved = [], False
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
            elif op in ("g", "rg", "k"):
                fill = ((op, tuple(args)),)
                state.paint = replace(state.paint, fill=fill, color_space=None, pattern=False)
            elif op == "cs":
                spaces = resources.get("/ColorSpace", {})
                fill = ((op, tuple(args)),)
                space = spaces.get(str(args[0]))
                state.paint = replace(state.paint, fill=fill, color_space=space, pattern=False)
            elif op in ("sc", "scn"):
                pattern = any(isinstance(a, pikepdf.Name) for a in args)
                select = tuple(f for f in state.paint.fill if f[0] == "cs")
                fill = (*select, (op, tuple(args)))
                state.paint = replace(state.paint, fill=fill, pattern=pattern)
            elif op in ("G", "RG", "K"):
                state.stroke, state.stroke_space = ((op, tuple(args)),), None
            elif op == "CS":
                state.stroke = ((op, tuple(args)),)
                state.stroke_space = resources.get("/ColorSpace", {}).get(str(args[0]))
            elif op in ("SC", "SCN"):
                select = tuple(f for f in state.stroke if f[0] == "CS")
                state.stroke = (*select, (op, tuple(args)))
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
                    hidden = always_optional or any(marked) or "/OC" in form
                    inner = replace(state, optional=hidden)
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
                spacing = state.char_space + (state.word_space if code == b" " else 0)
                local = (state.scale, 0, 0, 1, 0, state.rise)
                matrix = multiply(multiply(local, tm), state.ctm)
                dx, dy = self._offset(char, matrix, state)
                self.glyphs.append(
                    Glyph(
                        text=symbol_text(state.font, code) or char["text"],
                        bbox=(
                            char["x0"] + dx,
                            char["top"] - dy,
                            char["x1"] + dx,
                            char["bottom"] - dy,
                        ),
                        origin=to_display(0, 0, matrix, self.view, self.height),
                        upright=char["upright"],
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
        """Whether a font is monospaced and bold, from its name and its own description."""
        if name not in self.looks:
            inner = font.DescendantFonts[0] if "/DescendantFonts" in font else font
            about = inner.get("/FontDescriptor", {})
            flags = int(about.get("/Flags", 0))
            heavy = flags & 1 << 18 or float(about.get("/FontWeight", 400)) >= 600
            mono = bool(MONO_FONT.search(name) or flags & 1)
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


def to_display(x: float, y: float, m: Matrix, view: Matrix, height: float) -> tuple[float, float]:
    """Where a point ends up on the displayed page, origin at the top left."""
    x, y = multiply((1, 0, 0, 1, x, y), multiply(m, view))[4:]
    return x, height - y


def bounds(points: list[tuple[float, float]]) -> Box:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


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


def _view(page: pikepdf.Page, rotation: int) -> Matrix:
    x0, y0, x1, y1 = (float(v) for v in page.mediabox)
    return {
        0: (1, 0, 0, 1, -x0, -y0),
        90: (0, -1, 1, 0, -y0, x1),
        180: (-1, 0, 0, -1, x1, y1),
        270: (0, 1, -1, 0, y1, -x0),
    }[rotation % 360]


def read_page(plumber_page: Any, page: pikepdf.Page) -> PageContent:
    """Read one page. Raises UnsupportedPage if it cannot be edited safely."""
    chars = plumber_page.chars
    view = _view(page, plumber_page.rotation)
    height = float(plumber_page.height)
    walker = _Walker(chars, view, height)
    try:
        walker.walk(page, page.resources, _State())
    except (KeyError, ValueError, IndexError, TypeError, pikepdf.PdfError) as error:
        raise UnsupportedPage(f"the page content could not be read ({error})") from error
    if len(walker.glyphs) != len(chars):
        raise UnsupportedPage("the text could not be matched to the page content")
    return PageContent(
        number=plumber_page.page_number,
        width=float(plumber_page.width),
        height=height,
        glyphs=walker.glyphs,
        shapes=walker.shapes,
        images=[(i["x0"], i["top"], i["x1"], i["bottom"]) for i in plumber_page.images],
        links=_links(page, view, height),
        view=view,
    )
