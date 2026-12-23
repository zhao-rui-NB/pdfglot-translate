"""Which letters belong to a sentence, and which lines to a paragraph."""

from dataclasses import replace

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name

from pdfglot.answers import find_problem
from pdfglot.document import Document
from pdfglot.languages import LANGUAGES
from pdfglot.markup import is_formula
from pdfglot.pipeline import translate
from pdfglot.writer import _runs
from test_columns import show, width


def bar(x0, x1, y):
    return f"{x0:.2f} {y} {x1 - x0:.2f} 0.5 re f\n"


def row(parts, x, y):
    """Texts behind each other: (text, size, height above the line)."""
    page = ""
    for text, size, up in parts:
        page += show(text, x, y + up, size)
        x += width(text, size)
    return page


@pytest.fixture
def blocks(make_pdf):
    def recognise(page, prepare=None):
        with Document(make_pdf(page, prepare=prepare)) as document:
            return document.recognise(1, LANGUAGES["en"]).blocks

    return recognise


def sources(found):
    return [block.source for block in found if not block.keep]


def test_uneven_columns_are_not_joined(blocks):
    left = ["The first column tells how", "the sensor is read by the", "small board every second,"]
    right = [
        "while the second one has",
        "its lines a little lower and",
        "speaks about the display.",
    ]
    page = "".join(show(text, 20, 180 - 11 * i) for i, text in enumerate(left * 4))
    x = 29 + max(width(text) for text in left)  # the gap is only as wide as a letter is high
    for i, text in enumerate(right * 4):
        page += show(text, x, (180 if i < 4 else 177) - 11 * i)
    for source in sources(blocks(page)):
        assert not ("column" in source and "display" in source)


def test_a_large_first_letter_does_not_take_the_line_beside_it(blocks):
    page = show("W", 20, 146, 40)
    page += show("hen the board has started it", 60, 168)
    page += show("reads the values of all sensors", 60, 157)
    page += show("again on the same line as before.", 60, 141)
    found = [block.source for block in blocks(page)]
    assert "W" in found
    assert any("again on the same line" in source for source in found)


def test_a_fraction_in_a_sentence_moves_as_one_piece(blocks):
    page = show("The gain is", 20, 150) + show("R2", 71, 156, 7) + show("R1", 71, 145, 7)
    page += bar(70, 82, 152.5) + show("in this circuit and does not change.", 86, 150)
    [block] = [b for b in blocks(page) if not b.keep]
    assert "R2" not in block.source and block.source.count("<x") == 1
    [span] = block.spans.values()
    assert span.stack and "".join(sorted(g.text for g in span.glyphs)) == "12RR"


def test_a_bar_over_a_name_moves_with_it(blocks):
    before = "The board starts again when "
    x = 20 + width(before)
    page = show(before + "RST is low for one second.", 20, 150)
    [block] = [b for b in blocks(page + bar(x, x + width("RST"), 157.5)) if not b.keep]
    assert "RST" not in block.source
    [span] = block.spans.values()
    assert span.stack.shapes


def test_a_line_under_words_is_no_bar_over_the_next_line(blocks):
    page = show("Figure one", 20, 150) + bar(20, 20 + width("Figure one"), 148.5)
    page += show(" is the map of the device, and it describes the", 20 + width("Figure one"), 150)
    page += show("functions of each part and its value.", 20, 139)
    assert any("functions of" in source for source in sources(blocks(page)))


@pytest.mark.parametrize("up", [-2, 0])
def test_names_with_an_index(blocks, up):
    page = row(
        [("The value of V", 9, 0), ("CCIO", 6, up), (" must stay below 3 V.", 9, 0)], 20, 150
    )
    page += row([("Use the supply V", 9, 0), ("CC", 6, up), ("_SPI for it.", 9, 0)], 20, 120)
    first, second = (b for b in blocks(page) if not b.keep)
    assert list(first.names) == ["VCCIO"]
    assert list(second.names) == ["VCC_SPI"]


