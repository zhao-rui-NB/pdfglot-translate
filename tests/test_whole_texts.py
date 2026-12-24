"""A text is translated as a whole or not at all, and entries of a list stay apart."""

import pytest

from pdfglot.document import Document
from pdfglot.model import Keep
from test_formulas import bar, show
from test_regions import column, width
from test_running_text import TEXT, upright


@pytest.fixture
def blocks(make_pdf):
    def recognise(page):
        with Document(make_pdf(page)) as document:
            return document.recognise(1).blocks

    return recognise


def translated(blocks):
    return [block.source for block in blocks if block.source and not block.keep]


@pytest.mark.parametrize(
    "entries",
    [
        ("S: speed of the water pump", "p: pressure in the tank"),
        ("Fs : flow at the start", "Fe : flow at the end"),
        ("h = height of the water", "r = radius of the valve"),
        ("P1 - pump beside the tank", "V1 - valve below the tank"),
        ("bit 0: state of the pump", "bit 1: state of the valve"),
        ("Bits 7:4 = speed of the pump", "Bits 3:0 = state of the valve"),
    ],
)
def test_codes_with_their_meanings_stay_apart(blocks, entries):
    page = "".join(show(entry, 20, 170 - 12 * n) for n, entry in enumerate(entries))
    assert translated(blocks(page)) == list(entries)


def test_short_names_of_bits_stay_apart(blocks):
    page = "".join(
        show(f"bit {n}: {x}", 20, 170 - 11 * n) for n, x in enumerate(("AB1", "CD", "E"))
    )
    assert [len(block.lines) for block in blocks(page)] == [1, 1, 1]


def test_a_range_of_bits_is_not_divided(blocks):
    lines = ("bit 8-15: speed of the water pump as a value of the bit 8-", "15: state of the valve")
    assert len(translated(blocks(column(lines, 20, 170)))) == 1


def test_codes_in_a_cell_stay_apart(blocks):
    entries = ("S: speed of the water pump", "p: pressure in the tank")
    page = "".join(show(entry, 20, 170 - 12 * n) for n, entry in enumerate(entries))
    page += "".join(bar(15, 285, y) for y in (185, 150, 130))
    page += "".join(upright(x, 130, 185) for x in (15, 200, 284.5))
    page += show("Tank", 20, 138) + show("Pump", 205, 170)
    assert translated(blocks(page)) == list(entries)


def test_a_condition_in_a_sentence_begins_no_entry(blocks):
    lines = ("Q = flow of the water that runs into the tank at", "T = 20 and with an open valve")
    assert translated(blocks(column(lines, 20, 170))) == [" ".join(lines)]


def test_a_text_with_a_sign_that_would_stay_is_kept(blocks):
    page = column(TEXT, 20, 180) + column(("Flow = 3 of 5 on a good day",), 20, 100)
    assert len(translated(blocks(page))) == 2
    stroke = f"{20 + width('Flow = ')} 109 m {24 + width('Flow = ')} 99 l S\n"
    found = blocks(page + stroke)
    assert translated(found) == [" ".join(TEXT)]
    assert Keep.FORMULA in [block.keep for block in found]


def test_a_text_with_signs_drawn_in_one_shape_is_kept(blocks):
    text = "Limit of flow A   B C for all pumps"
    a, b, c = (20 + width(text[: text.index(x)]) for x in "ABC")
    page = show(text, 20, 100)
    signs = f"{a} 108 m {a + 6} 108 l {a + 8} 98 m {a + 11} 107 l {c} 108 m {c + 6} 108 l S\n"
    assert translated(blocks(page)) == [text.replace("   ", " ")]
    assert translated(blocks(page + signs)) == []
    frame = f"18 96 m {b + 60} 96 l {b + 60} 110 l 18 110 l h S\n"
    assert len(translated(blocks(page + frame))) == 1


def test_a_bar_over_a_name_moves_with_a_short_text(blocks):
    page = show("Use of the STOP input", 20, 100)
    start = 20 + width("Use of the ")
    [text] = blocks(page + bar(start, start + width("STOP"), 108))
    assert not text.keep and len(text.bars) == 1


def test_the_rest_of_a_cell_is_not_translated_alone(blocks):
    rows = (("Open the upper", "2 s", "8 s"), ("Close the lower", "3 s", "9 s"))
    page = ""
    for n, (name, low, high) in enumerate(rows):
        y = 170 - 30 * n
        page += show(name, 20, y) + show("valve by hand", 20, y - 11)
        page += show(low, 150, y) + show(high, 220, y)
    assert translated(blocks(page)) == []


def test_a_sentence_in_a_cell_is_one_text(blocks):
    lines = ("Hold time of the", "valve. After this time, the", "pump starts")
    page = column(lines, 20, 172) + "".join(bar(15, 285, y) for y in (185, 140, 120))
    page += "".join(upright(x, 120, 185) for x in (15, 200, 284.5))
    page += show("Time between two starts of it", 20, 128) + show("2 s", 205, 170)
    assert " ".join(lines) in translated(blocks(page))


def test_a_text_with_half_a_fraction_is_kept(blocks):
    start = 20 + width("Flow = ")
    page = show("Flow = 3 on a good day", 20, 100) + bar(start, start + width("3"), 97)
    assert translated(blocks(page)) == ["Flow = 3 on a good day"]
    assert translated(blocks(page + show("5", start, 88))) == []


