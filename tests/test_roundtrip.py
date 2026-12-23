"""Text that is removed and written back must look exactly like before."""

import hashlib

import pdfplumber
import pikepdf
import pytest
from pikepdf import Dictionary, Name

from conftest import add_form
from pdfglot.check import compare_images, render
from pdfglot.model import PdfglotError, UnsupportedPage
from pdfglot.pipeline import parse_pages, roundtrip
from pdfglot.reader import read_page
from pdfglot.writer import remove

CASES = {
    "plain": "BT /F1 12 Tf 20 100 Td (Hello world) Tj ET",
    "kerning": "BT /F1 12 Tf 20 100 Td [(He) 120 (llo) -500 (world)] TJ ET",
    "spacing": "BT /F1 12 Tf 2 Tc 5 Tw 80 Tz 20 100 Td (Two words) Tj ( more) Tj ET",
    "quotes": "BT /F1 12 Tf 14 TL 20 100 Td (one) Tj (two) ' 3 1 (three x) \" ET",
    "rise": "BT /F1 12 Tf 20 100 Td (x) Tj 5 Ts /F1 7 Tf (2) Tj 0 Ts /F1 12 Tf ( y) Tj ET",
    "rotated text": "BT /F1 12 Tf 0 1 -1 0 60 40 Tm (Upwards) Tj ET",
    "flipped": "q 1 0 0 -1 0 200 cm BT /F1 12 Tf 1 0 0 -1 20 50 Tm (Typst style) Tj ET Q",
    "colours": "BT /F1 12 Tf 20 100 Td 1 0 0 rg (red) Tj 0 0 1 rg (blue) Tj 0 1 1 0 k (cmyk) Tj ET",
    "background": "0.8 g 10 90 100 30 re f 0 g BT /F1 12 Tf 20 100 Td (On grey) Tj ET",
    "leftover state": "2 0 0 2 0 0 cm BT /F1 12 Tf 10 50 Td (Big) Tj ET",
}


@pytest.mark.parametrize("content", CASES.values(), ids=CASES.keys())
def test_page_looks_the_same(make_pdf, tmp_path, content):
    [check] = roundtrip(make_pdf(content), tmp_path / "out.pdf")
    assert check.glyphs > 0
    assert check.identical, check


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_rotated_page(make_pdf, tmp_path, rotation):
    def rotate(pdf, page):
        page.obj.Rotate = rotation

    [check] = roundtrip(make_pdf(CASES["plain"], prepare=rotate), tmp_path / "out.pdf")
    assert check.glyphs >= 10
    assert check.identical, check


def test_form_used_twice(make_pdf, tmp_path):
    def prepare(pdf, page):
        add_form(pdf, page, "BT /F1 12 Tf 20 100 Td (In a form) Tj ET", matrix=(1, 0, 0, 1, 5, 5))

    source = make_pdf("/Fm Do q 1 0 0 1 0 40 cm /Fm Do Q", prepare=prepare)
    [check] = roundtrip(source, tmp_path / "out.pdf")
    assert check.glyphs >= 16
    assert check.identical, check


def test_hidden_layer_stays_hidden(make_pdf, tmp_path):
    def prepare(pdf, page):
        layer = pdf.make_indirect(Dictionary(Type=Name.OCG, Name="notes"))
        page.obj.Resources.Properties = Dictionary(L=layer)
        pdf.Root.OCProperties = Dictionary(OCGs=[layer], D=Dictionary(OFF=[layer]))

    content = "/OC /L BDC BT /F1 12 Tf 20 50 Td (Hidden) Tj ET EMC " + CASES["plain"]
    [check] = roundtrip(make_pdf(content, prepare=prepare), tmp_path / "out.pdf")
    assert 10 <= check.glyphs <= 11
    assert check.identical, check


def test_text_in_a_layer_that_is_always_shown_is_ordinary_text(make_pdf, tmp_path):
    def prepare(pdf, page):
        layer = pdf.make_indirect(Dictionary(Type=Name.OCG, Name="Layer 1"))
        page.obj.Resources.Properties = Dictionary(L=layer)
        pdf.Root.OCProperties = Dictionary(OCGs=[layer], D=Dictionary(ON=[layer]))

    content = "/OC /L BDC " + CASES["plain"] + " EMC"
    [check] = roundtrip(make_pdf(content, prepare=prepare), tmp_path / "out.pdf")
    assert 10 <= check.glyphs <= 11
    assert check.identical, check