def test_a_note_above_the_line_stays_in_its_sentence(blocks):
    first = row([("Do not use it in medical devices ", 9, 0), ("(Note 1)", 6, 3)], 20, 150)
    x = 20 + width("Do not use it in medical devices ") + width("(Note 1)", 6)
    page = first + show(", or in cars", x, 150) + show("and planes without our help.", 20, 139)
    [source] = sources(blocks(page))
    assert source.startswith("Do not use") and source.endswith("our help.")


def test_items_with_letters_in_brackets(blocks):
    page = show("[a] Use of the board in water", 20, 150) + show(
        "[b] Use of the board in oil", 20, 139
    )
    assert sources(blocks(page)) == ["Use of the board in water", "Use of the board in oil"]


def test_a_nameless_code_is_a_bullet_with_a_width(blocks):
    def widths(pdf, page):
        font = page.obj.Resources.Font.F1
        font.FirstChar, font.LastChar = 32, 255
        font.Widths = Array(
            [round(1000 * width(chr(c), 1)) if c < 127 else 350 for c in range(32, 256)]
        )

    page = "BT /F1 9 Tf 20 150 Td (\x7f In-circuit tests need two pins) Tj ET\n"
    [block] = blocks(page, widths)
    assert (block.kind, block.source) == ("item", "In-circuit tests need two pins")
    marker = next(g for g in block.lines[0].glyphs if g.text == "•")
    assert marker.bbox[2] - marker.bbox[0] == pytest.approx(0.35 * 9)


def test_letters_of_a_sign_font_are_not_read(blocks):
    def signs(pdf, page):
        page.obj.Resources.Font[Name("/F9")] = Dictionary(
            Type=Name.Font,
            Subtype=Name.Type1,
            BaseFont=Name("/ABCDEF+MySymbol"),
            Encoding=Name.WinAnsiEncoding,
            FirstChar=64,
            LastChar=64,
            Widths=Array([900]),
            FontDescriptor=Dictionary(
                Type=Name.FontDescriptor, FontName=Name("/ABCDEF+MySymbol"), Flags=4
            ),
        )

    page = show("The voltage is printed as ", 20, 150)
    x = 20 + width("The voltage is printed as ")
    page += f"BT /F9 9 Tf {x:.2f} 150 Td (@@) Tj ET\n" + show(" VDC on the box.", x + 16.2, 150)
    [source] = sources(blocks(page, signs))
    assert "@" not in source and "<x" in source


def test_turned_letters_beside_a_text_are_not_part_of_it(blocks):
    page = show("Write the address of the board", 20, 150)
    x = 24 + width("Write the address of the board")
    for number, letter in enumerate("ACK"):
        # Rounding makes the two zeros a little different from zero
        page += f"BT /F1 5 Tf -0.0001 1 -1 -0.0001 {x:.2f} {147 + 4 * number} Tm ({letter}) Tj ET\n"
    assert sources(blocks(page)) == ["Write the address of the board"]


def test_each_label_has_its_own_text(blocks):
    page = show("(1) to (3):", 20, 150) + show("Code of the product", 90, 150)
    page += show("(4):", 20, 139) + show("Number of the lot", 90, 139)
    found = sources(blocks(page))
    assert "Code of the product" in found and "Number of the lot" in found


def test_the_values_of_a_bit_stay_in_lines_of_their_own(blocks):
    page = show("0: No error has occurred", 20, 150) + show("1: An error has occurred", 20, 139)
    assert sources(blocks(page)) == ["0: No error has occurred", "1: An error has occurred"]


def test_a_text_below_the_next_column_is_another_one(blocks):
    page = show("Overcharge voltage", 20, 150) + show("0.1 V to 0.4 V", 120, 150)
    page += show("The overcharge voltage can be chosen in steps of 50 mV.", 24, 139)
    assert "Overcharge voltage" in sources(blocks(page))


