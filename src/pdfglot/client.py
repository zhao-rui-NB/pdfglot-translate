"""Requests to a server with an OpenAI-compatible API, with an optional key and retries."""

from __future__ import annotations

import http.client
import json
import random
import re
import ssl
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

from .model import PdfglotError

KEY_VARIABLE = "PDFGLOT_API_KEY"
TRIES = 5
TIMEOUT_TRIES = 2  # each one may already take minutes
LONGEST_WAIT = 60.0
PARALLEL = 4  # requests at the same time if the server does not say more
MOST_PARALLEL = 32


class RequestFailed(PdfglotError):
    """One request failed. Others may still work."""


class _HttpFailure(RequestFailed):
    def __init__(self, status: int, detail: str):
        super().__init__(f"the model server refused the request ({status}): {detail}")
        self.status, self.detail = status, detail


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would send the key to the new address too."""

    def redirect_request(self, *args: Any) -> None:
        return None


def check_url(url: str) -> None:
    try:
        parts = urlsplit(url)
        usable = parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        usable = False
    if not usable:
        raise PdfglotError("--url must start with http:// or https://, followed by a server")
    if parts.username or parts.password or parts.query:
        raise PdfglotError(f"--url must not contain a password or key, use {KEY_VARIABLE}")


def check_key(key: str | None) -> str | None:
    """The key without surrounding spaces. Its text must not appear in an error."""
    key = (key or "").strip()
    if not re.fullmatch(r"[\x21-\x7e]*", key):
        raise PdfglotError("the API key contains spaces or characters that no key can have")
    return key or None


def is_local(url: str) -> bool:
    """Whether the server runs on this computer, so that no text leaves it."""
    host = urlsplit(url).hostname or ""
    return host in ("localhost", "::1") or bool(re.fullmatch(r"127(?:\.\d+){3}", host))


def is_exposed(url: str) -> bool:
    """Whether others in the network could read what is sent."""
    return urlsplit(url).scheme == "http" and not is_local(url)


class Client:
    def __init__(
        self,
        url: str,
        timeout: float,
        key: str | None = None,
        ask_key: Callable[[], str] | None = None,
    ):
        check_url(url)
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.key = check_key(key)
        self.ask_key = ask_key
        self.wait_unit = 1.0  # seconds before the second try; doubled for each further one
        self.stopped = threading.Event()
        self.answered = False  # whether the model has answered, so the key is known to be right
        self._options: dict[str, Any] = {"temperature": 0, "max_tokens": 2048}
        self._lock = threading.Lock()
        self._opener = urllib.request.build_opener(_NoRedirect)

    def models(self) -> list[str]:
        """The text models the server offers."""
        answer = self._request("/models", patient=False)
        try:
            names = [str(model["id"]) for model in answer["data"]]
        except (KeyError, TypeError) as error:
            raise PdfglotError("the server has no list of models, use --model") from error
        return [name for name in names if "embed" not in name.lower()]

    def find_model(self, wanted: str | None) -> str:
        """The only text model of the server, or the wanted one if the server can be reached."""
        try:
            if wanted:  # only to see whether the server is there
                self._request("/models", patient=False)
                return wanted
            names = self.models()
        except _HttpFailure:
            if wanted:  # not every server has this list, or lets every key read it
                return wanted
            raise
        if len(names) != 1:
            found = ", ".join(names[:20]) + (", …" if len(names) > 20 else "")
            raise PdfglotError(f"choose a model with --model (available: {found or 'none'})")
        return names[0]

    def parallel(self, model: str) -> int:
        """How many requests LM Studio works on at the same time. Other servers do not tell."""
        parts = urlsplit(self.url)
        if parts.scheme != "http":
            return PARALLEL
        request = urllib.request.Request(f"http://{parts.netloc}/api/v1/models")
        try:
            with self._opener.open(request, timeout=5) as response:
                models = json.load(response)["models"]
            loaded = [entry for m in models for entry in m.get("loaded_instances", [])]
            [found] = [entry["config"]["parallel"] for entry in loaded if entry["id"] == model]
            return min(max(int(found), 1), MOST_PARALLEL)
        except (OSError, http.client.HTTPException, ValueError):
            return PARALLEL
        except (LookupError, TypeError, AttributeError):  # another kind of server
            return PARALLEL

    def ask(self, model: str, prompt: str) -> str:
        messages = [{"role": "user", "content": prompt}]
        while True:
            options = dict(self._options)
            try:
                answer = self._request(
                    "/chat/completions", {"model": model, "messages": messages, **options}
                )
                break
            except _HttpFailure as failure:
                if failure.status not in (400, 422) or not self._adapt(options, failure.detail):
                    raise
        self.answered = True
        try:
            return answer["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as error:
            raise RequestFailed("the server sent an answer that is not understood") from error

    def _adapt(self, sent: dict[str, Any], detail: str) -> bool:
        """Leave out an option this model does not accept. Return whether to ask again."""
        with self._lock:
            if sent != self._options:
                return True  # another request has already found out
            if "context" in detail.lower():
                return False  # the text is too long, the option itself is fine
            for name in sent:
                if re.search(rf"\b{name}\b", detail):
                    del self._options[name]
                    if name == "max_tokens":  # models that think first need more room
                        self._options["max_completion_tokens"] = 8192
                    return True
        return False

    def _request(self, path: str, body: dict | None = None, patient: bool = True) -> Any:
        """Send a request. Without ``patient``, a server that cannot be reached fails at once."""
        attempt = 0
        while True:
            attempt += 1
            if self.stopped.is_set():
                raise RequestFailed("stopped")
            wait, tries = None, TRIES
            try:
                return self._send(path, body)
            except urllib.error.HTTPError as error:
                detail = self._read(error)
                if error.code == 401 and not self.key and self.ask_key and not self.answered:
                    self.key = check_key(self.ask_key())
                    if self.key:
                        continue
                failure: PdfglotError = self._explain(error.code, detail)
                if error.code not in (408, 409, 429) and error.code < 500:
                    raise failure from None
                if "insufficient_quota" in detail:
                    raise PdfglotError(f"the account has no credit left: {detail}") from None
                wait = _retry_after(error.headers.get("Retry-After"))
            except (OSError, http.client.HTTPException) as error:
                reason = getattr(error, "reason", error)
                failure = RequestFailed(
                    f"no answer from {self.url} ({self._mask(str(reason))}). "
                    "Start the server in LM Studio and load a model, or pass --url."
                )
                if not patient or isinstance(reason, ssl.SSLCertVerificationError):
                    raise PdfglotError(str(failure)) from None
                if isinstance(reason, TimeoutError):
                    tries = TIMEOUT_TRIES
            except ValueError:
                raise RequestFailed("the server sent an answer that is not understood") from None
            if attempt >= tries:
                raise failure
            if wait is None:
                wait = self.wait_unit * 2 ** (attempt - 1) * random.uniform(0.75, 1.25)
            self.stopped.wait(min(wait, LONGEST_WAIT))

    def _send(self, path: str, body: dict | None) -> Any:
        headers = {"Content-Type": "application/json", "User-Agent": "pdfglot"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        data = json.dumps(body).encode() if body else None
        request = urllib.request.Request(self.url + path, data=data, headers=headers)
        with self._opener.open(request, timeout=self.timeout) as response:
            return json.load(response)

    def _explain(self, status: int, detail: str) -> PdfglotError:
        if status == 401 and not self.key:
            return PdfglotError(
                f"the server needs an API key. Set the environment variable {KEY_VARIABLE}."
            )
        if status == 401:  # the answer is left out, it may repeat parts of the key
            return PdfglotError("the server did not accept the API key")
        if 300 <= status < 400:
            return PdfglotError("the server sends requests to another address, correct --url")
        if status == 402:
            return PdfglotError(f"the account has no credit left: {detail}")
        return _HttpFailure(status, detail)

    def _read(self, error: urllib.error.HTTPError) -> str:
        try:
            text = error.read(4000).decode("utf-8", "replace")
        except (OSError, http.client.HTTPException):
            return ""
        return self._mask(" ".join(text.split()))[:300]

    def _mask(self, text: str) -> str:
        return text.replace(self.key, "***") if self.key else text


def _retry_after(value: str | None) -> float | None:
    """The header holds seconds or a date."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        date = parsedate_to_datetime(value)
        return max(0.0, (date - datetime.now(UTC)).total_seconds())
    except (ValueError, TypeError):
        return None
