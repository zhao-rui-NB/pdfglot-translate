"""Running text is found first. Tables, drawings and the ends of lines are judged by it."""

import pytest

from pdfglot.document import Document
from test_formulas import bar, show
from test_regions import LEFT, RIGHT, column, width

TEXT = (
    "The pump starts as soon as the pressure in the",
    "tank falls below the lower mark, and it stops",
    "again when the water is back at the upper mark,",
    "or if the filter in front of the valve is blocked.",
)


@pytest.fixture
def blocks(make_pdf):
    def recognise(page):
        with Document(make_pdf(page)) as document:
            return document.recognise(1).blocks

    return recognise


def translated(blocks):
    return [block.source for block in blocks if block.source and not block.keep]


def upright(x, y0, y1):
    return f"{x} {y0} 0.5 {y1 - y0} re f\n"


def test_short_lines_with_room_behind_them_stay_apart(blocks):
    page = column(TEXT, 20, 180) + column(("Clean the filter", "Open the valve"), 20, 120)
    assert translated(blocks(page)) == [" ".join(TEXT), "Clean the filter", "Open the valve"]


def test_text_in_a_frame_with_drawings_is_translated(blocks):
    signs = "".join(f"{20 + 30 * n} {45 + 6 * n} 20 {40 - 6 * n} re f " for n in range(6))
    frame = "15 40 280 150 re S 15 110 m 295 110 l S 20 100 m 260 60 l 280 90 l S "
    page = frame + signs + column(TEXT, 20, 170)
    page += "".join(show("Tank", 22 + 40 * n, 118, 6) for n in range(6))
    assert " ".join(TEXT) in " ".join(translated(blocks(page)))


def test_the_number_of_an_equation_does_not_end_a_column(blocks):
    right = 20 + max(map(width, LEFT)) + 6
    page = column(LEFT, 20, 180) + column(RIGHT, right, 180)
    page += show("p = 3 x", 40, 118) + show("(1)", right - 6 - width("(1)"), 118)
    page += show("The mark is set by hand", 20, 105) + show("Then the valve closes", right, 118)
    found = translated(blocks(page))
    assert " ".join(LEFT) in found
    assert "Then the valve closes" in found
    assert "The mark is set by hand" in found


def test_outer_columns_without_a_line_at_the_side_belong_to_the_table(blocks):
    page = bar(20, 280, 180) + bar(20, 280, 120)
    page += "".join(upright(x, 120, 180) for x in (100, 145, 190))
    for n, row in enumerate(("Tank size", "Pump type", "Valve type")):
        y = 166 - 20 * n
        page += show(row, 25, y) + show("Small", 105, y) + show("Large", 150, y)
        page += show("Clean by hand", 200, y)
    assert translated(blocks(page)) == []


def test_a_marker_of_the_next_column_begins_a_line(blocks):
    left = ("Starts again", "Stops by hand", "Stops as soon as the tank is full", "Runs all day")
    right = ("Opens by hand", "Closes after use", "Keeps the water in", "Needs no oil")
    second = 30 + width(left[2])
    page = column(["\x95"] * 4, 20, 170) + column(left, 28, 170)
    page += column(["\x95"] * 4, second, 170) + column(right, second + 8, 170)
    assert sorted(translated(blocks(page))) == sorted(left + right)


def test_a_translation_stays_beside_a_picture(blocks):
    narrow = ("The pump starts as soon as the water", "in the tank falls below the mark, so it")
    page = column(narrow, 20, 170) + column(TEXT[1:3], 20, 148)
    page += show("Pump", 194, 165, 7)
    [text] = [b for b in blocks(page) if b.source.startswith("The pump")]
    assert text.space[2] <= 194
