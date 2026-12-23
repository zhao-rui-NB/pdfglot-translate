"""Tables of contents: titles are translated; numbers, dots, pages and links stay."""

import re

import pdfplumber
import pikepdf
import pytest
from pdfminer.fontmetrics import FONT_METRICS
from pikepdf import Array, Dictionary, Name

from pdfglot.document import Document
from pdfglot.font import Fonts
from pdfglot.languages import LANGUAGES

WIDTHS = FONT_METRICS["Helvetica"][1]
RIGHT = 280
CHAPTERS = ["Overview", "Power supply", "Reading the sensor", "Clock settings", "Error codes"]


def width(text, size=9):
    return sum(WIDTHS[letter] for letter in text) * size / 1000


def show(text, x, y, size=9):
    text = text.replace("(", r"\(").replace(")", r"\)")
    return f"BT /F1 {size} Tf {x:.2f} {y} Td ({text}) Tj ET\n"


def row(title, page, y, x=20, dots=True):
    """The page number ends at the right edge, and the dots fill the room before it."""
    page, start = str(page), x + width(title) + 3
    line = show(title, x, y) + show(page, RIGHT - width(page), y)
    count = int((RIGHT - width(page) - 3 - start) / width(".")) if dots else 0
    return line + (show("." * count, RIGHT - width(page) - 3 - count * width("."), y))


def contents(dots=True, number="{}.1 "):
    return "".join(
        row(number.format(n) + title, 3 * n, 180 - 14 * n, dots=dots)
        for n, title in enumerate(CHAPTERS, 1)
    )


@pytest.fixture
def titles(make_pdf):
    def recognise(page):
        with Document(make_pdf(page)) as document:
            blocks = document.recognise(1, LANGUAGES["en"]).blocks
        return [block for block in blocks if block.leader]

    return recognise


@pytest.fixture
def written(make_pdf, tmp_path):
    """Return a function that writes the same translation for each title of a page."""

    def write(page, answer, prepare=None):
        target = tmp_path / "output.pdf"
        with Document(make_pdf(page, prepare=prepare)) as document:
            result = document.recognise(1, LANGUAGES["en"])
            for block in result.blocks:
                if block.leader and not block.keep:
                    block.translation = [(answer, block.base)]
                elif not block.keep:
                    block.problem = "not part of this test"
            document.write([result], target, Fonts(), bilingual=False)
        assert not result.damaged
        assert not [b.problem for b in result.blocks if b.leader and b.problem]
        with pdfplumber.open(target) as pdf:
            return pdf.pages[0].chars

    return write


def numbers(chars):
    """The page numbers at the right edge."""
    return [c["text"] for c in chars if c["text"].isdigit() and c["x1"] > RIGHT - 1]


@pytest.mark.parametrize("dots", [True, False])
def test_only_the_titles_are_translated(titles, dots):
    found = titles(contents(dots))
    assert [block.source for block in found] == CHAPTERS
    assert ["".join(g.text for g in b.leader.number) for b in found][:2] == ["1.1", "2.1"]


@pytest.mark.parametrize("answer", ["說明", "這個標題的譯文比原本的英文還要長很多個字"])
def test_the_dots_reach_from_the_title_to_the_page(written, answer):
    chars = written(contents(), answer)
    assert numbers(chars) == ["3", "6", "9", "2", "5"]
    for n in range(1, 6):
        line = [c for c in chars if abs(c["bottom"] - (200 - 180 + 14 * n)) < 6]
        end = max(c["x1"] for c in line if c["text"] == answer[-1])
        dots = sorted(c["x0"] for c in line if c["text"] == "." and c["x0"] > 40)
        assert 0 < dots[0] - end < 9 and dots[-1] > RIGHT - 20
        assert max(b - a for a, b in zip(dots, dots[1:], strict=False)) < 1.1 * width(".")


