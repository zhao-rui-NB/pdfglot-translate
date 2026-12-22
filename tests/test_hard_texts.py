"""Texts that used to stay in English because of one name, one sign or one missing line."""

import random
from types import SimpleNamespace

import pytest

from conftest import add_fonts
from pdfglot.answers import find_problem, fixed_parts, hide, is_unchanged, reveal, use_local_words
from pdfglot.geometry import clusters, touches, union
from pdfglot.languages import LANGUAGES
from pdfglot.markup import has_words, is_formula, is_syntax
from pdfglot.model import Block, Keep
from pdfglot.pipeline import inspect
from pdfglot.translate import Translator


@pytest.fixture
def translator(server):
    return Translator(server.settings)


def answer_with(translator, monkeypatch, reply):
    monkeypatch.setattr(translator, "ask", lambda prompt: reply(prompt.split("\n")[-1]))


def test_lost_names_are_hidden_and_put_back(translator, monkeypatch):
    def reply(text):
        return text.replace(" mode", " 模式").replace("SLEEPING", "睡眠").replace("The ", "")

    answer_with(translator, monkeypatch, reply)
    assert translator.translate("The SLEEPING mode") == ("SLEEPING 模式", None)


def test_names_that_the_model_never_changes_are_no_problem(translator, monkeypatch):
    answer_with(translator, monkeypatch, lambda text: text)
    assert translator.translate("ExampleOS") == ("ExampleOS", None)
    text, problem = translator.translate("The device starts after the reset has ended.")
    assert text is None and problem
    block = Block("heading", (0, 0, 1, 1), [], source="ExampleOS")
    translator.translate_blocks([block])
    assert (block.keep, block.problem) == (Keep.UNCHANGED, None)


def test_a_headline_in_capitals_is_not_a_name():
    assert is_unchanged("SDA/SCL 4", "SDA/SCL 4")
    text = "SLAVE MODE TIMING (RECEPTION, 7-BIT ADDRESS)"
    assert not is_unchanged(text, text)


def test_low_letters_belong_to_their_name(make_pdf, tmp_path):
    page = """BT /F1 9 Tf 20 100 Td (The value for C) Tj 61.5 -2 Td (adj) Tj
    15 2 Td (is much lower in this circuit.) Tj ET"""
    [block] = inspect(make_pdf(page), tmp_path / "out.pdf")[0].blocks
    assert block.source == "The value for Cadj is much lower in this circuit."


def test_numbered_notes_are_items(make_pdf, tmp_path):
    page = """BT /F1 7 Tf 20 100 Td ([1] The first note is about the voltage of the pin.) Tj
    0 -8 Td ([2] The second note is about the current.) Tj ET"""
    blocks = inspect(make_pdf(page), tmp_path / "out.pdf")[0].blocks
    assert [b.source[:9] for b in blocks if not b.keep] == ["The first", "The secon"]


def test_hiding_keeps_tags_and_longer_names():
    source = "<x1/> has 2 I/Os and IO2, all PLLs are ORed"
    text, hidden = hide(source, {"2", "IO", "PLL", "OR"})
    assert text == "<x1/> has <x101/> <x102/> and IO2, all <x103/> are <x104/>"
    assert reveal(text, hidden) == "<x1/> has 2 I/O and IO2, all PLL are OR"
    assert fixed_parts("ORed with two CSRs") == ["CSR"]  # "or" is a word


def test_letters_with_one_equivalent_are_replaced():
    assert use_local_words("断开装置的额定值", []) == "斷開裝置的額定值"
    assert use_local_words("断开", [], LANGUAGES["zh-CN"]) == "断开"


@pytest.mark.parametrize(
    ("source", "answer", "ok"),
    [
        ("The chip has 2 on-chip clocks.", "晶片內有兩個時脈。", True),
        ("The chip has 2 on-chip clocks.", "晶片內有時脈。", False),
        ("The counter increments upon each access.", "每次存取時計數器加 1。", True),
        ("The counter stops upon each access.", "計數器在 7 次存取後停止。", False),
        ("The bit is cleared by software.", "此位元由軟體設為 0。", True),
        ("DATE 16 NOV 2010", "日期 2010 年 11 月 16 日", True),
        ("Its type is “very long signed int” here.", "它的型別是「very long signed int」。", True),
    ],
)
def test_numbers_and_quotes(source, answer, ok):
    assert (find_problem(source, answer) is None) == ok


@pytest.mark.parametrize(
    ("text", "formula"),
    [
        ("Error = (abs(1200 - 1207) / 1200) × 100 ≈ 0.6%", True),
        ("T = 27 - (ADC_voltage - 0.7)/0.0017", True),
        ("10 mA ≤ Iout ≤ 1.5 A", True),
        ("1 = read/write", False),
        ("Gain = output voltage / input voltage", False),
        ("TABLE 9. VOLTAGE REGISTER, GAIN = /4", False),
        ("The value must be ≥ 5 V.", False),
    ],
)
def test_formulas(text, formula):
    assert is_formula(text) == formula


