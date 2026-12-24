"""Close columns, rows with a value each, and drawings that are cut off at their frame."""

import pytest
from pdfminer.fontmetrics import FONT_METRICS

from pdfglot.document import Document
from test_formulas import bar, show

WIDTHS = FONT_METRICS["Helvetica"][1]
LEFT = (
    "The pump starts as soon as the",
    "pressure in the tank falls and it",
    "stops again when the water is",
    "back at the upper mark, or if the",
    "filter is blocked.",
)
RIGHT = (
    "A small valve keeps the water",
    "in the pipe while the pump is",
    "not running. Open it by hand",
    "before the tank is cleaned and",
    "close it afterwards.",
)


@pytest.fixture
def texts(make_pdf):
    def recognise(page):
        with Document(make_pdf(page)) as document:
            return [block.source for block in document.recognise(1).blocks if block.source]

    return recognise


def width(text, size=9):
    return sum(WIDTHS[letter] for letter in text) * size / 1000


def column(lines, x, y):
    return "".join(show(line, x, y - 11 * n) for n, line in enumerate(lines))


@pytest.mark.parametrize("lower", [0, 3])
def test_close_columns_are_read_one_after_the_other(texts, lower):
    right = 20 + max(map(width, LEFT)) + 6
    page = column(LEFT, 20, 150) + column(RIGHT, right, 150 - lower)
    assert sorted(texts(page)) == sorted([" ".join(LEFT), " ".join(RIGHT)])


def test_a_marker_is_no_column(texts):
    lines = [f"Valve {name} opens before the pump" for name in ("one", "two", "three", "four")]
    page = "".join(
        show("\x95", 20, 150 - 11 * n) + show(line, 32, 150 - 11 * n)
        for n, line in enumerate(lines)
    )
    assert texts(page) == lines


def test_an_item_after_an_angle_goes_on_in_the_next_line(texts):
    page = show(">", 20, 150) + show("The pump starts as soon as the pressure falls", 32, 150)
    page += show("below the limit of the tank.", 32, 139)
    page += show(">", 20, 128) + show("The valve closes.", 32, 128)
    assert texts(page) == [
        "The pump starts as soon as the pressure falls below the limit of the tank.",
        "The valve closes.",
    ]


NAMES = ("Lowest pressure", "Highest pressure", "Time to empty")


def test_every_row_with_a_value_is_a_text_of_its_own(texts):
    page = column(NAMES, 20, 150) + column(("20 kPa", "90 kPa", "15 min"), 130, 150)
    assert set(NAMES) <= set(texts(page))


def test_a_name_in_two_lines_beside_one_value_stays_together(texts):
    page = column(("Time within the range of", "the highest pressure"), 20, 150)
    page += show("20 seconds", 180, 150) + show("at most", 180, 139)
    assert "Time within the range of the highest pressure" in texts(page)


def test_a_line_between_the_values_does_not_divide_the_name(texts):
    names = column(("Current of the small", "Pump and its valve"), 20, 150)
    page = names + column(("3 V", "5 V"), 130, 150)
    assert "Current of the small" in texts(page)
    assert "Current of the small Pump and its valve" in texts(page + bar(125, 150, 147))


def test_a_code_does_not_end_the_text_above(texts):
    page = show("Only used while the pump is running", 20, 150)
    page += show("0", 20, 139) + show("Closed", 100, 139)
    page += show("1", 20, 128) + show("Open", 100, 128)
    assert "Only used while the pump is running" in texts(page)


def test_a_drawing_ends_at_its_frame(make_pdf):
    bars = "".join(f"{60 + 20 * n} -900 8 {1000 + 8 * n} re f " for n in range(7))
    page = f"q 40 90 200 90 re W n 0.5 g {bars} Q 0 g " + show("Figure 1: Water level", 60, 70)
    with Document(make_pdf(page)) as document:
        blocks = document.recognise(1).blocks
    caption = next(block for block in blocks if block.source.startswith("Figure"))
    assert caption.keep is None
