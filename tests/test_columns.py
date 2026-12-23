"""Pages like those of a report: text close to a table, stretched lines, underlines, amounts."""

import pdfplumber
import pytest
from pdfminer.fontmetrics import FONT_METRICS

from pdfglot.answers import find_problem, fix_amounts, wrong_amounts
from pdfglot.languages import LANGUAGES
from pdfglot.pipeline import inspect, translate

WIDTHS = FONT_METRICS["Helvetica"][1]


def width(text, size=9):
    return sum(WIDTHS[letter] for letter in text) * size / 1000


def show(text, x, y, size=9):
    text = text.replace("(", r"\(").replace(")", r"\)")
    return f"BT /F1 {size} Tf {x:.2f} {y} Td ({text}) Tj ET\n"


def justified(lines, x, y, x1, size=9):
    """Every line but the last one reaches from ``x`` to ``x1``, however few words it has."""
    page = ""
    for number, line in enumerate(lines):
        words, at = line.split(), x
        room = (x1 - x - sum(width(word, size) for word in words)) / max(len(words) - 1, 1)
        space = width(" ", size) if number == len(lines) - 1 else room
        for word in words:
            page += show(word, at, y - 12 * number, size)
            at += width(word, size) + space
    return page


TEXT = [
    "The board measures its own",
    "temperature seven",
    "times in every second and",
    "keeps the largest value.",
]


@pytest.fixture
def blocks(make_pdf, tmp_path):
    def recognise(page):
        found = inspect(make_pdf(page), tmp_path / "marked.pdf")[0].blocks
        return [block for block in found if block.source or block.kind == "table"]

    return recognise


def test_text_close_to_a_table(blocks):
    """Text and table have the same baselines, and between them is less than a wide gap."""
    lines = [
        "The board measures its own",
        "temperature in every second",
        "of the day and keeps only",
        "the largest value.",
    ]
    page = justified(lines, 20, 150, 140)
    for row, label in enumerate(("Mode", "Slow", "Fast", "Idle")):
        y = 150 - 12 * row
        page += show(label, 150, y) + show(str(row + 3), 215, y)
        page += f"146 {y - 3} 114 0.5 re f\n"
    page += "146 159.5 114 0.5 re f\n"
    for x in (146, 205, 260):
        page += f"{x} 111 0.5 49 re f\n"
    texts = [block.source for block in blocks(page) if block.kind == "paragraph"]
    assert texts == [" ".join(lines)]


def test_a_line_with_very_wide_spaces(blocks):
    [block] = blocks(justified(TEXT, 20, 150, 145))
    assert block.source == " ".join(TEXT)


def test_lines_of_a_chart_do_not_cut_words(blocks):
    page = show("Set this value before the first start of the board.", 20, 100)
    x = 20 + width("Set this val")
    [block] = blocks(page + f"{x:.2f} 60 0.4 90 re f\n")
    assert block.source == "Set this value before the first start of the board."


UNDERLINED = "Read the large manual"
START = 20 + width("Read the ")
END = START + width("large manual")


def test_an_underline_moves_with_its_words(make_pdf, tmp_path, server):
    page = show(UNDERLINED + " before you connect the board.", 20, 100)
    page += f"{START:.2f} 98.2 {END - START:.2f} 0.6 re f\n"
    source, target = make_pdf(page), tmp_path / "out.pdf"
    [block] = inspect(source, tmp_path / "marked.pdf")[0].blocks
    assert block.source == "Read the <b1>large manual</b1> before you connect the board."
    translate(source, target, settings=server.settings, bilingual=False)
    with pdfplumber.open(target) as pdf:
        [bar] = [r for r in pdf.pages[0].rects if r["height"] < 1]
    assert bar["x0"] != pytest.approx(START, abs=1) or bar["x1"] != pytest.approx(END, abs=1)


def test_a_bar_over_a_name_is_no_underline(blocks):
    """It belongs to the line below, although it is close to the line above."""
    page = show("The pin is low while the board starts, and", 20, 100)
    page += show("RST/NMI has to be high after that.", 20, 90.5)
    page += f"20 98.4 {width('RST'):.2f} 0.5 re f\n"
    assert not any(block.underlines for block in blocks(page))


def test_a_centred_title_stays_centred(make_pdf, tmp_path, server):
    title = "The new board for small rooms"
    text = [
        "The board measures the temperature of the room and keeps the",
        "largest value of the day until somebody reads it from there or",
        "until the battery is empty.",
    ]
    page = show(title, 150 - width(title, 12) / 2, 170, 12) + justified(text, 20, 140, 280)
    source, target = make_pdf(page), tmp_path / "out.pdf"
    translate(source, target, settings=server.settings, bilingual=False)
    with pdfplumber.open(target) as pdf:
        line = [c for c in pdf.pages[0].chars if c["size"] > 10]
    middle = (min(c["x0"] for c in line) + max(c["x1"] for c in line)) / 2
    assert middle == pytest.approx(150, abs=3)
    assert max(c["x1"] for c in line) - min(c["x0"] for c in line) < width(title, 12) - 20


@pytest.mark.parametrize(
    ("first", "second"),
    [("anna@example.com", "bernd@example.com"), ("Numbers and codes:", "First number:")],
)
def test_short_lines_that_belong_to_nobody(blocks, first, second):
    assert len(blocks(show(first, 20, 150) + show(second, 20, 138))) == 2


def test_a_raised_number_before_a_note(blocks):
    page = show("(1)", 20, 103, 5) + show("The first note is about the pins.", 34, 100, 7)
    page += show("(2)", 20, 93, 5) + show("The second note is about the clock.", 34, 90, 7)
    texts = [block.source for block in blocks(page) if not block.keep]
    assert texts == ["The first note is about the pins.", "The second note is about the clock."]


@pytest.mark.parametrize(
    ("source", "answer", "fixed"),
    [
        ("Sales were NT$2.50 billion.", "營收為 NT$2.50 億。", "營收為 NT$2.50 十億。"),
        ("Sales were US$7 million.", "營收為 US$7 百萬。", "營收為 US$7 百萬。"),
        ("It cost 3 trillion.", "花了 3 trillion。", "花了 3 兆。"),
        ("It lasts 10 million cycles.", "可用 10 萬次。", "可用 10 百萬次。"),
    ],
)
def test_units_of_large_amounts(source, answer, fixed):
    assert fix_amounts(source, answer) == fixed
    assert not wrong_amounts(source, fixed)


def test_units_in_simplified_chinese():
    assert fix_amounts("It cost 3 trillion.", "花了 3 亿。", LANGUAGES["zh-CN"]) == "花了 3 万亿。"


@pytest.mark.parametrize(
    ("answer", "ok"),
    [
        ("營收為 NT$2.50 十億。", True),
        ("營收為 2.50 十億新台幣。", True),
        ("營收為 NT$2.50 十億美元。", False),
        ("營收為 NT 百億 2.50 美元。", False),
        ("營收為 NT$2.50。", False),
    ],
)
def test_wrong_amounts_are_noticed(answer, ok):
    assert (find_problem("Sales were NT$2.50 billion.", answer) is None) == ok