def test_a_line_below_each_row_separates_them(blocks):
    page = show("Speed of the timer", 20, 150) + bar(20, 280, 146)
    page += show("Number of the timers", 20, 137) + bar(20, 280, 133)
    assert sources(blocks(page)) == ["Speed of the timer", "Number of the timers"]


def test_a_low_line_with_an_index_belongs_to_its_paragraph(blocks):
    text = [
        "After the start the board resets all of its registers after both",
        "VDD and the other one reach the least value that they need, and",
        "it waits for a command from the computer until the supply ends.",
    ]
    page = "".join(show(t, 20, 180 - 11 * i) for i, t in enumerate([*text[1:], text[2]]))
    page += show(text[0], 20, 120) + show(text[1], 20, 107)
    assert any(text[0] + " " + text[1] in source for source in sources(blocks(page)))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("G = f x 2*pi*R(max) - 4", True),
        ("P = V * I for V > 2", True),
        ("The value is = 3 and stays the same", False),
    ],
)
def test_formulas_with_a_condition(text, expected):
    assert is_formula(text) is expected


def test_a_lost_unit_is_a_problem():
    source = "0 V battery charge function"
    assert find_problem(source, "0 電池充電功能")
    assert not find_problem(source, "0 V 電池充電功能")
    assert not find_problem("From 0 V to 5 V only", "僅限 0 至 5 V")
    for answer in (
        "負載電流為 50 μA。",
        "負載電流為50 µA。",
        "負載電流為 50μA。",
        "負載電流為 50 微安。",
    ):
        assert not find_problem("The load current is 50 μA.", answer)
    assert find_problem("The load current is 50 μA.", "負載電流為 50。")


def test_instruction_names_stay(blocks):
    def mono(pdf, page):
        page.obj.Resources.Font[Name("/F3")] = Dictionary(
            Type=Name.Font,
            Subtype=Name.Type1,
            BaseFont=Name("/Courier"),
            Encoding=Name.WinAnsiEncoding,
        )

    page = "BT /F3 9 Tf 180 150 Td (YIELD) Tj ET\n" + show(
        "Gives the time to another task", 20, 150
    )
    kept = {b.source: b.keep for b in blocks(page, mono)}
    assert any("Gives" in source and not keep for source, keep in kept.items())
    assert not any("YIELD" in source and not keep for source, keep in kept.items())


def test_kept_letters_of_one_instruction_can_go_to_two_lines(make_pdf):
    """They were all drawn on the line of the first one."""
    with Document(make_pdf(show("ABAB", 20, 150))) as document:
        glyphs = document.recognise(1, LANGUAGES["en"]).blocks[0].lines[0].glyphs
    low = [replace(g, matrix=(*g.matrix[:5], g.matrix[5] - 12)) for g in glyphs[2:]]
    assert [len(run) for run in _runs([*glyphs[:2], *low])] == [2, 2]
    assert [len(run) for run in _runs(glyphs)] == [4]


def test_pages_with_an_empty_entry_can_be_saved(make_pdf, server, tmp_path):
    """Some programs leave a reference to nothing in the page. pikepdf refuses to copy it."""

    def prepare(pdf, page):
        page.obj.Group = pdf.make_indirect(Dictionary())
        pdf.trailer.Hint = page.obj.Group

    source = make_pdf(show("Connect the board to the computer.", 20, 150), prepare=prepare)
    data = source.read_bytes()
    with pikepdf.open(source) as pdf:
        number = pdf.pages[0].obj.Group.objgen[0]
    # Turn the object into null without moving anything
    start = data.index(f"{number} 0 obj".encode())
    end = data.index(b"endobj", start)
    body = data[start:end].split(b"obj", 1)[1]
    data = data[:start] + f"{number} 0 obj".encode() + b" null".ljust(len(body)) + data[end:]
    source.write_bytes(data)
    target = tmp_path / "result.pdf"
    translate(source, target, settings=server.settings, bilingual=False)
    with pikepdf.open(target) as pdf:
        assert len(pdf.pages) == 1
