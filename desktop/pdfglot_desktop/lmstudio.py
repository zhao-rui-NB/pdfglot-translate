"""LM Studio on this computer: find it, start its server, and get the recommended model."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from pdfglot.client import Client
from pdfglot.model import PdfglotError
from pdfglot.translate import Settings

from . import screen

WEBSITE = "https://lmstudio.ai/download"
PAUSE = 1.0  # seconds between two looks at a download


@dataclass(frozen=True)
class Model:
    title: str
    name: str  # in the list of the server
    page: str
    quantization: str
    size: str


# The one that all examples and measurements of the project were made with. Apache-2.0
RECOMMENDED = Model(
    "Hy-MT3 1.8B",
    "hy-mt3-1.8b",
    "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF",
    "Q8_0",
    "1.9 GB",
)
CONTEXT = 8192  # tokens, as in the measurements


def _home() -> Path:
    """The folder can be moved. LM Studio then leaves a note where it is."""
    try:
        note = Path.home() / ".lmstudio-home-pointer"
        return Path(note.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return Path.home() / ".lmstudio"


def _command() -> Path | None:
    """Its command line tool, which is there after LM Studio was opened once."""
    path = _home() / "bin" / ("lms.exe" if sys.platform == "win32" else "lms")
    return path if path.is_file() else None


def _window() -> Path | None:
    if sys.platform == "win32":
        import winreg

        try:
            link = r"Software\Classes\lmstudio\shell\open\command"
            path = Path(winreg.QueryValue(winreg.HKEY_CURRENT_USER, link).split('"')[1])
        except (OSError, IndexError):
            return None
        return path if path.is_file() else None
    path = Path("/Applications/LM Studio.app")
    return path if sys.platform == "darwin" and path.is_dir() else None


def is_installed() -> bool:
    return bool(_command() or _window())


def start() -> None:
    """Start the server, or at least LM Studio. Only the server can tell whether it worked."""
    command, window = _command(), _window()
    hidden = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    quiet = subprocess.DEVNULL
    try:
        if command:
            subprocess.Popen(
                [command, "server", "start"], creationflags=hidden, env=screen.outside(),
                stdin=quiet, stdout=quiet, stderr=quiet,
            )  # fmt: skip
        elif window:
            screen.show(window)
    except OSError:
        pass  # the guide says how to do it by hand


def local_url() -> str:
    """The address of the server. The port can be changed in LM Studio."""
    try:
        file = _home() / ".internal" / "http-server-config.json"
        port = int(json.loads(file.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, LookupError, TypeError):
        return Settings.url
    return f"http://127.0.0.1:{port}/v1"


def download(url: str, key: str | None, model: Model = RECOMMENDED) -> Iterator[float]:
    """Let LM Studio download and load the model. Yields how much has arrived, 0 to 1."""
    parts = urlsplit(url)
    client = Client(f"{parts.scheme}://{parts.netloc}/api/v1", Settings.timeout, key)
    wanted = {"model": model.page, "quantization": model.quantization}
    job = client.request("/models/download", wanted, patient=False)
    try:
        while job["status"] in ("downloading", "paused"):
            yield job.get("downloaded_bytes", 0) / (job.get("total_size_bytes") or 1)
            time.sleep(PAUSE)
            job = client.request(f"/models/download/status/{job['job_id']}")
        if job["status"] not in ("completed", "already_downloaded"):
            raise PdfglotError("LM Studio could not download the model")
        yield 1.0
        models = client.request("/models")["models"]
        if not any(m["key"] == model.name and m["loaded_instances"] for m in models):
            wanted = {"model": model.name, "context_length": CONTEXT}
            client.request("/models/load", wanted, patient=False)
    except (LookupError, TypeError, AttributeError) as error:
        raise PdfglotError("the server sent an answer that is not understood") from error
