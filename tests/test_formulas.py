"""Formulas with fractions stay whole, and names keep their subscripts in a translation."""

import pdfplumber
import pytest

from pdfglot.document import Document
from pdfglot.font import Fonts
from pdfglot.languages import LANGUAGES
from pdfglot.model import Keep
from pdfglot.translate import split_spans


def show(text, x, y, size=9):
    text = text.replace("(", r"\(").replace(")", r"\)")
    return f"BT /F1 {size} Tf {x} {y} Td ({text}) Tj ET\n"


def bar(x0, x1, y):
    return f"{x0} {y} {x1 - x0} 0.5 re f\n"


def name(x, y):
    """V with a small and lower OUT."""
    return show("V", x, y) + show("OUT", x + 6, y - 2, 6)


SENTENCE = show("The limit of the output follows from this formula:", 20, 170)
FORMULA = (
    show("R <", 60, 120)
    + show("T", 97, 126)
    + bar(80, 120, 122)
    + show("f x C x 2", 81, 112)
    + show("- S", 124, 120)
)


@pytest.fixture
def blocks(make_pdf):
    def recognise(page):
        with Document(make_pdf(page)) as document:
            return document.recognise(1, LANGUAGES["en"]).blocks

    return recognise


def test_a_fraction_is_one_formula(blocks):
    sentence, formula = blocks(SENTENCE + FORMULA)
    assert sentence.keep is None
    assert formula.keep is Keep.FORMULA
    assert {line.text for line in formula.lines} == {"R <", "T", "f x C x 2", "- S"}


@pytest.mark.parametrize(
    "page",
    [
        # Rows of a table with only horizontal lines
        show("Supply voltage", 20, 126) + bar(20, 280, 122) + show("Output = 5 V", 20, 112),
        # A heading between two rules
        bar(20, 280, 140) + show("Clock settings", 20, 126) + bar(20, 280, 122),
        # An underlined word in a sentence
        show("Please read the manual first.", 20, 126) + bar(75, 105, 124),
    ],
)
def test_other_lines_are_no_fractions(blocks, page):
    assert all(block.keep is not Keep.FORMULA for block in blocks(page))


def test_a_drawn_equals_sign_is_not_needed(blocks):
    page = name(92, 126) + bar(88, 115, 121) + show("R2", 95, 111)
    assert [block.keep for block in blocks(page)] == [Keep.FORMULA]


@pytest.fixture
def letters(make_pdf, tmp_path):
    """Return a function that writes a translation and reads its letters with their sizes."""

    def write(page, answer):
        target = tmp_path / "output.pdf"
        with Document(make_pdf(page)) as document:
            result = document.recognise(1, LANGUAGES["en"])
            for block in result.blocks:
                if block.keep is None:
                    block.translation = split_spans(answer, block)
            document.write([result], target, Fonts(LANGUAGES["zh-TW"].fonts), bilingual=False)
        with pdfplumber.open(target) as pdf:
            return [(c["text"], round(c["size"])) for c in pdf.pages[0].chars if c["text"] != " "]

    return write


SUBSCRIPT = (
    show("The regulator lowers", 20, 120) + name(108, 120) + show("when it is hot.", 130, 120)
)


def test_a_name_keeps_its_subscript(letters):
    found = letters(SUBSCRIPT, "過熱時穩壓器會降低 VOUT。")
    assert [size for text, size in found if text in "OUT"] == [6, 6, 6]
    assert ("V", 9) in found and ("熱", 9) in found


def test_part_of_another_name_is_left_alone(letters):
    found = letters(SUBSCRIPT, "過熱時穩壓器會降低 VOUT2。")
    assert [size for text, size in found if text in "OUT"] == [9, 9, 9]


def test_a_name_with_and_without_subscript_is_left_alone(blocks):
    (block,) = blocks(SUBSCRIPT + show("Then VOUT rises again to the old value.", 20, 109))
    assert "VOUT" in block.source and not block.names
