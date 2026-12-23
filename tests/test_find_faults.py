"""The tool that looks for faults on translated pages. Each test makes one fault itself."""

import subprocess
import sys
from pathlib import Path

import pikepdf
import pypdfium2 as pdfium
import pytest

TOOLS = Path(__file__).parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
from find_faults import Kind, compare  # noqa: E402
from try_layout import choose, stand_in, translate  # noqa: E402


def show(text, x, y, size=9, font="F1"):
    text = text.replace("(", r"\(").replace(")", r"\)")
    return f"BT /{font} {size} Tf {x} {y} Td ({text}) Tj ET\n"


def new(text, x, y, size=9):
    """Text of the translation, which has a font of its own."""
    return show(text, x, y, size, "F2")


def add_font(pdf, page):
    page.obj.Resources.Font["/F2"] = pikepdf.Dictionary(
        Type=pikepdf.Name.Font,
        Subtype=pikepdf.Name.Type1,
        BaseFont=pikepdf.Name("/Times-Roman"),
        Encoding=pikepdf.Name.WinAnsiEncoding,
    )


@pytest.fixture
def faults(make_pdf):
    def find(before, after):
        old = make_pdf(before, prepare=add_font, name="old.pdf")
        translated = make_pdf(after, prepare=add_font, name="new.pdf")
        return [(fault.kind, fault.text) for fault in compare(old, translated)]

    return find


FRAME = show("Header of the page", 20, 185) + show("Page 1", 250, 10)
TEXT = show("The supply must be stable.", 20, 150)
DONE = new("Die Spannung ist stabil.", 20, 150)
SUBSCRIPT = (
    show("The value of", 20, 120)
    + show("V", 80, 120)
    + show("OUT", 86, 118, 6)
    + show("is 5 V", 105, 120)
)
BAR = "64 100 30 0.5 re f\n"


def test_a_good_translation_has_no_faults(faults):
    assert faults(FRAME + TEXT, FRAME + DONE) == []
    assert faults(FRAME + TEXT, FRAME + TEXT) == []


def test_text_on_other_text(faults):
    kept = show("RESET", 60, 150)
    found = faults(FRAME + TEXT.replace("20 150", "20 130") + kept, FRAME + DONE + kept)
    assert Kind.OVERLAP in dict(found)


def test_text_on_a_line(faults):
    line = "60 140 0.8 25 re f\n"
    found = faults(
        FRAME + show("Clock", 20, 150) + line, FRAME + new("Taktgeber X", 20, 150) + line
    )
    assert [kind for kind, _ in found] == [Kind.CROSSED]


def test_text_on_a_dark_sign(faults):
    """Nearly every point of the sign gets another shade when a letter is drawn on it."""
    bars = "".join(f"{x} 149 1 8 re " for x in range(50, 100, 3))
    sign = f"0.1 g {bars} f 0 g\n"
    before, after = show("Mark:", 20, 150) + sign, new("Das Zeichen WWW", 20, 150) + sign
    assert [kind for kind, _ in faults(FRAME + before, FRAME + sign + after)] == [Kind.CROSSED]


def test_text_outside(faults):
    found = faults(FRAME + TEXT, FRAME + DONE + new("noch mehr", 275, 150))
    assert [kind for kind, _ in found] == [Kind.BEYOND]


def test_a_subscript_written_flat(faults):
    flat = new("Der Wert von VOUT ist 5 V", 20, 120)
    assert (Kind.LEVEL, "VOUT") in faults(FRAME + SUBSCRIPT, FRAME + flat)
    kept = new("Wert von", 20, 120) + show("V", 70, 120) + show("OUT", 76, 118, 6)
    assert faults(FRAME + SUBSCRIPT, FRAME + kept + new("ist 5 V", 95, 120)) == []


