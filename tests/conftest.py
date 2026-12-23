"""Small PDFs made on the fly and a stand-in for the model server."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, String

from pdfglot.translate import Settings
from windows import app, clear_windows  # noqa: F401  fixtures for tests with a window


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


PAGE = """
0.9 g 40 60 200 24 re f 0 g
BT /F2 14 Tf 20 170 Td (1. Getting started) Tj ET
BT /F1 9 Tf 20 150 Td (Connect the board to your computer with a cable and wait) Tj
0 -12 Td (until the light turns on.) Tj ET
BT /F1 9 Tf 30 120 Td (1. Open the ) Tj 0 0 1 rg (manual page) Tj 0 g ( and set 3.3 V.) Tj ET
BT /F1 9 Tf 30 105 Td (2. Run ) Tj /F3 9 Tf (make all) Tj /F1 9 Tf ( twice.) Tj ET
BT /F3 9 Tf 44 74 Td (int main\\(void\\) {) Tj 0 -10 Td (}) Tj ET
"""


def add_fonts(pdf, page):
    for name, base in (("F2", "Helvetica-Bold"), ("F3", "Courier")):
        page.obj.Resources.Font[Name("/" + name)] = Dictionary(
            Type=Name.Font,
            Subtype=Name.Type1,
            BaseFont=Name("/" + base),
            Encoding=Name.WinAnsiEncoding,
        )
    link = Dictionary(
        Type=Name.Annot,
        Subtype=Name.Link,
        Rect=Array([76, 118, 132, 130]),
        A=Dictionary(S=Name.URI, URI=String("https://example.com")),
    )
    page.obj.Annots = Array([pdf.make_indirect(link)])


@pytest.fixture
def server():
    """Answers with Chinese letters, keeping tags, numbers and names."""
    prompts = []

    class Handler(BaseHTTPRequestHandler):
        reply = None

        def log_message(self, *args):
            pass

        def _send(self, data):
            body = json.dumps(data).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send({"data": [{"id": "fake"}, {"id": "text-embedding-x"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = body["messages"][0]["content"]
            prompts.append(prompt)
            text = prompt.split("\n")[-1]
            words = re.findall(r"</?b\d+>|<x\d+/>|\S*\d\S*(?: [mk]?[VAW]\b)?|[A-Za-z]+|\S", text)
            answer = "".join("譯" if w.isalpha() and w.isascii() else w for w in words)
            answer = Handler.reply or answer
            self._send({"choices": [{"message": {"content": answer}}]})

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    http.prompts, http.handler = prompts, Handler
    http.settings = Settings(url=f"http://127.0.0.1:{http.server_port}/v1")
    yield http
    http.shutdown()
    http.server_close()
