"""Small PDFs made on the fly, so that no vendor document is needed."""

from pathlib import Path

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name


@pytest.fixture
def make_pdf(tmp_path: Path):
    """Return a function that writes a PDF with one page per content stream."""

    def make(*contents: str, prepare=None, name: str = "input.pdf") -> Path:
        pdf = pikepdf.new()
        for content in contents:
            page = pdf.add_blank_page(page_size=(300, 200))
            page.obj.Resources = Dictionary(
                Font=Dictionary(
                    F1=Dictionary(
                        Type=Name.Font,
                        Subtype=Name.Type1,
                        BaseFont=Name.Helvetica,
                        Encoding=Name.WinAnsiEncoding,
                    )
                )
            )
            if prepare:
                prepare(pdf, page)
            page.obj.Contents = pdf.make_stream(content.encode("latin-1"))
        path = tmp_path / name
        pdf.save(path)
        return path

    return make


def add_form(pdf, page, content: str, name: str = "/Fm", matrix=(1, 0, 0, 1, 0, 0)) -> None:
    form = pdf.make_stream(content.encode())
    form.Type, form.Subtype = Name.XObject, Name.Form
    form.BBox = Array([0, 0, 300, 200])
    form.Matrix = Array(matrix)
    form.Resources = page.obj.Resources
    page.obj.Resources[Name.XObject] = Dictionary({name: form})