@pytest.mark.parametrize(
    ("text", "syntax"),
    [
        ("jump ( <condition> ) <target>", True),
        ("out <destination>, <bit_count>", True),
        ("Use the <count> field to choose it", False),
        ("Open the file", False),
    ],
)
def test_commands(text, syntax):
    assert is_syntax(text) == syntax


def test_pins_are_not_words():
    assert not has_words("PA2/CLOCK/DATA1")
    assert has_words("READ/WRITE")


def test_only_the_odd_sign_stays(make_pdf, tmp_path):
    """A letter that the fonts lack is drawn as it was, and the sentence is translated."""

    def prepare(pdf, page):
        add_fonts(pdf, page)
        page.obj.Resources.Font["/F2"].ToUnicode = pdf.make_stream(
            b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
            b"1 begincodespacerange <00> <ff> endcodespacerange\n"
            b"1 beginbfchar <4e> <d835dc41> endbfchar endcmap end end"
        )

    page = """BT /F1 9 Tf 20 100 Td (Interrupt Enable for processor ) Tj /F2 9 Tf (N) Tj
    /F1 9 Tf ( only) Tj ET"""
    [block] = inspect(make_pdf(page, prepare=prepare), tmp_path / "out.pdf")[0].blocks
    assert block.keep is None
    assert block.source == "Interrupt Enable for processor <x1/> only"


def test_letters_printed_twice_are_read_once(make_pdf, tmp_path):
    page = "BT /F1 9 Tf 20 100 Td (Write settings) Tj 0.3 0 Td (Write settings) Tj ET"
    [block] = inspect(make_pdf(page), tmp_path / "out.pdf")[0].blocks
    assert block.source == "Write settings"
    assert sum(bool(g.text.strip()) for g in block.glyphs) == 26  # both are removed later


def test_last_row_without_a_line_belongs_to_the_table(make_pdf, tmp_path):
    lines = " ".join(f"20 {y} m 280 {y} l S" for y in (180, 150, 120))
    sides = " ".join(f"{x} 80 m {x} 180 l S" for x in (20, 80, 280))
    texts = "".join(
        f"BT /F1 8 Tf 24 {y} Td (NAME{y}) Tj ET BT /F1 8 Tf 84 {y} Td (This bit is set when it"
        f" reaches the level {y}.) Tj ET\n"
        for y in (165, 135, 105)
    )
    blocks = inspect(make_pdf(f"0.5 w {lines} {sides}\n{texts}"), tmp_path / "o.pdf")[0].blocks
    assert [b.kind for b in blocks if not b.keep] == ["cell"] * 3
    [table] = [b for b in blocks if b.keep]
    assert "NAME105" in " ".join(line.text for line in table.lines)


def test_a_column_is_decided_as_a_whole(make_pdf, tmp_path):
    texts = ["Enable the output if it is high", "Enable logic low, regulator output off", "Note"]
    texts += ["Input voltage", "Load", "Other"]
    rows = "".join(
        f"20 {180 - 25 * n} m 280 {180 - 25 * n} l S\n"
        f"BT /F1 8 Tf 84 {165 - 25 * n} Td ({text}) Tj ET BT /F1 8 Tf 24 {165 - 25 * n} Td (P{n})"
        f" Tj ET\n"
        for n, text in enumerate(texts)
    )
    sides = " ".join(f"{x} 30 m {x} 180 l S" for x in (20, 80, 280)) + " 20 30 m 280 30 l S"
    blocks = inspect(make_pdf(f"0.5 w {rows} {sides}"), tmp_path / "out.pdf")[0].blocks
    assert [b.source for b in blocks if not b.keep] == texts[:2]


def test_drawings_are_grouped_as_by_comparing_everything():
    def slowly(shapes, gap):
        groups = []
        for shape in shapes:
            box, members = shape.bbox, [shape]
            while near := [g for g in groups if touches(g[0], box, gap)]:
                groups = [g for g in groups if g not in near]
                box = union([box, *(g[0] for g in near)])
                members += [m for g in near for m in g[1]]
            groups.append((box, members))
        return [members for _, members in groups]

    chance = random.Random(1)
    for _ in range(60):
        shapes = []
        for number in range(chance.randint(1, 120)):
            x, y = chance.uniform(-20, 600), chance.uniform(-20, 800)
            box = x, y, x + chance.choice((0, 3, 90)), y + chance.choice((0, 3, 30))
            shapes.append(SimpleNamespace(bbox=box, number=number))
        gap = chance.choice((0, 1, 8))
        one, two = (
            sorted(sorted(s.number for s in group) for group in find(shapes, gap))
            for find in (clusters, slowly)
        )
        assert one == two
