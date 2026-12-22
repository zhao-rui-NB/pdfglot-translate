"""Keys, retries and continuing after a stop, with a server that can misbehave."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pdfglot import client as client_module
from pdfglot.cli import main
from pdfglot.client import Client, RequestFailed, check_key, is_exposed
from pdfglot.model import PdfglotError
from pdfglot.pipeline import translate
from pdfglot.progress import ProgressFile, progress_path
from pdfglot.translate import Settings, Translator

KEY = "sk-secret-123"
WORDS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth")
PAGE = "\n".join(
    f"BT /F1 9 Tf 20 {180 - 22 * i} Td (This is the {word} line of the page.) Tj ET"
    for i, word in enumerate(WORDS)
)


class Server(ThreadingHTTPServer):
    """``rule(number, body, headers)`` returns None or (status, headers, text) to refuse."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.rule = lambda number, body, headers: None
        self.requests: list[dict] = []
        self.headers: list = []
        self.lock = threading.Lock()
        self.url = f"http://127.0.0.1:{self.server_port}/v1"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _answer(self, status, headers, text):
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(text.encode())

    def do_GET(self):
        self.server.headers.append(self.headers)
        self._answer(200, {}, json.dumps({"data": [{"id": "fake"}]}))

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with self.server.lock:
            self.server.requests.append(body)
            self.server.headers.append(self.headers)
            refusal = self.server.rule(len(self.server.requests), body, self.headers)
        answer = json.dumps({"choices": [{"message": {"content": "這是頁面上的一行文字"}}]})
        self._answer(*(refusal or (200, {}, answer)))


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(client_module.random, "uniform", lambda low, high: 0.0)
    monkeypatch.delenv(client_module.KEY_VARIABLE, raising=False)
    http = Server()
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield http
    http.shutdown()
    http.server_close()


def needs_key(number, body, headers):
    if headers["Authorization"] != f"Bearer {KEY}":
        return 401, {}, f"wrong key {headers['Authorization']}"
    return None


def test_key_is_sent_only_if_there_is_one(server):
    Client(server.url, 5).ask("fake", "Hello")
    assert server.headers[-1]["Authorization"] is None
    Client(server.url, 5, KEY + "\n").ask("fake", "Hello")
    assert server.headers[-1]["Authorization"] == f"Bearer {KEY}"


def test_key_is_asked_for_once(server):
    server.rule = needs_key
    asked = []
    client = Client(server.url, 5, ask_key=lambda: asked.append(1) or KEY)
    assert client.ask("fake", "Hello") and client.ask("fake", "Hello")
    assert len(asked) == 1


def test_wrong_or_missing_key_stops_at_once(server, make_pdf, tmp_path, monkeypatch, capsys):
    server.rule = needs_key
    command = ["translate", str(make_pdf(PAGE)), "-o", str(tmp_path / "o.pdf"), "--url", server.url]
    assert main(command) == 2
    assert client_module.KEY_VARIABLE in capsys.readouterr().err
    monkeypatch.setenv(client_module.KEY_VARIABLE, "sk-wrong-456")
    assert main(command) == 2
    error = capsys.readouterr().err
    assert "did not accept" in error and "sk-wrong-456" not in error
    assert len(server.requests) == 2
    assert not (tmp_path / "o.pdf").exists() and not progress_path(tmp_path / "o.pdf").exists()


def test_key_does_not_leak(server):
    server.rule = lambda number, body, headers: (404, {}, f"no model for {KEY}")
    with pytest.raises(PdfglotError) as error:
        Client(server.url, 5, KEY).ask("fake", "Hello")
    assert KEY not in str(error.value) and "***" in str(error.value)
    assert KEY not in repr(Settings(key=KEY))
    with pytest.raises(PdfglotError) as error:
        check_key("sk secret")
    assert "secret" not in str(error.value)
    for url in ("https://me:pass@host/v1", "https://host/v1?key=pass"):
        with pytest.raises(PdfglotError) as error:
            Client(url, 5)
        assert "pass@" not in str(error.value) and "key=pass" not in str(error.value)


def test_redirects_are_refused(server):
    other = Server()
    threading.Thread(target=other.serve_forever, daemon=True).start()
    server.rule = lambda number, body, headers: (307, {"Location": other.url}, "")
    with pytest.raises(PdfglotError, match="another address"):
        Client(server.url, 5, KEY).ask("fake", "Hello")
    assert not other.headers
    other.shutdown()
    other.server_close()


def test_unencrypted_servers():
    assert is_exposed("http://example.com/v1") and is_exposed("http://192.168.1.5:1234/v1")
    assert not is_exposed("https://example.com/v1") and not is_exposed("http://127.0.0.1:1234/v1")


@pytest.mark.parametrize("status", [429, 500, 503])
def test_busy_server_is_asked_again(server, status):
    server.rule = lambda number, body, headers: (status, {}, "busy") if number < 3 else None
    assert Client(server.url, 5).ask("fake", "Hello")
    assert len(server.requests) == 3


def test_retry_after_is_respected_up_to_a_limit(server, monkeypatch):
    waits = []
    client = Client(server.url, 5)
    monkeypatch.setattr(client.stopped, "wait", waits.append)
    answers = {1: "7", 2: "99999"}
    server.rule = lambda number, body, headers: (
        (429, {"Retry-After": answers[number]}, "") if number in answers else None
    )
    assert client.ask("fake", "Hello")
    assert waits == [7, client_module.LONGEST_WAIT]


