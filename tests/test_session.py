"""Page by page work with changes by hand, as the desktop app does it."""

import json
import re

import pdfplumber
import pikepdf
import pytest

from conftest import PAGE, add_fonts
from pdfglot.answers import TAG
from pdfglot.model import PdfglotError
from pdfglot.pipeline import translate
from pdfglot.session import Session, with_tags

LABELLED = (
    PAGE
    + """
BT /F1 7 Tf 240 180 Td (Input stage) Tj ET 235 175 50 15 re S
235 150 10 20 re S 250 150 10 20 re S 265 150 10 20 re S 235 140 50 6 re S 240 142 20 30 re S
"""
)


@pytest.fixture
def start(make_pdf, tmp_path, server):
    """Return a function that opens the same file again and again."""
    source = make_pdf(LABELLED, PAGE.replace("Getting", "Going"), prepare=add_fonts)
    sessions = []

    def open_again() -> Session:
        sessions.append(Session(source, tmp_path / "work", server.settings))
        return sessions[-1]

    yield open_again
    for session in sessions:
        session.close()


def finish(session, *numbers):
    return [number for number in session.translate(numbers or (1, 2)) if number]


def text_of(session, number, tmp_path):
    path = tmp_path / "page.pdf"
    session.write_page(number, path)
    with pdfplumber.open(path) as plumber:
        [page] = plumber.pages
        return page.extract_text()


def by_source(session, number, start):
    return next(v for v in session.views(number) if v.source.startswith(start))


def contents(path):
    """What is drawn on each page. The names of added fonts are random."""
    pages = []
    with pikepdf.open(path) as pdf:
        for page in pdf.pages:
            page.contents_coalesce()
            pages.append(re.sub(rb"/PG[\w-]+", b"/font", page.Contents.read_bytes()))
    return pages


def test_pages_are_handed_over_and_saved(start, tmp_path, server):
    session = start()
    assert sorted(finish(session)) == [1, 2]
    assert "譯" in text_of(session, 1, tmp_path)
    assert "Connect" not in text_of(session, 1, tmp_path)
    names = [v.id for v in session.views(1)]
    session.save()

    server.prompts.clear()
    again = start()
    assert again.finished == {1, 2}
    assert [v.id for v in again.views(1)] == names
    assert "譯" in text_of(again, 1, tmp_path)
    finish(again)
    assert not server.prompts  # nothing is asked twice


def test_export_is_the_same_as_the_command_line(start, tmp_path, server):
    session = start()
    finish(session)
    text_of(session, 1, tmp_path)  # showing a page must not change the file
    *_, results = session.export(tmp_path / "app.pdf", [1, 2], bilingual=False)
    translate(session.source, tmp_path / "cli.pdf", settings=server.settings, bilingual=False)
    assert not any(result.damaged for result in results)
    assert contents(tmp_path / "app.pdf") == contents(tmp_path / "cli.pdf")


def test_changing_one_block(start, tmp_path):
    session = start()
    finish(session)
    other = text_of(session, 2, tmp_path)
    view = by_source(session, 1, "Connect")
    assert session.set_text(1, view.id, "把板子接上電腦") is None
    assert "把板子接上電腦" in text_of(session, 1, tmp_path)
    assert text_of(session, 2, tmp_path) == other
    session.save()
    session = start()
    assert session.view(1, view.id).state == "changed"
    assert [r.id for r in session.reviews()] == [view.id]

    session.keep_original(1, view.id)
    assert "Connect the board" in text_of(session, 1, tmp_path)
    assert session.use_translation(1, view.id) is False
    assert "把板子接上電腦" in text_of(session, 1, tmp_path)
    session.restore(1, view.id)
    assert "把板子" not in text_of(session, 1, tmp_path)
    assert session.view(1, view.id).state == "translated"


def test_typed_text_keeps_styles_and_warns(start):
    session = start()
    finish(session)
    view = by_source(session, 1, "Run make all")
    assert session.set_text(1, view.id, "執行 make all 兩次。") is None
    assert "<x1/>" in session.entries[1][view.id].own
    assert "3.3" in session.set_text(1, by_source(session, 1, "Open").id, "開啟手冊")
    assert "make all" in session.set_text(1, view.id, "執行兩次。")
    session.set_text(1, view.id, "執行 make all 兩次。")
    with pytest.raises(PdfglotError, match="放不進"):
        session.set_text(1, view.id, "太長" * 400)
    assert session.view(1, view.id).text == "執行 make all 兩次。"


