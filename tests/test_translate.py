"""Recognition, translation and layout, with a stand-in for the model server."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pdfplumber
import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, String

from pdfglot.answers import find_problem, tidy, use_local_words
from pdfglot.cli import main
from pdfglot.languages import LANGUAGES
from pdfglot.model import PdfglotError
from pdfglot.pipeline import inspect, translate
from pdfglot.reader import BOLD_FONT
from pdfglot.translate import Settings, load_glossary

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
            words = re.findall(r"</?b\d+>|<x\d+/>|\S*\d\S*|[A-Za-z]+|\S", text)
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


def test_recognition(make_pdf, tmp_path):
    [result] = inspect(make_pdf(PAGE, prepare=add_fonts), tmp_path / "out.pdf")
    texts = [b.source for b in result.blocks if not b.keep]
    assert texts == [
        "Getting started",
        "Connect the board to your computer with a cable and wait until the light turns on.",
        "Open the <b1>manual page</b1> and set 3.3 V.",
        "Run <x1/> twice.",
    ]
    assert [b.kind for b in result.blocks if b.keep] == ["code"]


@pytest.mark.parametrize("bilingual", [False, True])
def test_translation(make_pdf, tmp_path, server, bilingual):
    source, target = make_pdf(PAGE, prepare=add_fonts), tmp_path / "out.pdf"
    [result] = translate(source, target, settings=server.settings, bilingual=bilingual)
    assert len(result.placed) == 4
    assert not result.damaged
    with pdfplumber.open(target) as plumber:
        [page] = plumber.pages
        assert page.width == (600 if bilingual else 300)
        right = page.crop((300, 0, 600, 200)) if bilingual else page
        text = right.extract_text()
        assert "譯譯" in text and "3.3" in text
        for kept in ("1.", "2.", "make all", "int main(void) {"):
            assert kept in text
        for gone in ("Connect", "manual", "Getting"):
            assert gone not in text
        # The link follows its text
        blue = [c for c in right.chars if c["non_stroking_color"] == (0, 0, 1)]
        link = page.annots[-1]
        assert blue and link["x0"] <= blue[0]["x0"] + 0.1 and blue[-1]["x1"] <= link["x1"] + 0.1


def test_bad_answers_keep_the_english(make_pdf, tmp_path, server):
    server.handler.reply = "完全不同的內容"
    source, target = make_pdf(PAGE, prepare=add_fonts), tmp_path / "out.pdf"
    [result] = translate(source, target, settings=server.settings, bilingual=False)
    problems = {b.source: b.problem for b in result.blocks if b.problem}
    assert "Open the <b1>manual page</b1> and set 3.3 V." in problems
    assert "Run <x1/> twice." in problems
    with pdfplumber.open(target) as plumber:
        assert "manual page" in plumber.pages[0].extract_text()


def test_excerpt_drops_links_to_missing_pages(make_pdf, tmp_path, server):
    def prepare(pdf, page):
        link = Dictionary(Type=Name.Annot, Subtype=Name.Link, Rect=[0, 0, 9, 9])
        link.Dest = Array([pdf.pages[0].obj, Name.Fit])
        page.obj.Annots = Array([link])

    source = make_pdf(
        PAGE, PAGE, prepare=lambda pdf, page: (add_fonts(pdf, page), prepare(pdf, page))
    )
    target = tmp_path / "out.pdf"
    translate(source, target, "2", server.settings, bilingual=False)
    with pikepdf.open(target) as pdf:
        assert len(pdf.pages) == 1
        assert len(pdf.pages[0].Annots) == 0


def test_glossary_and_context_reach_the_model(make_pdf, tmp_path, server):
    path = tmp_path / "terms.csv"
    path.write_text("cable,傳輸線\nunused,沒用到\n", encoding="utf-8")
    server.settings.glossary = load_glossary(path)
    translate(make_pdf(PAGE, prepare=add_fonts), tmp_path / "o.pdf", settings=server.settings)
    assert any("cable 翻譯成 傳輸線" in p for p in server.prompts)
    assert not any("沒用到" in p for p in server.prompts)
    assert any(p.startswith("Connect the board") and "Getting started" in p for p in server.prompts)


def test_no_server(make_pdf, tmp_path):
    settings = Settings(url="http://127.0.0.1:9/v1")
    with pytest.raises(PdfglotError, match="LM Studio"):
        translate(make_pdf(PAGE, prepare=add_fonts), tmp_path / "out.pdf", settings=settings)


@pytest.mark.parametrize(
    ("source", "answer", "ok"),
    [
        ("Set GPIO25 to 3.3 V.", "將 GPIO25 設為 3.3 V。", True),
        ("Set GPIO25 to 3.3 V.", "將 GPIO26 設為 3.3 V。", False),
        ("Set GPIO25 to 3.3 V.", "將 GPIO25 設為 3 V。", False),
        ("It takes 5-10 minutes.", "需要 5 到 10 分鐘。", True),
        ("Wait for the light.", "等待 3 秒。", False),
        ("Wait two seconds.", "等待 2 秒。", True),
        ("Press <b1>Run</b1>.", "按下<b1>執行</b1>。", True),
        ("Press <b1>Run</b1>.", "按下執行。", False),
        ("Press <b1>Run</b1>.", "按下</b1>執行<b1>。", False),
        ("Open <x1/> now.", "現在打開 <x1/> 和 <x1/>。", False),
        ("Hello there.", "Hello there.", False),
        ("Up to 32 GPIOs and a 32-bit bus.", "最多 32 個 GPIO 和 32 位元匯流排。", True),
        ("Up to 32 GPIOs and a 32-bit bus.", "最多 32 個腳位和 32 位元匯流排。", False),
        ("The Input/Output pins", "輸入/輸出腳位", True),
        ("Use 3.3V on the 4th pin.", "在第 4 個腳位使用 3.3 V。", True),
        ("Use 3.3V here.", "在此使用 13.3 V。", False),
        ("ELECTRICAL CHARACTERISTICS", "電氣特性", True),
        ("PWM", "PWM", True),
        ("The cable.", "cable = 傳輸線。這條傳輸線。", False),
    ],
)
def test_find_problem(source, answer, ok):
    assert (find_problem(source, answer) is None) == ok


def test_tidy():
    assert tidy("選擇 <b1>新專案</b1>.", "Select <b1>New</b1>.") == "選擇 <b1>新專案</b1>。"
    assert tidy("<target>電壓為 3.3 V, 很低</target>", "x") == "電壓為 3.3 V, 很低"
    assert tidy("首先, 打開它:", "First, open it:") == "首先，打開它："
    assert tidy("標題。", "Title") == "標題"


def test_figure_label_keeps_its_period():
    assert tidy("圖 1。", "Figure 1.") == "圖 1."
    assert tidy("使用 Pico 2.", "Use a Pico 2.").startswith("使用 Pico 2")


def two_columns(gutter: float) -> str:
    """A page in the style of a paper: a title above two narrow columns."""
    text = "BT /F2 12 Tf 20 180 Td (A title that crosses both of the columns) Tj ET\n"
    for column, word in enumerate(("left", "right")):
        for row in range(10):
            line = f"The {word} side has words in line {row}"
            x = 20 + column * (112 + gutter)
            y = 160 - row * 10
            text += f"BT /F1 8 Tf {x} {y} Td ({line}) Tj ET\n"
    return text


@pytest.mark.parametrize("gutter", [9, 14, 30])
def test_columns_are_not_mixed(make_pdf, tmp_path, gutter):
    pages = inspect(make_pdf(two_columns(gutter), prepare=add_fonts), tmp_path / "o.pdf")
    texts = [b.source for b in pages[0].blocks if not b.keep]
    assert len(texts) == 3
    assert not any("left" in text and "right" in text for text in texts)


def test_bold_from_latex_font_names():
    for name in ("CMBX10", "ABCDEF+SFBX1000", "NimbusRomNo9L-Medi", "Arial-BoldMT"):
        assert BOLD_FONT.search(name)
    for name in ("CMR10", "NimbusRomNo9L-Regu", "Arial-Medium"):
        assert not BOLD_FONT.search(name)


def test_table_with_one_row_is_kept(make_pdf, tmp_path):
    page = """
    20 60 260 60 re S 200 60 m 200 120 l S
    BT /F1 9 Tf 30 105 Td (Event select) Tj ET
    BT /F1 9 Tf 210 105 Td (Reset value) Tj ET
    """
    pages = inspect(make_pdf(page, prepare=add_fonts), tmp_path / "o.pdf")
    assert [b.kind for b in pages[0].blocks] == ["table"]


def test_only_sentences_in_a_table_are_translated(make_pdf, tmp_path, server):
    page = """
    20 60 260 80 re S 20 120 m 280 120 l S 60 60 m 60 140 l S 230 60 m 230 140 l S
    BT /F1 9 Tf 25 126 Td (Bits) Tj 40 0 Td (Description) Tj 170 0 Td (Reset) Tj ET
    BT /F1 9 Tf 25 108 Td (4:0) Tj 40 0 Td (Selects the event that this new counter) Tj
    0 -11 Td (will count.) Tj 0 -11 Td (0 = No effect) Tj 0 -11 Td (1 sram_base) Tj ET
    BT /F1 9 Tf 235 108 Td (0x1f) Tj ET
    """
    target = tmp_path / "o.pdf"
    source = make_pdf(page, prepare=add_fonts)
    result = translate(source, target, settings=server.settings, bilingual=False)[0]
    texts = [b.source for b in result.blocks if b.kind == "cell"]
    assert texts == ["Selects the event that this new counter will count.", "0 = No effect"]
    assert not result.damaged
    text = pdfplumber.open(target).pages[0].extract_text()
    for same in ("Bits", "Description", "Reset", "4:0", "0x1f", "1 sram_base"):
        assert same in text
    assert "Selects" not in text


def test_new_lines_of_the_author_are_kept(make_pdf, tmp_path):
    page = """BT /F1 9 Tf 20 150 Td (Hold time register) Tj
    0 -11 Td (The bits of this register control the hold time in both the) Tj
    0 -11 Td (master and the slave mode.) Tj
    0 -11 Td (Writes succeed only when it is off.) Tj ET"""
    pages = inspect(make_pdf(page), tmp_path / "o.pdf")
    texts = [b.source for b in pages[0].blocks]
    assert [t.split()[0] for t in texts] == ["Hold", "The", "Writes"]


def test_taiwan_words():
    assert use_local_words("寄存器的比特由總線讀取。", []) == "暫存器的位元由匯流排讀取。"
    assert use_local_words("文字節點與文字段落", []) == "文字節點與文字段落"
    assert use_local_words("寄存器", ["寄存器"]) == "寄存器"


def test_dash_lists(make_pdf, tmp_path):
    page = """BT /F1 9 Tf 20 150 Td (- The device is connected to the host) Tj
    0 -11 Td (- The hub finds an error on the line) Tj ET"""
    blocks = inspect(make_pdf(page), tmp_path / "o.pdf")[0].blocks
    assert [(b.kind, b.source[:3]) for b in blocks] == [("item", "The"), ("item", "The")]


def test_field_names_are_not_sent_to_the_model(make_pdf, tmp_path):
    page = """BT /F2 9 Tf 20 150 Td (SIGNED) Tj /F1 9 Tf (: If SIGNED is set, it grows.) Tj ET
    BT /F2 9 Tf 20 90 Td (NOTE) Tj /F1 9 Tf (: This is only for the first device.) Tj ET"""
    blocks = inspect(make_pdf(page, prepare=add_fonts), tmp_path / "o.pdf")[0].blocks
    assert blocks[0].source == "<x1/>: If SIGNED is set, it grows."
    assert blocks[1].source == "<b1>NOTE</b1>: This is only for the first device."


def test_language_settings():
    source, target = LANGUAGES["zh-CN"], LANGUAGES["zh-TW"]
    assert find_problem("升压输入引脚", "升壓輸入引腳", target) is None
    assert "簡體字" in find_problem("升压输入引脚", "升压輸入引腳", target)
    assert "繁體字" in find_problem("boost input", "升壓输入", source)
    assert "中文" in find_problem("升压输入引脚", "升压 input", LANGUAGES["en"])
    assert use_local_words("寄存器", [], source) == "寄存器"
    assert "日文" in find_problem("lockout with hysteresis", "鎖定與ヒステリシス")


def test_units_and_dates_may_be_translated():
    assert find_problem("Hold it for 50ms.", "請按住 50 毫秒。") is None
    assert find_problem("Hold it for 50ms.", "請按住 5 毫秒。") is not None
    assert find_problem("March 1999", "1999 年 3 月") is None
    assert find_problem("PIN CONNECTION (top view)", "接腳圖（上視圖）") is None


def test_same_language_is_refused(make_pdf, tmp_path, capsys):
    arguments = ["translate", str(make_pdf("")), "-o", str(tmp_path / "o.pdf")]
    assert main([*arguments, "--source", "zh-TW"]) == 2
    assert "same language" in capsys.readouterr().err


def test_old_layouts(make_pdf, tmp_path):
    """Markers drawn as a huge full stop, a "V." that is no list item, hanging labels."""
    page = """BT /F1 34 Tf 20 170 Td (.) Tj /F1 9 Tf 14 0 Td (LATCHING PWM FOR CYCLE CONTROL) Tj ET
    BT /F1 9 Tf 20 140 Td (The threshold of the first device is 8.5 V and 7.9) Tj
    0 -10 Td (V. The second device can operate to a duty cycle) Tj ET
    BT /F2 9 Tf 20 100 Td (Figure 2:) Tj /F1 9 Tf 50 0 Td (Timing resistor against the fre-) Tj
    0 -10 Td (quency) Tj ET"""
    blocks = inspect(make_pdf(page, prepare=add_fonts), tmp_path / "o.pdf")[0].blocks
    sources = [b.source for b in blocks]
    assert sources[0] == "LATCHING PWM FOR CYCLE CONTROL"
    assert sources[1].endswith("8.5 V and 7.9 V. The second device can operate to a duty cycle")
    assert sources[2] == "<b1>Figure 2:</b1> Timing resistor against the frequency"


def test_clear_errors_instead_of_a_traceback(make_pdf, tmp_path, capsys):
    def error(*arguments):
        assert main(["translate", *map(str, arguments), "-o", str(tmp_path / "o.pdf")]) == 2
        return capsys.readouterr().err

    text = tmp_path / "text.pdf"
    text.write_text("not a PDF")
    assert "cannot be read as a PDF" in error(text)

    locked = tmp_path / "locked.pdf"
    with pikepdf.open(make_pdf("")) as pdf:
        pdf.save(locked, encryption=pikepdf.Encryption(owner="test", user="test"))
    assert "password" in error(locked)

    plain = make_pdf("")
    assert "http://" in error(plain, "--url", "nonsense")
    assert "LM Studio" in error(plain, "--url", "http://127.0.0.1:9")
    (tmp_path / "o.report.md").write_text("mine")
    assert "already exists" in error(plain)
    assert (tmp_path / "o.report.md").read_text() == "mine"


def test_scanned_pages_are_mentioned(make_pdf, tmp_path, capsys):
    assert main(["inspect", str(make_pdf("")), "-o", str(tmp_path / "o.pdf")]) == 0
    assert "scanned" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("source", "answer", "ok"),
    [
        ("There is a 2-wire interface.", "這裡有雙線介面。", True),
        ("There are 2 wires.", "這裡有線。", False),
        ("Uses a 1st-order filter.", "使用一階濾波器。", True),
        ("02 July 2026", "2026 年 7 月 2 日", True),
        ("Address 02 is free.", "位址 2 是空的。", False),
        ("At most 64bytes are sent.", "最多傳送 64 位元組。", True),
        ("Increments upon each hit.", "每次命中時增加 1 次。", True),
        ("Increments upon each hit.", "每次命中時增加 7 次。", False),
        ("This clears the shift counter to zero.", "這會 clears the shift counter to 零。", False),
    ],
)
def test_other_forms_of_numbers(source, answer, ok):
    assert (find_problem(source, answer) is None) == ok


def test_boxes_behind_words_in_a_note_move_with_the_words(make_pdf, tmp_path, server):
    """Two touching boxes on the background of a note."""
    page = """
0.95 g 10 80 280 60 re f 0.8 g 82 108 14 10 re f 96 108 14 10 re f 0 g
BT /F1 9 Tf 20 110 Td (Please use the) Tj /F3 7 Tf 63 0 Td (SDA) Tj 14 0 Td (SCL) Tj
/F1 9 Tf 15 0 Td (signals with some care.) Tj ET
"""
    source, target = make_pdf(page, prepare=add_fonts), tmp_path / "out.pdf"
    [result] = translate(source, target, settings=server.settings, bilingual=False)
    [block] = [b for b in result.blocks if not b.keep]
    assert sum(len(span.boxes) for span in block.spans.values()) == 2