@pytest.mark.parametrize("above", ["speed", "3.2 flow"])
@pytest.mark.parametrize("below", ["d", "2 d"])
def test_the_lower_half_of_a_fraction_is_kept_with_the_text_below(blocks, above, below):
    page = show(above, 112, 123) + bar(110, 114 + width(above), 120)
    x = 110 + (width(above) - width(below)) / 2
    page += show(below, x, 111) + small("2", x + width(below) + 0.3, 114.5)
    page += show("in a tank", x, 102)
    assert translated(blocks(page)) in ([], ["in a tank"])


@pytest.mark.parametrize("rest", ["S\n", "140 117 m 145 117 l S\n"])
def test_a_small_number_on_a_fraction_bar_is_no_note(blocks, rest):
    """It stands close to the line of the formula, and the text below is not a part of it."""
    page = show("f(x) =", 98 - width("f(x) ="), 116) + show("\327 K", 115, 116)
    page += small("12", 103.2, 122) + "100 120 m 113 120 l " + rest
    page += show("d", 102, 111) + small("2", 107.3, 114.5) + show("where d is it", 102, 100)
    assert translated(blocks(page)) in ([], ["where d is it"])


def test_a_line_under_a_title_is_no_fraction(blocks):
    first, title = "Open the valve by hand and wait for it", "Start"
    page = show(title + " the pump only with water in it and", 20, 100)
    page += show(first, 20, 87) + bar(20, 20 + width(title), 96.2)
    assert len(translated(blocks(page))) == 1


def test_a_drawn_list_marker_is_no_part_of_a_formula(blocks):
    page = show("- Open the valve by hand before the start", 20, 100)
    page += "21 105 m 23 101 l S\n"
    assert len(translated(blocks(page))) == 1


def test_a_wide_fraction_with_a_bar_like_an_underline_is_kept(blocks):
    text, above = "1. Flow = ", "speed of water"
    start = 20 + width(text)
    page = show(text + above + " in the tank at the start", 20, 100)
    page += bar(start, start + width(above), 98) + show("area", start + width(above) / 2 - 9, 88)
    assert translated(blocks(page)) == []


def small(text, x, y):
    return f"BT /F1 6 Tf {x} {y} Td ({text}) Tj ET\n"


@pytest.mark.parametrize("number", ["1", "[3]", "[16, 31]"])
def test_the_number_of_a_note_moves_with_the_sentence(blocks, number):
    before, after = "Open the valve", "by hand and wait for the water"
    x = 20 + width(before) + 3.4
    page = show(before, 20, 100) + small(number, x, 103.8)
    page += show(after, x + 0.6 * width(number) + 3, 100)
    [text] = blocks(page)
    assert not text.keep


def test_the_number_of_a_row_in_the_next_column_is_no_note(blocks):
    page = column(TEXT, 20, 180)
    page += small("25", 20 + width(TEXT[0]) + 4, 183.5) + show("end", 40 + width(TEXT[0]), 183.5)
    assert " ".join(TEXT) in translated(blocks(page))


def test_the_number_before_a_note_keeps_no_text(blocks):
    page = small("1", 20, 103.5) + show("Open the valve by hand and wait for the", 26, 100)
    page += show("water in the tank.", 20, 90)
    page += small("2", 20, 83.5) + show("Close the valve by hand after the start", 26, 80)
    assert len(translated(blocks(page))) == 2


def test_a_sentence_in_a_table_without_upright_lines_stays_whole(blocks):
    names = ("Name of the part", "Close the lower valve of the", "TANK", "Open the upper valve")
    page = "".join(bar(15, 285, y) for y in (184, 162, 124, 104))
    for name, y in zip(names, (170, 148, 136, 110), strict=True):
        page += show(name, 20, y)
        page += show("2 s", 200, y) + show("8 s", 250, y) if name != "TANK" else ""
    assert translated(blocks(page)) == ["Open the upper valve"]


def test_the_last_word_in_the_middle_of_a_cell_is_translated_too(blocks):
    lines = ("Open the valve by hand and wait for", "the water in the tank, and then", "stop")
    page = "".join(bar(15, 285, y) for y in (182, 138, 118))
    page += "".join(upright(x, 118, 182) for x in (15, 200, 284.5)) + show("2 s", 205, 170)
    page += "".join(show(x, 107 - width(x) / 2, 170 - 11 * n) for n, x in enumerate(lines))
    page += show("Time between two starts of it", 20, 126)
    found = " ".join(translated(blocks(page)))
    assert "tank" in found and "stop" in found


@pytest.mark.parametrize(
    "lines",
    [
        ("Hold time", "of the valve after which the pump is", "ready to start again by itself"),
        ("Without a filter the flow depends on", "t_set; when it is on, the flow is", "always 20"),
    ],
)
def test_a_sentence_with_a_cell_for_each_line_stays_whole(blocks, lines):
    page = "".join(show(line, 20, 170 - 13 * n) for n, line in enumerate(lines))
    page += "".join(bar(15, 285, y) for y in (182, 167, 154, 138))
    page += "".join(upright(x, 138, 182) for x in (15, 200, 284.5)) + show("2 s", 205, 170)
    assert translated(blocks(page)) == []


@pytest.mark.parametrize("room", [4, 10])
def test_a_sentence_in_a_column_close_to_the_next_one_stays_whole(blocks, room):
    x, page = 20 + width("P1") + room, ""
    for n, (name, text) in enumerate((("P1", "Open the upper"), ("P2", "Close the lower"))):
        y = 170 - 22 * n
        page += show(name, 20, y) + show(text, x, y) + show("valve by hand", x, y - 11)
        page += show("2 s", 150, y) + show("8 s", 220, y)
    assert translated(blocks(page)) == []
