"""The layouts of examples/make_samples.py: every page says what should be translated."""

import re
import sys
from pathlib import Path

import pdfplumber
import pikepdf
import pytest

from pdfglot.pipeline import inspect, translate

sys.path.insert(0, str(Path(__file__).parents[1] / "examples"))
from drawing import save  # noqa: E402
from make_samples import LAYOUTS, make  # noqa: E402

NAMES = [layout.__name__ for layout in LAYOUTS]


def words(text: str) -> str:
    """Without marks for styles and for parts that are held back."""
    return " ".join(re.sub(r"</?b\d+>|<x\d+/>", "", text).split())


@pytest.fixture(scope="module")
def recognised(tmp_path_factory):
    """Each page as it was made, and what was found on it."""
    folder, sheets = tmp_path_factory.mktemp("samples"), make(4 * len(LAYOUTS))
    save(sheets, folder / "in.pdf")
    return list(zip(sheets, inspect(folder / "in.pdf", folder / "out.pdf"), strict=True))


@pytest.mark.parametrize("index", range(len(LAYOUTS)), ids=NAMES)
def test_every_layout_is_recognised(recognised, index):
    for sheet, result in recognised[index :: len(LAYOUTS)]:
        blocks = [part for block in result.blocks for part in (block, *block.parts)]
        sources = [words(block.source) for block in blocks if not block.keep]
        assert [s for s in sheet.sentences if s not in sources] == []
        assert [s for s in sheet.fixed if s in sources] == []


def test_columns_keep_their_distance(recognised):
    """The translation of the left column must not grow close to the right one."""
    for _, result in recognised[NAMES.index("paper") :: len(LAYOUTS)]:
        texts = [b for b in result.blocks if b.kind == "paragraph" and not b.keep]
        right = min(block.box[0] for block in texts if block.box[0] > 200)
        left = [block for block in texts if block.box[2] < right]
        assert len(left) >= 4
        gaps = [(right - block.space[2]) / block.size for block in left]
        assert min(gaps) > 0.99


def test_every_layout_can_be_translated(tmp_path, server):
    sheets = make(2 * len(LAYOUTS))
    source, target = tmp_path / "in.pdf", tmp_path / "out.pdf"
    save(sheets, source)
    results = translate(source, target, settings=server.settings, bilingual=False)
    assert not any(result.damaged or result.skipped for result in results)
    with pdfplumber.open(target) as pdf, pikepdf.open(source) as before:
        for sheet, page, old in zip(sheets, pdf.pages, before.pages, strict=True):
            text = page.extract_text()
            lost = [line for line in sheet.fixed if words(line) not in words(text)]
            assert lost == []
            assert "譯" in text
            assert len(page.annots) == len(old.get("/Annots", []))


def test_pages_are_long_different_and_always_the_same():
    pages = make(300)
    assert len(pages) == 300
    texts = [s for page in pages for s in page.sentences if s.endswith(".") and len(s) > 150]
    assert len(set(texts)) == len(texts)  # nothing can be answered from memory
    assert [page.out for page in make(20)] == [page.out for page in pages[:20]]
