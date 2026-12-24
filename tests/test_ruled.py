"""Tables and algorithms between level lines, code, names and text that nobody can see."""

import pytest
from pikepdf import Array, Dictionary, Name, String

from pdfglot.analyze import plain_source
from pdfglot.answers import contains
from pdfglot.document import Document
from pdfglot.lines import is_unfinished
from pdfglot.model import Keep
from test_alignment import WIDE
from test_formulas import bar, show


@pytest.fixture
def blocks(make_pdf):
    def recognise(page, prepare=None):
        with Document(make_pdf(page, prepare=prepare)) as document:
            return document.recognise(1).blocks

    return recognise


def rows(*texts, y=150, columns=(30, 110, 160, 210)):
    return "".join(
        show(text, x, y - 12 * number)
        for number, row in enumerate(texts)
        for text, x in zip(row, columns, strict=False)
    )


def kept(found, text):
    """Why the block with this text is kept, or None if it is translated."""
    return next(
        block.keep for block in found if text in " ".join(line.text for line in block.lines)
    )


HEAD = rows(("Pump", "Best", "Worst", "Mean"))
BODY = rows(("Small", "1.2", "3.4", "2.2"), ("Large", "2.2", "5.4", "3.1"), y=134)


def test_a_table_with_level_lines_keeps_its_head(blocks):
    page = HEAD + BODY + bar(28, 250, 162) + bar(28, 250, 145) + bar(28, 250, 118)
    assert kept(blocks(page), "Best") == Keep.COLUMNS


def test_long_texts_between_lines_are_translated(blocks):
    text = "The pump starts as soon as the pressure falls below the limit."
    page = HEAD + show(text, 30, 132, 7) + bar(28, 250, 162) + bar(28, 250, 145) + bar(28, 250, 118)
    assert kept(blocks(page), "starts") is None


@pytest.mark.parametrize(
    ("last", "keep"), [("Mean", Keep.COLUMNS), ("Mean pressure of the tank", None)]
)
def test_names_between_two_lines_are_the_head_of_a_table(blocks, last, keep):
    page = rows(("Pump", "Best", "Worst", last)) + bar(28, 290, 162) + bar(28, 290, 145)
    assert kept(blocks(page), "Mean") == keep


def test_every_description_between_lines_stays_in_its_row(blocks):
    page = HEAD + rows(("A1", "Moved the small pump"), ("B2", "Closed the second valve"), y=134)
    found = blocks(page + bar(28, 250, 162) + bar(28, 250, 145) + bar(28, 250, 118))
    cells = [block.source for block in found if block.kind == "cell"]
    assert cells == ["Moved the small pump", "Closed the second valve"]
    assert kept(found, "Best") == kept(found, "A1") == Keep.COLUMNS


def test_an_algorithm_is_kept_and_its_title_translated(blocks):
    steps = rows(("Require: size of the tank",), ("wait for the pump",), ("return",), y=134)
    page = show("Algorithm 1 How to fill a tank", 30, 150) + steps
    found = blocks(page + bar(28, 250, 162) + bar(28, 250, 145) + bar(28, 250, 104))
    assert kept(found, "Algorithm") is None
    assert kept(found, "wait") == kept(found, "return") == Keep.PROGRAM


def one_width(widths):
    def prepare(pdf, page):
        page.obj.Resources.Font.F2 = Dictionary(
            Type=Name.Font,
            Subtype=Name.TrueType,
            BaseFont=Name("/ABCDEF+Plain"),
            FirstChar=32,
            LastChar=126,
            Widths=Array(widths),
            Encoding=Name.WinAnsiEncoding,
            FontDescriptor=Dictionary(Type=Name.FontDescriptor, FontName=Name.Plain, Flags=32),
        )

    return prepare


@pytest.mark.parametrize(
    ("widths", "keep"), [([500] * 95, Keep.PROGRAM), ([400 + n for n in range(95)], None)]
)
def test_letters_of_one_width_are_code(blocks, widths, keep):
    code = "".join(
        f"BT /F2 9 Tf 30 {150 - 12 * n} Td ({line}) Tj ET\n"
        for n, line in enumerate(("open the valve now", "close the valve"))
    )
    assert kept(blocks(code, one_width(widths)), "open") == keep


