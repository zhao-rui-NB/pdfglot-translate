"""Finding words in the original and in the translation, and marking them on the pages."""

import tomllib
from pathlib import Path

import pikepdf
import pypdfium2 as pdfium
import pytest

from conftest import PAGE, add_fonts
from test_desktop import open_and_translate, wait

pytest.importorskip("pdfglot_desktop")
from pdfglot import __version__  # noqa: E402
from pdfglot_desktop.find import Pattern, find_on_page  # noqa: E402
from pdfglot_desktop.look import FOUND, FOUND_NOW  # noqa: E402
from pdfglot_desktop.search import Search, make_hit  # noqa: E402


@pytest.mark.parametrize(
    ("query", "text", "found"),
    [
        ("Clock", "the clock and CLOCKS", ["clock", "CLOCK"]),
        ("clock rate", "clock\r\nrate, clock  rate, clockrate", ["clock\r\nrate", "clock  rate"]),
        ("low-power", "low-power, low\x02\r\npower", ["low-power", "low\x02\r\npower"]),
        ("purpose", "pur\x02\r\npose", ["pur\x02\r\npose"]),
        ("時脈頻率", "時脈頻\r\n率", ["時脈頻\r\n率"]),
        ("設定GPIO", "設定 GPIO 腳位", ["設定 GPIO"]),
        ("filter", "ﬁlter", ["ﬁlter"]),
        ("(a.b", "x(a.b) (acb)", ["(a.b"]),
        ("  ", "a  b", []),
    ],
)
def test_words_are_found_in_any_form(query, text, found):
    assert [text[a:b] for a, b in Pattern(query).spans(text)] == found


@pytest.mark.parametrize("turned", [0, 90])
def test_the_place_on_a_page(make_pdf, turned):
    path = make_pdf("BT /F1 10 Tf 60 150 Td (one word) Tj 0 -12 Td (and more) Tj ET")
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        pdf.pages[0].CropBox = pikepdf.Array([50, 0, 300, 200])
        pdf.pages[0].Rotate = turned
        pdf.save(path)
    with pdfium.PdfDocument(path) as document:
        if turned:
            ((first,), (second,)) = (*find_on_page(document, 0, "word"),
                                     *find_on_page(document, 0, "more"))  # fmt: skip
        else:
            ((first, second),) = find_on_page(document, 0, "word and")
        picture = document[0].render(scale=4).to_pil().convert("L")
    for x0, y0, x1, y1 in (first, second):
        inside = picture.crop([round(4 * v) for v in (x0, y0, x1, y1)])
        assert inside.getextrema()[0] < 100  # there are letters
    if not turned:
        assert first[0] > 25 and first[3] <= second[1] + 1 and second[0] == pytest.approx(10, abs=1)


def test_the_list_does_not_begin_with_half_a_word():
    text = "the converter stops the timer"
    assert make_hit((1, "original", "", 0), text, 24, 29).before == "stops the "


def test_next_and_previous():
    search = Search()
    search.start("a")
    hits = [make_hit((page, "original", "", 0), "a", 0, 1) for page in (2, 5, 9)]
    search.add(hits, 9, True, False)
    assert search.step(1, 4).page == 5 and search.step(-1, 4).page == 2
    search.current = hits[2]
    assert search.step(1, 1).page == 2  # round to the first one
    search.start("a")  # again, one more was translated
    assert len(search.hits) == 3
    search.add([hits[0], hits[2]], 9, True, False)
    assert search.current == hits[2] and search.place() == 1


def colours(viewer, side):
    """The colours of the paper on the tiles that are shown."""
    found = set()
    for place, key in viewer.shown.items():
        if place[0] == side and key in viewer.tiles:
            box = key[3]
            found |= {now for *_, now in box}
    return found


def test_search_marks_the_words(app, make_pdf):
    app.root.geometry("1200x700")
    open_and_translate(app, make_pdf(PAGE, PAGE, prepare=add_fonts))
    wait(app, lambda: app.tab.finished == {1, 2})
    app.show_search()
    panel = app.current_panel
    panel.text.set("BOARD")
    wait(app, lambda: app.tab.search.hits and app.tab.search.done)
    assert {(hit.page, hit.side) for hit in app.tab.search.hits} >= {(1, "original")}
    wait(app, lambda: colours(app.viewer, "original") == {False})
    panel._step(1)
    assert app.tab.search.current.page == 1
    wait(app, lambda: True in colours(app.viewer, "original"))
    panel._step(1)
    seen = {app.tab.search.current.page}
    assert "第" in panel.note["text"] and seen <= {1, 2}

    word = next(v.text for v in app.tab.pages[1].views if v.state == "translated")[:2]
    app.search(word)
    wait(app, lambda: app.tab.search.done)
    hit = next(h for h in app.tab.search.hits if h.side == "translation")
    app._set_mode("original")
    app.show_hit(hit)
    assert "translation" in app.viewer.sides  # or else nobody would see it
    wait(app, lambda: True in colours(app.viewer, "translation"))
    assert not app.viewer.to_reveal
    app.toggle_panel("search")
    assert not app.viewer.query  # no colours without the panel
    app.toggle_panel("search")
    assert app.current_panel.text.get() == word


def test_search_before_the_translation(app, make_pdf):
    app.open(make_pdf(PAGE, PAGE, prepare=add_fonts))
    wait(app, lambda: app.tab.pages)
    app.show_search()
    app.search("board")
    wait(app, lambda: app.tab.search.done)
    assert [(h.page, h.side) for h in app.tab.search.hits] == [(1, "original"), (2, "original")]
    app.search("nowhere")
    wait(app, lambda: app.tab.search.done)
    assert app.current_panel.note["text"] == "找不到這個字"


def test_the_colours_leave_the_letters_readable():
    from PIL import Image

    from pdfglot_desktop.viewer import _coloured

    for paper, ink in (("white", "black"), ("#203050", "white")):
        for now in (False, True):
            picture = Image.new("RGB", (20, 20), paper)
            picture.paste(ink, (8, 8, 10, 10))
            result = _coloured(picture, ((0, 0, 20, 20, now),))
            a, b = (result.convert("L").getpixel(at) for at in ((0, 0), (9, 9)))
            assert abs(a - b) > 90 and result.getpixel((0, 0)) != Image.new("RGB", (1, 1), paper)
    assert FOUND != FOUND_NOW


def test_the_versions_agree(app):
    folder = Path(__file__).parent.parent
    for file in ("pyproject.toml", "desktop/pyproject.toml"):
        assert (
            tomllib.loads((folder / file).read_text("utf-8"))["project"]["version"] == __version__
        )
    app.toggle_panel("settings")

    def texts(widget):
        if "text" in widget.keys():
            yield widget["text"]
        for child in widget.winfo_children():
            yield from texts(child)

    assert f"PDFGlot {__version__}" in list(texts(app.current_panel))