def test_no_credit_is_not_retried(server):
    server.rule = lambda number, body, headers: (429, {}, '{"code": "insufficient_quota"}')
    with pytest.raises(PdfglotError, match="credit"):
        Client(server.url, 5).ask("fake", "Hello")
    assert len(server.requests) == 1


def test_unsupported_options_are_left_out(server):
    def rule(number, body, headers):
        for name in ("temperature", "max_tokens"):
            if name in body:
                return 400, {}, f"Unsupported parameter: '{name}'. Use 'max_completion_tokens'."
        return None

    server.rule = rule
    client = Client(server.url, 5)
    assert client.ask("fake", "Hello")
    assert len(server.requests) == 3
    assert client.ask("fake", "Hello")
    assert len(server.requests) == 4  # remembered
    assert "max_completion_tokens" in server.requests[-1]


def test_text_too_long_does_not_change_the_options(server):
    server.rule = lambda number, body, headers: (400, {}, "context length exceeded, max_tokens")
    with pytest.raises(RequestFailed):
        Client(server.url, 5).ask("fake", "Hello")
    assert len(server.requests) == 1


def run(server, source, target, **settings):
    return translate(source, target, settings=Settings(url=server.url, workers=1, **settings))


def texts(server):
    return {body["messages"][0]["content"] for body in server.requests}


def test_continue_after_the_server_went_down(server, make_pdf, tmp_path):
    source, target = make_pdf(PAGE), tmp_path / "out" / "o.pdf"
    server.rule = lambda number, body, headers: (503, {}, "down") if number > 3 else None
    with pytest.raises(PdfglotError, match="in a row|failed requests"):
        run(server, source, target)
    path = progress_path(target)
    assert not target.exists() and len(ProgressFile(path).texts) == 3
    path.write_bytes(path.read_bytes() + b'{"key": "cut')  # as after a power failure

    done = {body["messages"][0]["content"] for body in server.requests[:3]}
    server.requests.clear()
    server.rule = lambda number, body, headers: None
    [result] = run(server, source, target)
    assert len(result.placed) == len(WORDS)
    assert len(server.requests) == len(WORDS) - 3 and not done & texts(server)
    assert target.exists() and not path.exists()


def test_changed_settings_translate_again(server, make_pdf, tmp_path):
    source, target = make_pdf(PAGE), tmp_path / "o.pdf"
    server.rule = lambda number, body, headers: (503, {}, "down") if number > 3 else None
    with pytest.raises(PdfglotError):
        run(server, source, target)
    server.requests.clear()
    server.rule = lambda number, body, headers: None
    run(server, source, target, glossary={"unused": "沒用到"})
    assert len(server.requests) == len(WORDS)


def test_one_failure_keeps_the_original_and_is_reported(server, make_pdf, tmp_path, capsys):
    target = tmp_path / "o.pdf"
    command = ["translate", str(make_pdf(PAGE)), "-o", str(target), "--url", server.url]
    server.rule = lambda number, body, headers: (
        (500, {}, "broken") if "third" in body["messages"][0]["content"] else None
    )
    assert main(command) == 1
    assert "did not answer some requests" in capsys.readouterr().err
    assert "broken" in (tmp_path / "o.report.md").read_text(encoding="utf-8")

    target.unlink()
    (tmp_path / "o.report.md").unlink()
    server.requests.clear()
    server.rule = lambda number, body, headers: None
    assert main(command) == 0
    assert len(server.requests) == 1 and not progress_path(target).exists()


def test_ctrl_c_keeps_what_is_done(server, make_pdf, tmp_path, monkeypatch, capsys):
    target, add = tmp_path / "o.pdf", ProgressFile.add

    def add_and_stop(self, key, text):
        add(self, key, text)
        if len(self.texts) == 4:
            raise KeyboardInterrupt

    monkeypatch.setattr(ProgressFile, "add", add_and_stop)
    command = ["translate", str(make_pdf(PAGE)), "-o", str(target), "--url", server.url]
    assert main(command) == 130
    assert "same command" in capsys.readouterr().err
    monkeypatch.setattr(ProgressFile, "add", add)
    while any("ThreadPool" in thread.name for thread in threading.enumerate()):
        time.sleep(0.01)  # requests that were already on their way
    server.requests.clear()
    assert main(command) == 0
    assert len(server.requests) <= len(WORDS) - 4


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"models": [{"loaded_instances": [{"id": "fake", "config": {"parallel": 16}}]}]}, 16),
        ({"models": [{"loaded_instances": [{"id": "other", "config": {"parallel": 16}}]}]}, 4),
        ({"models": [{"loaded_instances": [{"id": "fake", "config": {"parallel": 999}}]}]}, 32),
        ({"data": []}, 4),
        ({"models": ["fake"]}, 4),
        ([], 4),
    ],
)
def test_parallel_setting_of_lm_studio(server, monkeypatch, answer, expected):
    monkeypatch.setattr(
        Handler, "do_GET", lambda self: self._answer(200, {}, json.dumps(answer)), raising=True
    )
    assert Client(server.url, 5).parallel("fake") == expected


def test_a_lost_name_is_explained_in_the_second_request(server):
    """The model is told right away that the name stays as it is."""
    translator = Translator(Settings(url=server.url, workers=1))
    text, problem = translator.translate("Issue RESTART after this command")
    assert text is None and "RESTART" in problem
    assert "RESTART 翻譯成 RESTART" in server.requests[1]["messages"][0]["content"]
