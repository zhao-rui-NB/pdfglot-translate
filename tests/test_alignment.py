"""Centred and right-aligned text, and text that hangs next to a label."""

import pytest

from pdfglot.document import Document
from pdfglot.font import Fonts
from pdfglot.languages import LANGUAGES
from pdfglot.layout import place
from test_formulas import show

TEXT = "".join(
    show(line, 20, 180 - 11 * number)
    for number, line in enumerate(
        ("The pump starts as soon as the pressure in the tank falls", "below the limit.")
    )
)
WIDE = show("This line shows how wide the text on this page is, and no more.", 20, 40)


@pytest.fixture
def blocks(make_pdf):
    def recognise(page):
        with Document(make_pdf(page)) as document:
            return document.recognise(1).blocks

    return recognise


def find(blocks, start):
    return next(block for block in blocks if block.source.startswith(start))


def placed(block, text):
    block.translation = [(text, block.base)]
    return place(block, Fonts(LANGUAGES["zh-TW"].fonts))


def test_a_caption_keeps_its_middle(blocks):
    caption = find(blocks(TEXT + show("Figure 3: Flow of the water", 60, 100) + WIDE), "Figure")
    assert caption.centred
    before = (caption.box[0] + caption.box[2]) / 2
    [item] = placed(caption, "圖三：水流").texts
    assert before - 9 * 5 / 2 == pytest.approx(item.x, abs=1)


@pytest.mark.parametrize(
    "page",
    [
        TEXT + show("Figure 3: Flow of the water", 20, 100) + WIDE,
        TEXT + show("Figure 3 shows the flow of the water in", 60, 100) + WIDE,
    ],
)
def test_other_captions_stay_at_the_left(blocks, page):
    assert not find(blocks(page), "Figure").centred


def test_titles_of_equal_width_can_be_centred(blocks):
    page = TEXT + show("Table 1: Pumps", 110, 120) + show("Table 2: Pumps", 110, 80) + WIDE
    assert [block.centred for block in blocks(page) if "Table" in block.source] == [True, True]


def test_lines_that_only_end_below_each_other_stay_at_the_right(blocks):
    lines = ("Figure 3", 127), ("Flow of the cold water", 72.5), ("in a pump", 120.5)
    page = "".join(show(text, x, 120 - 12 * n) for n, (text, x) in enumerate(lines))
    found = blocks(page)
    assert all(block.at_right for block in found)
    last = found[-1]
    [item] = placed(last, "水泵").texts
    assert item.x + 18 == pytest.approx(last.box[2], abs=1)


NOTE = show("NOTE:", 20, 150) + show("The pump stops at once if the tank", 60, 150)
NOTE += show("is empty or the filter is blocked.", 60, 139)


def test_text_beside_a_label_keeps_its_column(blocks):
    [note] = blocks(NOTE)
    assert note.tab == pytest.approx(40, abs=1)
    texts = placed(note, "注意：" + "水箱是空的或濾網堵住時，水泵會立刻停止。" * 2).texts
    assert {round(item.x) for item in texts} == {20, 60}


def test_a_label_without_a_colon(blocks):
    page = NOTE.replace("NOTE:", "Caution")
    [note] = blocks(page)
    assert note.source.startswith("Caution The pump stops")
    assert note.tab == pytest.approx(40, abs=1)


def test_every_note_begins_a_block(blocks):
    page = show("Note 1. The pump stops at once if the tank is empty", 20, 150)
    page += show("Note 2. The filter is not a part of the pump", 20, 139)
    assert len(blocks(page)) == 2


def test_a_dash_can_begin_an_item_or_stand_in_a_sentence(blocks):
    def dash(text, y):
        return show("\\227 " + text, 20, y)

    items = blocks(dash("Start the pump", 150) + dash("Open the valve", 139))
    assert [block.source for block in items] == ["Start the pump", "Open the valve"]
    sentence = show("The tank and the pump of the plant", 20, 150)
    assert len(blocks(sentence + dash("and also its filter need to be clean.", 139))) == 1


def test_short_texts_get_their_context_from_the_same_column(blocks):
    page = show("North Works", 20, 150) + show("South Works", 180, 150)
    page += show("Pumps and valves", 20, 130) + show("Lamps and cables", 180, 130)
    context = {block.source: block.context for block in blocks(page)}
    assert context["North Works"] == "Pumps and valves"
    assert context["South Works"] == "Lamps and cables"