def test_an_exponent_that_stays_alone(faults):
    base = show("It can count to", 20, 120) + show("2", 85, 120)
    exponent = show("15", 90, 124, 6)
    found = faults(FRAME + base + exponent, FRAME + new("Es kann bis 2 z", 20, 120) + exponent)
    assert found == [(Kind.SPLIT, "215 → 15")]


def test_a_changed_fraction(faults):
    fraction = show("R", 72, 103) + show("A", 78.5, 101, 6) + BAR + show("C x 2", 68, 90)
    assert faults(FRAME + fraction, FRAME + fraction) == []
    changed = new("RA", 72, 103) + BAR + show("C x 2", 68, 90)
    assert Kind.FORMULA in dict(faults(FRAME + fraction, FRAME + changed))


def test_rows_of_a_table_are_no_fraction(faults):
    row = show("Supply = 5 V", 62, 103) + "60 100 60 0.5 re f\n120 100 60 0.5 re f\n"
    below = show("Output = 3 V", 62, 90)
    after = new("Quelle = 5 V", 62, 103) + "60 100 60 0.5 re f\n120 100 60 0.5 re f\n"
    assert faults(FRAME + row + below, FRAME + after + below) == []


def test_lost_numbers_and_names(faults):
    before = show("Set MODE_A to 48 and wait.", 20, 120)
    found = faults(FRAME + before, FRAME + new("Setzen und warten.", 20, 120))
    assert (Kind.NUMBER, "48") in found
    assert (Kind.NAME, "MODE_A") in found


def test_text_that_was_only_removed(faults):
    assert faults(FRAME + TEXT, FRAME) == [(Kind.GONE, "The supply must be stable.")]


def test_both_languages_side_by_side(make_pdf):
    """The translation is the right half of a page that is twice as wide."""
    old = make_pdf(FRAME + SUBSCRIPT, prepare=add_font, name="old.pdf")
    flat = new("Der Wert von VOUT ist 5 V", 20, 120)

    def widen(pdf, page):
        add_font(pdf, page)
        page.obj.MediaBox = pikepdf.Array([0, 0, 600, 200])

    both = f"{FRAME}{SUBSCRIPT}q 1 0 0 1 300 0 cm\n{FRAME}{flat}Q\n"
    wide = make_pdf(both, prepare=widen, name="wide.pdf")
    (fault,) = compare(old, wide)
    assert fault.kind is Kind.LEVEL
    assert 60 < fault.box[0] < 90


def test_the_stand_in_keeps_names_and_tags(make_pdf, tmp_path):
    answer = stand_in("Set <b1>GPIO25</b1> to 3.3 V, then wait for <x1/> here.")
    assert "<b1>" in answer and "GPIO25" in answer and "3.3" in answer and "<x1/>" in answer
    source = make_pdf(show("Connect the board to your computer with a cable.", 20, 120))
    translate(source, tmp_path / "out.pdf", [1])
    with pdfium.PdfDocument(tmp_path / "out.pdf") as pdf:
        assert "測試" in pdf[0].get_textpage().get_text_range()
    assert compare(source, tmp_path / "out.pdf") == []


def test_pages_are_spread_over_the_file():
    assert choose(5, 8) == [1, 2, 3, 4, 5]
    assert choose(100, 8) == [1, 2, 3, 4, 97, 98, 99, 100]


def test_command_line(make_pdf, tmp_path):
    old = make_pdf(FRAME, FRAME + TEXT, prepare=add_font, name="old.pdf")
    translated = make_pdf(FRAME, prepare=add_font, name="new.pdf")
    command = [sys.executable, TOOLS / "find_faults.py", old, translated, "--pages", "2"]
    done = subprocess.run(
        [*command, "--report", tmp_path / "report.md", "--pictures", tmp_path / "pictures"]
    )
    assert done.returncode == 1
    assert "每 100 頁 100.0 頁" in (tmp_path / "report.md").read_text(encoding="utf-8")
    assert (tmp_path / "pictures" / "old_0002.png").exists()