def test_empty_text_keeps_the_original(start):
    session = start()
    finish(session, 1)
    view = by_source(session, 1, "Connect")
    session.set_text(1, view.id, "  ")
    assert session.view(1, view.id).state == "original"


def test_kept_text_can_be_translated(start, tmp_path, server):
    session = start()
    finish(session, 1)
    [view] = [v for v in session.views(1) if v.source == "Input stage" and v.is_part]
    assert view.state == "kept"
    assert session.use_translation(1, view.id) is True
    finish(session, 1)
    assert session.view(1, view.id).state == "changed"
    assert "Input stage" not in text_of(session, 1, tmp_path)
    code = next(v for v in session.views(1) if v.kind == "code")
    with pytest.raises(PdfglotError):
        session.use_translation(1, code.id)


def test_choices(start):
    session = start()
    view = by_source(session, 1, "Open the")
    found = session.choices(session.question(1, view.id))
    assert len(found) == len(set(found)) >= 1
    session.choose(1, view.id, found[0])
    assert session.view(1, view.id).text == TAG.sub("", found[0])


def test_old_work_is_never_put_on_another_block(start):
    session = start()
    finish(session, 1)
    view = by_source(session, 1, "Connect")
    session.set_text(1, view.id, "我的譯文")
    session.save()
    data = json.loads(session.path.read_text(encoding="utf-8"))
    data["pages"]["1"]["other"] = data["pages"]["1"].pop(view.id)
    session.path.write_text(json.dumps(data), encoding="utf-8")
    session = start()
    assert session.view(1, view.id).state == "waiting"
    assert [(r.id, r.state) for r in session.reviews()] == [("other", "lost")]
    session.save()
    assert start().lost[1]["other"].own == "我的譯文"


def test_pause(start, server):
    session = start()
    for number in session.translate([1, 2]):
        session.paused = True
        if number:
            break
    assert finish(session) and session.finished == {1, 2}


def test_server_failure_is_tried_again(start, server):
    session = start()
    url = session.settings.url
    session.settings.url = "http://127.0.0.1:9/v1"
    with pytest.raises(PdfglotError):
        finish(session)
    session.settings.url = url
    assert sorted(finish(session)) == [1, 2]
    assert not [r for r in session.reviews() if r.state == "failed"]


def test_damaged_job_is_kept(start):
    session = start()
    session.save()
    session.path.write_text('{"pages": ', encoding="utf-8")
    with pytest.raises(PdfglotError, match="保留"):
        start()
    assert start().entries == {}


def test_source_is_never_overwritten(start):
    session = start()
    with pytest.raises(PdfglotError, match="原本"):
        list(session.export(session.source, [1]))


def test_tags_in_another_order(start):
    session = start()
    session.page(1)
    [name] = [v.id for v in session.views(1) if v.source.startswith("Run")]
    block = session.pages[1].blocks[name]
    assert with_tags("用 make all 執行", None, block) == "用 <x1/> 執行"
    assert with_tags("remake all", None, block) == "remake all"


def test_old_pages_are_forgotten_but_not_their_work(start, monkeypatch):
    monkeypatch.setattr("pdfglot.session.KEPT_PAGES", 1)
    session = start()
    finish(session)
    name = next(view.id for view in session.views(1) if view.state == "translated")
    session.set_text(1, name, "3.3 自己的翻譯")
    session.views(2)
    assert list(session.pages) == [2]
    assert session.view(1, name).text == "3.3 自己的翻譯"
    assert list(session.pages) == [1]


def test_export_does_not_read_untranslated_pages(start, tmp_path, monkeypatch):
    session = start()
    finish(session, 1)
    session.pages.clear()
    read = []
    recognise = session.document.recognise

    def watch(number, *others):
        read.append(number)
        return recognise(number, *others)

    monkeypatch.setattr(session.document, "recognise", watch)
    *_, results = session.export(tmp_path / "out.pdf", [1, 2])
    assert read == [1]
    assert [bool(result.placed) for result in results] == [True, False]