INVISIBLE = {
    "covered": "BT /F1 12 Tf 20 50 Td (Secret) Tj ET 1 g 10 40 100 30 re f 0 g ",
    "clipped": "q 0 0 5 5 re W n BT /F1 12 Tf 20 50 Td (Secret) Tj ET Q ",
    "white": "1 g BT /F1 12 Tf 20 50 Td (Secret) Tj ET 0 g ",
}


@pytest.mark.parametrize("cropped", [False, True])
@pytest.mark.parametrize("content", INVISIBLE.values(), ids=INVISIBLE.keys())
def test_invisible_text_does_not_appear(make_pdf, tmp_path, content, cropped):
    def crop(pdf, page):
        if cropped:
            page.obj.CropBox = [15, 20, 280, 170]

    source = make_pdf(content + CASES["plain"], prepare=crop)
    [check] = roundtrip(source, tmp_path / "out.pdf")
    assert 10 <= check.glyphs <= 11
    assert check.identical, check


def test_removing_some_letters_keeps_the_others_in_place(make_pdf, tmp_path):
    content = "BT /F1 12 Tf 1 Tc 20 100 Td (keep GONE keep) Tj ( tail) Tj ET"
    source = make_pdf(content)
    target = tmp_path / "out.pdf"
    with pdfplumber.open(source) as plumber, pikepdf.open(source) as pdf:
        before = plumber.pages[0].chars
        glyphs = read_page(plumber.pages[0], pdf.pages[0]).glyphs
        remove(pdf, pdf.pages[0], glyphs[5:9])
        pdf.save(target)
    with pdfplumber.open(target) as plumber:
        after = plumber.pages[0].chars
    expected = before[:5] + before[9:]
    assert [c["text"] for c in after] == [c["text"] for c in expected]
    assert [c["x0"] for c in after] == pytest.approx([c["x0"] for c in expected], abs=0.001)


def test_unsupported_encoding_is_reported(make_pdf):
    def prepare(pdf, page):
        page.obj.Resources.Font.F1 = Dictionary(
            Type=Name.Font,
            Subtype=Name.Type0,
            BaseFont=Name("/X"),
            Encoding=Name("/UniGB-UCS2-H"),
            DescendantFonts=[
                Dictionary(
                    Type=Name.Font,
                    Subtype=Name.CIDFontType2,
                    BaseFont=Name("/X"),
                    CIDSystemInfo=Dictionary(Registry="Adobe", Ordering="GB1", Supplement=0),
                )
            ],
        )

    source = make_pdf("BT /F1 12 Tf 20 100 Td (ab) Tj ET", prepare=prepare)
    with pdfplumber.open(source) as plumber, pikepdf.open(source) as pdf:
        with pytest.raises(UnsupportedPage):
            read_page(plumber.pages[0], pdf.pages[0])


def test_original_and_other_pages_are_untouched(make_pdf, tmp_path):
    source = make_pdf(CASES["plain"], CASES["colours"], CASES["kerning"])
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    target = tmp_path / "out.pdf"
    assert [c.number for c in roundtrip(source, target, "2")] == [2]
    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
    with pikepdf.open(source) as old, pikepdf.open(target) as new:
        assert len(new.pages) == 3
        for index in (0, 2):
            old_bytes = old.pages[index].Contents.read_bytes()
            assert new.pages[index].Contents.read_bytes() == old_bytes


def test_existing_output_is_not_overwritten(make_pdf, tmp_path):
    source = make_pdf(CASES["plain"])
    with pytest.raises(PdfglotError, match="already exists"):
        roundtrip(source, source)


def test_check_notices_a_changed_page(make_pdf):
    import pypdfium2 as pdfium

    first = make_pdf(CASES["plain"], name="a.pdf")
    second = make_pdf(CASES["plain"].replace("Hello", "Jello"), name="b.pdf")
    images = []
    for path in (first, second):
        with pdfium.PdfDocument(path) as document:
            images.append(render(document, 0))
    changed, largest = compare_images(*images)
    assert changed > 0 and largest > 100


def test_parse_pages():
    assert parse_pages("8-10, 21,9", 30) == [8, 9, 10, 21]
    assert parse_pages(None, 3) == [1, 2, 3]
    for wrong in ("0", "5-3", "31", "a", "1-", "-3"):
        with pytest.raises(PdfglotError):
            parse_pages(wrong, 30)
