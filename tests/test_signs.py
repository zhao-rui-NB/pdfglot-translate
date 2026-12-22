"""Superscripts, trademark signs, running headers, and pages that must never get lost."""

import pikepdf
import pytest

from conftest import add_fonts
from pdfglot import workers
from pdfglot.languages import LANGUAGES
from pdfglot.markup import is_notice, signed_names
from pdfglot.model import Keep, PdfglotError
from pdfglot.pipeline import inspect, translate

I2C = """BT /F1 9 Tf 20 150 Td (The I) Tj 4 Ts /F1 6 Tf (2) Tj 0 Ts /F1 9 Tf
(C bus needs 5 mm) Tj 4 Ts /F1 6 Tf (2) Tj 0 Ts /F1 9 Tf ( of copper on the board) Tj
4 Ts /F1 6 Tf (\\(1\\)) Tj 0 Ts /F1 9 Tf (.) Tj ET"""


def fixed(block):
    return [span.text for span in block.spans.values() if span.protected]


def test_superscripts_stay_in_their_sentence(make_pdf, tmp_path, server):
    source = make_pdf(I2C, prepare=add_fonts)
    [block] = inspect(source, tmp_path / "marked.pdf")[0].blocks
    assert fixed(block) == ["I2C", "mm2", "(1)"]
    [result] = translate(source, tmp_path / "out.pdf", settings=server.settings, bilingual=False)
    [(_, placed)] = result.placed
    raised = {item.glyph.text for item in placed.glyphs if item.baseline < block.space[1] - 2}
    assert raised == {"2", "(", "1", ")"}


def test_small_lines_beside_something_large_are_not_superscripts(make_pdf, tmp_path):
    page = """BT /F1 14 Tf 20 150 Td (BIG) Tj ET
    BT /F1 7 Tf 50 154 Td (The upper line of a small text) Tj 0 -8 Td (and its second one.) Tj ET"""
    blocks = inspect(make_pdf(page, prepare=add_fonts), tmp_path / "out.pdf")[0].blocks
    assert not any(fixed(block) for block in blocks)
    assert any("The upper line of a small text" in block.source for block in blocks)


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("An Arm® Cortex®-M0+ core is inside.", ["Arm® Cortex®-M0+"]),
        ("The Raspberry Pi® board", ["Raspberry Pi®"]),
        ("Using Arm® cores", ["Arm®"]),
        ("Matlab™, LabVIEW™", ["Matlab™", "LabVIEW™"]),
        ("There is no sign.", []),
    ],
)
def test_names_with_a_sign(text, names):
    assert [text[a:b] for a, b in signed_names(text)] == names


@pytest.mark.parametrize(
    ("text", "short"),
    [
        ("© 2024 Example Ltd. All rights reserved.", True),
        ("Copyright (c) 2024, Example Incorporated", True),
        ("Example® Sample™", True),
        ("Example® is a trademark of its owner.", False),
        ("Copyright protection is enabled with this bit.", False),
        ("© 2024 Example Ltd. This documentation may be copied and changed by everyone if the "
         "names of the authors are kept.", False),
    ],
)  # fmt: skip
def test_short_notices(text, short):
    assert is_notice(text) == short


def test_notices_are_no_problem(make_pdf, tmp_path, server):
    page = "BT /F1 9 Tf 20 100 Td (\xa9 2024 Example Ltd. All rights reserved.) Tj ET"
    source = make_pdf(page, prepare=add_fonts)
    [result] = translate(source, tmp_path / "out.pdf", settings=server.settings)
    assert [(b.keep, b.problem) for b in result.blocks] == [(Keep.NOTICE, None)]


def test_running_headers_further_inside(make_pdf, tmp_path):
    """They are kept, but not a heading or a sentence that is repeated below another line."""

    def page(number):
        return f"""BT /F1 7 Tf 20 176 Td (Example Data Sheet {number}) Tj ET
        BT /F2 9 Tf 20 160 Td (Part {"ABCD"[number]} of the device) Tj ET
        BT /F1 8 Tf 20 120 Td (All values are measured at room temperature.) Tj ET"""

    source = make_pdf(*map(page, range(4)), prepare=add_fonts)
    for result in inspect(source, tmp_path / "out.pdf"):
        kept = [block.keep for block in result.blocks]
        assert kept == [Keep.MARGIN, None, None]


def test_linked_sign_without_words(make_pdf, tmp_path):
    """Such a page used to disappear without a message."""

    def prepare(pdf, page):
        add_fonts(pdf, page)
        page.obj.Annots[0].Rect = pikepdf.Array([15, 90, 60, 115])

    page = "BT /F1 9 Tf 20 100 Td (--) Tj ET BT /F1 9 Tf 20 60 Td (The device is ready.) Tj ET"
    source = make_pdf(*[page] * 3, prepare=prepare)
    results = inspect(source, tmp_path / "out.pdf")
    assert [result.number for result in results] == [1, 2, 3]
    assert all(result.blocks[-1].source == "The device is ready." for result in results)


def test_no_error_can_end_the_work_early():
    def here(item):
        if item == 2:
            next(iter(()))  # raises StopIteration
        return item

    with pytest.raises(RuntimeError):
        list(workers.one_by_one([([1, 2, 3], None)], here))


def test_missing_pages_are_an_error(make_pdf, tmp_path, monkeypatch):
    from pdfglot import pipeline

    source = make_pdf(*["BT /F1 9 Tf 20 100 Td (The device is ready.) Tj ET"] * 3)
    real = pipeline.Document.recognise_all
    monkeypatch.setattr(pipeline.Document, "recognise_all", lambda *a: list(real(*a))[:2])
    with pytest.raises(PdfglotError, match="1 pages were lost"):
        inspect(source, tmp_path / "out.pdf", language=LANGUAGES["en"])
