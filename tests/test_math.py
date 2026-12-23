"""Mathematical signs, and formulas in the middle of a sentence."""

import pytest
from pikepdf import Dictionary, Name

from pdfglot.document import Document
from pdfglot.markup import is_formula, is_syntax
from pdfglot.model import Keep
from pdfglot.tex import read_sign
from pdfglot.translate import Translator, split_sentences
from test_formulas import bar, show


def add_symbols(pdf, page):
    page.obj.Resources.Font[Name("/F4")] = Dictionary(
        Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Symbol
    )


@pytest.fixture
def blocks(make_pdf):
    def recognise(page):
        with Document(make_pdf(page, prepare=add_symbols)) as document:
            return document.recognise(1).blocks

    return recognise


def stacks(block):
    return [span for span in block.spans.values() if span.stack]


def test_letters_of_the_symbol_font_are_signs(blocks):
    page = """BT /F1 9 Tf 20 150 Td (Wait for at least 300 ) Tj /F4 9 Tf (m) Tj
    /F1 9 Tf (s before the next start.) Tj ET"""
    [block] = blocks(page)
    assert block.source.replace("μ", "µ") == "Wait for at least 300 µs before the next start."


def test_tex_fonts_have_signs_at_the_places_of_letters():
    assert read_sign("ABCDEF+CMSY10", b"\x00", "\x00")[0] in "-−"
    assert read_sign("ABCDEF+CMSY10", b"\x70", "p")[0] == "√"
    assert read_sign("Helvetica", b"p", "p") is None


def test_a_fraction_in_a_sentence_moves_as_one_piece(blocks):
    page = (
        show("The gain is", 20, 120)
        + show("a", 76, 126)
        + bar(74, 84, 122.5)
        + show("b", 76, 114)
        + show("for every input of this amplifier.", 90, 120)
    )
    [block] = blocks(page)
    assert block.source == "The gain is <x1/> for every input of this amplifier."
    [stack] = stacks(block)
    assert [glyph.text for glyph in stack.glyphs] == ["a", "b"]


@pytest.mark.parametrize(
    "text",
    ["end for", "end while", "3: end if", "procedure SWAP(a, b)", "function Next_Key(k)"],
)
def test_words_of_a_program_stay(text):
    assert is_syntax(text)


@pytest.mark.parametrize("text", ["end the program", "procedure of the test (see below)"])
def test_sentences_about_programs_do_not(text):
    assert not is_syntax(text)


def test_steps_of_a_program_have_their_own_lines(blocks):
    page = show("count := the first value of the list", 20, 150)
    page += show("limit := the last value of the list", 20, 139)
    assert len(blocks(page)) == 2


def test_an_index_belongs_to_its_name(blocks):
    page = show("The resistor R", 20, 120) + show("1", 78.5, 118, 6)
    page += show("limits the current of the lamp.", 85, 120)
    [block] = blocks(page)
    assert block.source == "The resistor R1 limits the current of the lamp."
    assert "R1" in block.names


def test_a_line_of_a_sum_is_a_formula(blocks):
    page = """BT /F1 9 Tf 20 150 Td (P = ) Tj /F4 9 Tf (\\345) Tj
    /F1 9 Tf ( all losses) Tj ET"""
    assert [block.keep for block in blocks(page)] == [Keep.FORMULA]


TWO = "The first sentence is about the pump. The second one is about e.g. Fig. 3 and the valve."


def test_sentences_are_not_cut_at_abbreviations():
    assert split_sentences(TWO) == [
        "The first sentence is about the pump.",
        "The second one is about e.g. Fig. 3 and the valve.",
    ]


def test_a_pair_of_tags_is_not_cut():
    text = "Look at <b1>the first part of it. Then the second</b1> part of the text."
    assert split_sentences(text) == [text]


def test_a_paragraph_that_fails_is_translated_by_sentences(server, monkeypatch):
    translator = Translator(server.settings)

    def reply(prompt):
        text = prompt.split("\n")[-1]
        if "pump" in text and "valve" in text:
            return text
        return "第一句說明泵。" if "pump" in text else "第二句說明 Fig. 3 和閥門。"

    monkeypatch.setattr(translator, "ask", reply)
    text, problem = translator.translate(TWO)
    assert problem is None
    assert text.replace(" ", "") == "第一句說明泵。第二句說明Fig.3和閥門。"


def test_a_decimal_comma_stays(server, monkeypatch):
    translator = Translator(server.settings)
    monkeypatch.setattr(translator, "ask", lambda prompt: "增益為 0、15，誤差很小。")
    text, _ = translator.translate("The gain is 0,15 and the error is small.")
    assert "0,15" in text


@pytest.mark.parametrize("text", ["Gain · Bit_Weight", "Vq = arg max SQNR"])
def test_names_in_a_formula_are_not_translated(text):
    assert is_formula(text)


def test_a_paragraph_beside_a_formula_is_no_table(blocks):
    page = "".join(
        show(line, 20, 150 - 11 * number)
        for number, line in enumerate(
            (
                "The sum of all the bits is the",
                "limit of the pump and it is set",
                "as soon as the unit has started",
            )
        )
    )
    for y in (150, 139):
        page += show("Vs", 190, y) + show("Bit", 230, y) + show("LSB", 270, y)
    [text] = [block for block in blocks(page) if block.source.startswith("The sum")]
    assert text.keep is None
    assert text.source.endswith("as soon as the unit has started")


def test_names_between_two_comparisons_keep_their_subscript(blocks):
    page = show("The limits are set when t", 20, 150) + show("1", 117.6, 147, 7)
    page += show("< a and r", 124, 150) + show("2", 160.7, 147, 7) + show("> b here", 167, 150)
    [block] = [block for block in blocks(page) if block.source.startswith("The limits")]
    assert "< a and" in block.source and "> b" in block.source
    assert set(block.names) == {"t1", "r2"}


def test_an_index_above_a_line_of_dashes_stays_with_its_name(blocks):
    page = show("Rate", 60, 150) + show("Max", 80.2, 147, 7)
    page += show("Error = --------------- x 5", 20, 143.5) + show("Rate", 66, 137)
    texts = [line.text for block in blocks(page) for line in block.lines]
    assert "RateMax" in texts


def test_a_row_of_dashes_is_a_fraction_bar(blocks):
    page = show("Closest rate", 52, 150) + show("Usual rate", 56, 137)
    page += show("Error = ------------------ x 5", 20, 143.5)
    page += show("Supply voltage ----------- 5 V", 20, 110) + show("Heat of the case", 20, 98)
    found = blocks(page)
    [formula] = [block for block in found if block.kind == "formula"]
    assert len(formula.lines) == 3
    assert "Heat of the case" in " ".join(block.source for block in found)
