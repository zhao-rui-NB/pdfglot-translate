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
    ],
)
def test_codes_with_their_meanings_stay_apart(blocks, entries):
    page = "".join(show(entry, 20, 170 - 12 * n) for n, entry in enumerate(entries))
    assert translated(blocks(page)) == list(entries)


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