def test_a_title_of_two_lines(titles, written):
    page = contents() + show("6.1 Measuring the temperature of the board in every", 20, 82)
    page += row("second", 16, 71, x=35)
    assert titles(page)[-1].source == ("Measuring the temperature of the board in every second")
    chars = written(page, "說明")
    number = next(c for c in chars if c["text"] == "6" and c["x0"] < 30)
    page_number = [c for c in chars if c["x1"] > RIGHT - 1][-1]
    assert abs(number["bottom"] - page_number["bottom"]) < 1  # both in the last line


def test_a_long_title_with_few_dots(titles):
    title = "Settings that are kept while the boards are all without power"
    line = row(title, 17, 90)
    assert re.search(r"\(\.{1,4}\) Tj", line)
    assert titles(contents() + line)[-1].source == title


def test_labels_keep_their_column(titles, written):
    page = "".join(
        show(f"Table {n}.", 20, 180 - 14 * n) + row(title, 3 * n, 180 - 14 * n, x=75)
        for n, title in enumerate(CHAPTERS, 1)
    )
    assert [b.source for b in titles(page)][:2] == ["Table 1. Overview", "Table 2. Power supply"]
    starts = [c["x0"] for c in written(page, "表 1. 說明") if c["text"] == "說"]
    assert len(starts) == 5 and all(abs(x - 75) < 1 for x in starts)


def test_dates_are_one_title(titles):
    page = contents() + row("14 June 2023", 16, 90)
    assert titles(page)[-1].source == "14 June 2023"


def test_rising_numbers_alone_are_no_contents(titles):
    """Names of pins with their numbers look the same, but nothing says that they are chapters."""
    names = ["Supply", "Ground", "Clock input", "Data output", "Reset"]
    page = "".join(row(name, n, 180 - 14 * n, dots=False) for n, name in enumerate(names, 1))
    assert not titles(page)


def test_short_titles_know_what_is_around_them(titles):
    first = titles(contents())[0]
    assert first.context == "Table of contents: Power supply; Reading the sensor; Clock settings"


def test_links_stay(make_pdf, written, tmp_path):
    def link(pdf, page):
        page.obj.Annots = Array(
            [
                pdf.make_indirect(
                    Dictionary(
                        Type=Name.Annot,
                        Subtype=Name.Link,
                        Rect=Array([20, 163, RIGHT, 175]),
                        Dest=Array([page.obj, Name.Fit]),
                    )
                )
            ]
        )

    written(contents(), "說明", prepare=link)
    with pikepdf.open(tmp_path / "output.pdf") as pdf:
        (kept,) = pdf.pages[0].Annots
        assert [float(v) for v in kept.Rect] == [20, 163, RIGHT, 175]


def found_titles(make_pdf, names):
    page = "".join(row(f"3.{n} {name}", 3 * n, 180 - 14 * n) for n, name in enumerate(names, 1))
    with Document(make_pdf(page)) as document:
        blocks = document.recognise(1, LANGUAGES["en"]).blocks
    return {b.source: b.keep for b in blocks if b.source}


def test_one_word_in_capitals_is_a_name(make_pdf):
    found = found_titles(
        make_pdf, ["Overview", "WAIT", "PUSH / PULL", "READ (0x84)", "Error codes"]
    )
    kept = [name for name, keep in found.items() if keep]
    assert kept == ["WAIT", "PUSH / PULL", "READ (0x84)"]


@pytest.mark.parametrize("other", ["ABSOLUTE MAXIMUM RATINGS", "FEATURES"])
def test_capitals_mean_nothing_where_all_headings_have_them(make_pdf, other):
    found = found_titles(make_pdf, [other, "OPERATION", "CLOCK SETTINGS", "PACKAGES", "RESET"])
    assert len(found) == 5 and not any(found.values())


def test_stressed_words_are_translated(make_pdf):
    assert not found_titles(make_pdf, ["Overview", "WARNING", "Error codes", "Clock", "Power"])[
        "WARNING"
    ]