def test_text_below_a_later_box_is_not_translated(blocks):
    hidden = show("The old title of this page", 30, 150)
    box = "1 g 20 140 260 24 re f 0 g\n"
    found = blocks(hidden + box + show("How to use the pump", 32, 148))
    assert [block.source for block in found if block.source] == ["How to use the pump"]


def test_clipped_text_is_not_seen_although_other_text_stands_there(blocks):
    clipped = "q 0 0 5 5 re W n " + show("The old title", 32, 146) + "Q "
    found = blocks(clipped + show("How to use the pump", 30, 150))
    assert [block.source for block in found if block.source] == ["How to use the pump"]


def test_text_below_the_same_text_is_removed_with_it(blocks):
    [block] = blocks(show("How to use the pump", 30, 150) * 2)
    assert block.source == "How to use the pump"


def test_a_large_word_in_small_letters_is_a_name(blocks):
    text = show("This register holds the state of the pump", 30, 120)
    page = "BT /F2 14 Tf 30 150 Td (pstatus) Tj ET\n" + text

    def bold(pdf, page):
        font = Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name("/Helvetica-Bold"))
        page.obj.Resources.Font.F2 = font

    assert kept(blocks(page, bold), "pstatus") == Keep.CODE


@pytest.mark.parametrize(
    ("text", "keep"),
    [("ACCEPTABLE", None), ("REQUIREMENT", None), ("PULL", Keep.CODE), ("PRIMASK", Keep.CODE)],
)
def test_long_words_with_an_english_ending_are_translated(blocks, text, keep):
    page = show(text, 30, 150) + show("This is how the pump should look", 30, 100)
    assert kept(blocks(page), text) == keep


def test_the_number_at_an_axis_is_not_a_part_of_the_title(blocks):
    page = show("Pressure of the pump and speed", 60, 150) + show("15", 45, 140)
    assert "Pressure of the pump and speed" in [block.source for block in blocks(page)]


def test_links_to_different_pages_stay_apart(blocks):
    def links(pdf, page):
        page.obj.Annots = Array(
            pdf.make_indirect(
                Dictionary(
                    Type=Name.Annot,
                    Subtype=Name.Link,
                    Rect=Array([x0, 145, x1, 160]),
                    A=Dictionary(S=Name.URI, URI=String(f"https://example.com/{x0}")),
                )
            )
            for x0, x1 in ((30, 72), (80, 122))
        )

    page = show("Contact us", 30, 150) + show("Free parts", 81, 150)
    assert {plain_source(x) for x in blocks(page, links)} == {"Contact us", "Free parts"}


def test_a_paragraph_with_a_number_goes_on_below_it(blocks):
    lines = "1.2.1", "The pump has to stop as soon as the tank of the"
    page = show(lines[0], 20, 150) + show(lines[1], 50, 150) + show("House is full again.", 20, 139)
    [block] = blocks(page)
    assert block.source.endswith("tank of the House is full again.")


def test_both_lines_of_a_centred_caption_are_joined(blocks):
    page = show("Table 2. Pressure of the small pumps and the", 50, 150) + show("Tanks", 126, 139)
    assert blocks(page)[0].source.endswith("the Tanks")


def test_a_long_line_goes_on_below_unless_something_stands_behind_it(blocks):
    page = show("The pump runs if the tank is low", 20, 150) + show("and stops then.", 20, 139)
    [joined, beside, _] = blocks(page + show("(tank)", 200, 150) + WIDE)
    assert joined.source == "The pump runs if the tank is low and stops then."
    assert is_unfinished(*joined.lines, joined.lines)
    assert not is_unfinished(*joined.lines, [*joined.lines, *beside.lines])


def test_effective_values_keep_their_unit():
    assert contains("電壓為 100 Vrms", "100 Vrms")
    assert not contains("電壓為 100 歐姆", "100 Vrms")
