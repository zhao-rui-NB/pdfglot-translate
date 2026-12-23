"""Remove chosen glyphs from a page and draw glyphs on top of it.

Everything that is not explicitly removed keeps its original drawing instructions.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import replace
from itertools import pairwise
from typing import Any

import pikepdf
from pikepdf import Array, ContentStreamInstruction, Dictionary, Name, Operator, String

from .font import Fonts
from .geometry import centre_in, inverse, multiply, upright_view
from .layout import GlyphItem, Placed, TextItem
from .model import Block, Box, Glyph, Matrix, PageContent, Paint, Shape
from .reader import SHOW_TEXT, split_codes


def remove(
    pdf: pikepdf.Pdf, page: pikepdf.Page, glyphs: Iterable[Glyph], shapes: Iterable[Shape] = ()
) -> None:
    """Stop drawing the given glyphs and shapes. Text next to them does not move."""
    removed: dict[tuple[int, ...], dict[int, dict[int, Glyph]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    for item in (*glyphs, *shapes):
        source = item.source
        found = removed[source.path][source.instruction]  # stays empty for a shape
        if isinstance(item, Glyph):
            found[source.index] = item
        # Make sure the forms on the way are visited
        for depth in range(len(source.path)):
            removed[source.path[:depth]]
    if removed:
        _own_resources(pdf, page.obj)
        page.Contents = pdf.make_stream(_edit(pdf, page, page.obj.Resources, removed, ()))


class Canvas:
    """Collects drawing instructions and puts them on top of a page.

    Positions are given as seen on the displayed page, with the origin at the top left.
    """

    def __init__(self, pdf: pikepdf.Pdf, page: pikepdf.Page, content: PageContent):
        self.pdf, self.page, self.content = pdf, page, content
        _own_resources(pdf, page.obj)
        self.names = _Names(page)
        self.out: list[ContentStreamInstruction] = []
        self.to_page = inverse(content.view)
        self.paint: Paint | None = None

    def _emit(self, operator: str, *operands: Any) -> None:
        self.out.append(ContentStreamInstruction(list(operands), Operator(operator)))

    def _use(self, paint: Paint) -> None:
        if paint is self.paint:
            return
        self._end()
        self.paint = paint
        self._emit("q")
        for state in paint.states:
            self._emit("gs", self.names.get(state, "/ExtGState"))
        for operator, operands in paint.fill:
            if operator == "cs" and paint.color_space is not None:
                operands = (self.names.get(paint.color_space, "/ColorSpace"),)
            self._emit(operator, *operands)
        if paint.render_mode == 2:
            self._emit("w", _number(paint.line_width))
            for operator, operands in paint.stroke:
                if operator == "CS" and paint.stroke_space is not None:
                    operands = (self.names.get(paint.stroke_space, "/ColorSpace"),)
                self._emit(operator, *operands)

    def _end(self) -> None:
        if self.paint is not None:
            self._emit("Q")
            self.paint = None

    def _place(self, x: float, top: float) -> Matrix:
        return multiply((1, 0, 0, 1, x, self.content.height - top), self.to_page)

    def glyphs(self, glyphs: Sequence[Glyph]) -> None:
        """Draw glyphs with their original font, colour and position."""
        for run in _runs(glyphs):
            self._use(run[0].paint)
            self._emit("BT")
            self._emit("Tr", run[0].paint.render_mode)
            self._emit("Tf", self.names.get(run[0].font, "/Font"), _number(run[0].font_size))
            self._emit("Tm", *map(_number, run[0].matrix))
            self._emit("TJ", _positioned(run))
            self._emit("ET")

    def move(self, item: GlyphItem) -> Glyph:
        """The same glyph at another place."""
        a, b, c, d = (v * item.scale for v in item.glyph.matrix[:4])
        e, f = self._place(item.x, item.baseline)[4:]
        return replace(item.glyph, matrix=(a, b, c, d, e, f))

    def text(self, item: TextItem, fonts: Fonts) -> None:
        self._use(item.paint)
        self._emit("BT")
        self._emit("Tr", 0)
        font = self.names.get(fonts.object(self.pdf, item.bold), "/Font")
        self._emit("Tf", font, _number(item.size))
        self._emit("Tm", *map(_number, self._place(item.x, item.baseline)))
        self._emit("Tj", String(fonts.encode(item.text, item.bold)))
        self._emit("ET")

    def box(self, box: Box, paint: Paint, radius: float = 0, line: float = 0) -> None:
        """Fill a box, or draw only its outline if a line width is given."""
        self._use(paint)
        self._emit("q")
        self._emit("cm", *map(_number, self._place(box[0], box[3])))
        w, h = box[2] - box[0], box[3] - box[1]
        if line:
            self._emit("w", _number(line))
        if radius:
            r, k = radius, 0.45 * radius  # k: distance of the control points
            path = [
                ("m", r, 0), ("l", w - r, 0), ("c", w - k, 0, w, k, w, r),
                ("l", w, h - r), ("c", w, h - k, w - k, h, w - r, h),
                ("l", r, h), ("c", k, h, 0, h - k, 0, h - r),
                ("l", 0, r), ("c", 0, k, k, 0, r, 0),
            ]  # fmt: skip
            for operator, *values in path:
                self._emit(operator, *map(_number, values))
        else:
            self._emit("re", *map(_number, (0, 0, w, h)))
        self._emit("S" if line else "f")
        self._emit("Q")

    def polygon(self, corners: Sequence[tuple[float, float]], paint: Paint) -> None:
        self._use(paint)
        self._emit("q")
        x0, y0 = corners[0]
        self._emit("cm", *map(_number, self._place(x0, y0)))
        for number, (x, y) in enumerate(corners):
            self._emit("l" if number else "m", _number(x - x0), _number(y0 - y))
        self._emit("f")
        self._emit("Q")

    def finish(self) -> None:
        self._end()
        if self.out:
            # Isolate the original content so that its leftover state cannot affect ours
            self.page.contents_add(self.pdf.make_stream(b"q\n"), prepend=True)
            data = b"\nQ\n" + pikepdf.unparse_content_stream(self.out)
            self.page.contents_add(self.pdf.make_stream(data))


def draw_placed(canvas: Canvas, items: Sequence[Placed], fonts: Fonts) -> None:
    for placed in items:
        for fill in placed.fills:
            if fill.corners:
                canvas.polygon(fill.corners, fill.paint)
            else:
                canvas.box(fill.box, fill.paint, fill.radius)
    for placed in items:
        for text in placed.texts:
            canvas.text(text, fonts)
        canvas.glyphs([canvas.move(item) for item in placed.glyphs])


def move_links(
    pdf: pikepdf.Pdf, page: pikepdf.Page, content: PageContent, pairs: list[tuple[Block, Placed]]
) -> None:
    """Put the clickable areas where the translated link text is."""
    annotations = page.obj.get("/Annots")
    if annotations is None:
        return
    back = inverse(content.view)
    result = [a for a in annotations]

    def rectangle(box: Box) -> Array:
        x0, y0 = multiply((1, 0, 0, 1, box[0], content.height - box[3]), back)[4:]
        x1, y1 = multiply((1, 0, 0, 1, box[2], content.height - box[1]), back)[4:]
        return Array([_number(v) for v in (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))])

    for block, placed in pairs:
        old = [
            link.annotation
            for link in content.links
            if any(centre_in(g.bbox, link.bbox) for g in block.glyphs if g.text.strip())
        ]
        if not old or not placed.links:
            continue
        result = [a for a in result if not any(_same(a, o) for o in old)]
        for span, box in placed.links:
            assert span.link is not None
            copy = Dictionary(span.link.annotation)
            for key in ("/QuadPoints", "/AP"):
                if key in copy:
                    del copy[key]
            copy.Rect = rectangle(box)
            result.append(pdf.make_indirect(copy))
    page.obj.Annots = Array(result)


def _same(a: Any, b: Any) -> bool:
    return a.objgen == b.objgen if a.is_indirect and b.is_indirect else a == b


def make_bilingual(
    page: pikepdf.Page, original: pikepdf.Page, annotations: list[Any], pdf: pikepdf.Pdf
) -> None:
    """Turn a translated page into a wide page: original left, translation right."""
    turn = int(page.obj.get("/Rotate", 0)) % 360
    x0, y0, x1, y1 = (float(v) for v in page.cropbox)
    width, height = (y1 - y0, x1 - x0) if turn in (90, 270) else (x1 - x0, y1 - y0)
    view = upright_view(page.cropbox, turn)
    links = []
    for shift, group in ((0, annotations), (width, page.obj.get("/Annots", []))):
        for annotation in group:
            copy = Dictionary(annotation)
            for key in ("/QuadPoints", "/AP", "/P"):
                if key in copy and copy.get("/Subtype") == "/Link":
                    del copy[key]
            a, b, c, d = (float(v) for v in copy.Rect)
            p, q = (multiply((1, 0, 0, 1, x, y), view)[4:] for x, y in ((a, b), (c, d)))
            copy.Rect = Array(
                [
                    _number(min(p[0], q[0]) + shift),
                    _number(min(p[1], q[1])),
                    _number(max(p[0], q[0]) + shift),
                    _number(max(p[1], q[1])),
                ]
            )
            links.append(pdf.make_indirect(copy))

    translated = pdf.make_indirect(page.as_form_xobject())
    # The form would read the page content only when saving, but the page changes below
    page.contents_coalesce()
    translated.write(page.obj.Contents.read_bytes())
    for key in ("/CropBox", "/Rotate", "/BleedBox", "/TrimBox", "/ArtBox", "/StructParents"):
        if key in page.obj:
            del page.obj[key]
    page.obj.MediaBox = Array([0, 0, _number(2 * width), _number(height)])
    page.obj.Resources = Dictionary()
    page.obj.Contents = pdf.make_stream(b"")
    page.obj.Annots = Array(links)
    page.add_overlay(original, pikepdf.Rectangle(0, 0, width, height))
    page.add_overlay(translated, pikepdf.Rectangle(width, 0, 2 * width, height))


def _runs(glyphs: Sequence[Glyph]) -> list[list[Glyph]]:
    """Group glyphs that one text instruction can draw.

    Viewers may round the position of each text instruction to whole pixels, so
    drawing glyph by glyph would make letters look unevenly spaced.
    """
    runs: list[list[Glyph]] = []
    for glyph in glyphs:
        if runs and _continues(runs[-1][-1], glyph):
            runs[-1].append(glyph)
        else:
            runs.append([glyph])
    return runs


def _continues(last: Glyph, glyph: Glyph) -> bool:
    a, b, _, _, x, y = last.matrix
    height = a * (glyph.matrix[5] - y) - b * (glyph.matrix[4] - x)  # across the direction of text
    return (
        last.source.path == glyph.source.path
        and last.source.instruction == glyph.source.instruction
        and last.paint is glyph.paint
        and last.matrix[:4] == glyph.matrix[:4]
        and last.matrix[0] * last.matrix[3] != last.matrix[1] * last.matrix[2]
        and abs(height) < 0.01 * (a * a + b * b)  # else a moved letter is on another line
    )


def _positioned(run: list[Glyph]) -> Array:
    """Operand for TJ that puts each glyph of the run at its own position."""
    result: list[Any] = []
    text = run[0].code
    a, b, c, d = run[0].matrix[:4]
    for last, glyph in pairwise(run):
        dx, dy = glyph.matrix[4] - last.matrix[4], glyph.matrix[5] - last.matrix[5]
        moved = (dx * d - dy * c) / (a * d - b * c)
        adjust = 1000 * (last.width - moved / last.font_size)
        if abs(adjust) > 0.01:
            result += [String(text), _number(adjust)]
            text = b""
        text += glyph.code
    return Array([*result, String(text)])


def _number(value: float) -> Any:
    return pikepdf.Object.parse(f"{value:.6f}".encode())


class _Names:
    """Registers objects in the page resources, each only once."""

    def __init__(self, page: pikepdf.Page):
        self.page = page
        self.names: dict[Any, Name] = {}

    def get(self, obj: Any, category: str) -> Name:
        key = obj.objgen if obj.is_indirect else bytes(obj.unparse())
        if (category, key) not in self.names:
            name = self.page.add_resource(obj, Name(category), prefix="PG")
            self.names[category, key] = name
        return self.names[category, key]


def _own_resources(pdf: pikepdf.Pdf, holder: Any, fallback: Any = None) -> None:
    """Give a page or form its own resource dictionary, since it may share one."""
    source = holder.get("/Resources")
    if source is None and isinstance(holder, Dictionary):
        source = pikepdf.Page(holder).resources
    copy = Dictionary(source if source is not None else fallback or {})
    for key in ("/Font", "/XObject", "/ExtGState", "/ColorSpace"):
        if key in copy:
            copy[key] = Dictionary(copy[key])
    holder["/Resources"] = copy


def _edit(pdf: pikepdf.Pdf, stream: Any, resources: Any, removed: dict, path: tuple) -> bytes:
    out: list[Any] = []
    font: Any = None
    fonts: list[Any] = []
    here = removed[path]
    for index, instruction in enumerate(pikepdf.parse_content_stream(stream)):
        op = str(instruction.operator)
        if op == "q":
            fonts.append(font)
        elif op == "Q" and fonts:
            font = fonts.pop()
        elif op == "Tf":
            font = resources["/Font"][str(instruction.operands[0])]
        elif op == "Do" and (*path, index) in removed:
            instruction = _edit_form(pdf, instruction, resources, removed, (*path, index))
        if index in here and op in SHOW_TEXT:
            out.extend(_without(instruction, font, here[index]))
        elif index in here and op != "Do":
            out.append(ContentStreamInstruction([], Operator("n")))
        else:
            out.append(instruction)
    return pikepdf.unparse_content_stream(out)


def _edit_form(pdf: Any, instruction: Any, resources: Any, removed: dict, path: tuple) -> Any:
    """Edit a private copy: the form may be used elsewhere in the document."""
    original = resources["/XObject"][str(instruction.operands[0])]
    form = pdf.make_stream(b"")
    for key, value in original.items():
        if key not in ("/Length", "/Filter", "/DecodeParms"):
            form[key] = value
    _own_resources(pdf, form, resources)
    form.write(_edit(pdf, original, form.Resources, removed, path))
    number = 0
    while f"/PGForm{number}" in resources["/XObject"]:
        number += 1
    resources["/XObject"][f"/PGForm{number}"] = form
    return ContentStreamInstruction([Name(f"/PGForm{number}")], Operator("Do"))


def _without(instruction: Any, font: Any, gone: dict[int, Glyph]) -> list[Any]:
    """The same text instruction, with the removed glyphs replaced by equal movement."""
    op, args = str(instruction.operator), instruction.operands
    before = []
    if op == '"':
        before.append(ContentStreamInstruction([args[0]], Operator("Tw")))
        before.append(ContentStreamInstruction([args[1]], Operator("Tc")))
    if op in "'\"":
        before.append(ContentStreamInstruction([], Operator("T*")))

    result: list[Any] = []
    index = 0
    for item in args[0] if op == "TJ" else [args[-1]]:
        if not isinstance(item, String):
            result.append(item)
            continue
        kept = b""
        for code in split_codes(font, bytes(item)):
            if index in gone:
                if kept:
                    result.append(String(kept))
                    kept = b""
                result.append(_number(gone[index].skip))
            else:
                kept += code
            index += 1
        if kept:
            result.append(String(kept))
    return [*before, ContentStreamInstruction([Array(result)], Operator("TJ"))]
