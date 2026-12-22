"""Several processes must give the same result as one."""

import pikepdf
import pytest

from conftest import PAGE, add_fonts
from pdfglot import workers
from pdfglot.document import Document
from pdfglot.font import Fonts
from pdfglot.languages import LANGUAGES


def prepare(pdf, page):
    add_fonts(pdf, page)
    page.obj.Annots = pikepdf.Array(
        [
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Link,
                Rect=[30, 118, 150, 130],
                A=pikepdf.Dictionary(S=pikepdf.Name.URI, URI=pikepdf.String("https://example.org")),
            )
        ]
    )


def written(document, results, path):
    """The drawing instructions and links after a pretended translation."""
    for result in results:
        for block in result.blocks:
            if not block.keep:
                block.translation = [("譯文 3.3", next(iter(block.spans.values()), block.base))]
    document.write(results, path, Fonts(LANGUAGES["zh-TW"].fonts), False)
    with pikepdf.open(path) as pdf:
        drawn = [[str(i.operator) for i in pikepdf.parse_content_stream(p)] for p in pdf.pages]
        links = [str(a.A.URI) for page in pdf.pages for a in page.obj.Annots]
        return drawn, links


@pytest.mark.parametrize("few", [1, 100])
def test_processes_do_not_change_the_result(make_pdf, tmp_path, monkeypatch, few):
    monkeypatch.setattr(workers, "FEW", few)
    monkeypatch.setattr(workers, "CHUNK", 2)
    monkeypatch.setattr(workers.os, "cpu_count", lambda: 4)
    source = make_pdf(*[PAGE] * 4, prepare=prepare)
    with Document(source) as document:
        alone = [document.recognise(n, LANGUAGES["en"]) for n in range(1, 5)]
        together = list(document.recognise_all([1, 2, 3, 4], LANGUAGES["en"]))
        assert [r.number for r in together] == [1, 2, 3, 4]
        for a, b in zip(alone, together, strict=True):
            assert [(x.kind, x.source, x.box) for x in a.blocks] == [
                (x.kind, x.source, x.box) for x in b.blocks
            ]
            fonts = [[g.font.objgen for g in r.content.glyphs] for r in (a, b)]
            assert fonts[0] == fonts[1]
        assert written(document, alone, tmp_path / "a.pdf") == written(
            document, together, tmp_path / "b.pdf"
        )
        assert not any(result.damaged for result in together)


def test_failed_process(monkeypatch):
    monkeypatch.setattr(workers, "FEW", 1)
    monkeypatch.setattr(workers, "CHUNK", 1)
    monkeypatch.setattr(workers.os, "cpu_count", lambda: 4)
    parts = workers.in_chunks(int, ["1", "2"])  # int(["1"]) fails in the other process
    assert list(workers.one_by_one(parts, int)) == [1, 2]
