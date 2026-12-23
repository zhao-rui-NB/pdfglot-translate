"""The model server: whether it is there, which model is used, and what is asked of it."""

from __future__ import annotations

from time import strftime
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from pdfglot.client import is_local
from pdfglot.translate import Settings

from . import lmstudio
from .lmstudio import RECOMMENDED

if TYPE_CHECKING:
    from .app import App
    from .tab import Tab

SOON, LATER = 5000, 30000  # milliseconds until the server is asked again


class Server:
    """The key is only here, so it is gone when the app closes."""

    def __init__(self, app: App):
        self.app, self.preferences = app, app.preferences
        self.key = ""
        self.models: list[str] = []
        self.connecting = True
        self.refreshing = False  # the person asked for the models again
        self.refreshed = ""  # when they came
        self.problem = ""  # why the server cannot be used
        self.starting = False  # the person asked for it
        self.arrived: float | None = None  # share of a model that is being downloaded
        self.download_problem = ""
        self.trying = False  # one sentence, to see whether everything works
        self.answer = self.answer_problem = ""
        self.timer: str | None = None
        self.worker: Tab | None = None  # its process waits for the server

    @property
    def url(self) -> str:
        return self.preferences.url

    @property
    def connected(self) -> bool:
        return not self.connecting and not self.problem

    @property
    def model(self) -> str:
        """The model that will translate, or nothing if a person has to choose."""
        wanted = self.preferences.model
        if wanted:
            return wanted if wanted in self.models or not self.models else ""
        return self.models[0] if len(self.models) == 1 else ""

    def status(self) -> str:
        if self.arrived is not None:
            return f"正在下載模型 {self.arrived:.0%}"
        if self.connecting:
            return "正在連接模型伺服器"
        if self.problem:
            return "模型伺服器沒有連上"
        if not self.models:
            return "已連線，但是沒有載入模型"
        return f"模型已連線：{self.model or '請選擇模型'}"

    def models_note(self) -> str:
        """What the last question for the models has brought."""
        if self.connecting or self.refreshing:
            return "正在讀取模型清單"
        if self.problem:
            text = f"讀不到模型清單：{self.problem}"
        elif self.models:
            text = f"找到 {len(self.models)} 個模型"
        else:
            text = "已經連上，但是伺服器沒有模型"
        return f"{text}（{self.refreshed} 更新）" if self.refreshed else text

    # ------------------------------------------------------------ connection

    def check(self) -> None:
        """Ask for the models, after a setting has changed."""
        self.models, self.connecting, self.problem, self.refreshed = [], True, "", ""
        self.answer = self.answer_problem = ""
        self.trying = False
        self._ask()
        self.app.server_changed()

    def refresh(self) -> None:
        """Ask for the models because the person wants to. The old ones stay until then."""
        self.refreshing = True
        self._ask()
        self.app.server_changed()

    def _send(self, *command: object) -> None:
        self.worker = self.app.tab
        self.worker.send(*command)

    def lost(self, tab: Tab) -> None:
        """The process of a document has ended, and with it what it was waiting for."""
        if tab is self.worker:
            self.arrived, self.trying = None, False
            self._ask()

    def _ask(self) -> None:
        if self.timer:
            self.app.root.after_cancel(self.timer)
            self.timer = None
        self._send("models", self.url, self.key or None)

    def on_models(self, tab: Tab, url: str, models: list[str], problem: str | None) -> None:
        if url != self.url:
            return
        before = self.models
        self.models, self.connecting, self.problem = models, False, problem or ""
        self.starting = self.starting and bool(problem)
        if self.refreshing:
            self.refreshing, self.refreshed = False, strftime("%H:%M:%S")
        if len(models) > 1 and RECOMMENDED.name in models and not self.preferences.model:
            self.app.set_preference("model", RECOMMENDED.name)
        self.app.server_changed(models != before)
        # Look again, so that starting LM Studio later is noticed
        if self.timer:
            self.app.root.after_cancel(self.timer)
        wait = SOON if not models and is_local(url) else LATER
        self.timer = self.app.root.after(wait, self._ask)

    def set_url(self, url: str) -> None:
        url = url.strip() or Settings.url
        if _host(url) != _host(self.url):  # never send a key to another server
            self.key = ""
            self.app.set_preference("model", "")
        self.app.set_preference("url", url)
        self.check()
        self.app.server_changed(True)

    def set_model(self, model: str) -> None:
        self.app.set_preference("model", model.strip())
        self.check()
        self.app.server_changed(True)

    def set_key(self, key: str) -> None:
        self.key = key.strip()
        self.check()

    # ------------------------------------------------------------ first steps

    def start(self) -> None:
        self.starting = True
        lmstudio.start()
        self.app.server_changed()

    def download(self) -> None:
        if self.arrived is None:
            self.arrived, self.download_problem = 0.0, ""
            self._send("download", self.url, self.key or None)
            self.app.server_changed()

    def on_download(self, tab: Tab, share: float) -> None:
        self.arrived = share
        self.app.server_changed()

    def on_downloaded(self, tab: Tab, problem: str | None) -> None:
        self.arrived, self.download_problem = None, problem or ""
        if problem:
            self.app.server_changed()
        else:
            self.app.set_preference("model", RECOMMENDED.name)
            self.check()

    def try_out(self) -> None:
        if not self.trying:
            self.trying, self.answer, self.answer_problem = True, "", ""
            self._send("try", self.url, self.preferences.model or None, self.key or None)
            self.app.server_changed()

    def on_tried(
        self, tab: Tab, url: str, model: str | None, answer: str | None, problem: str | None
    ) -> None:
        if self.trying and (url, model) == (self.url, self.preferences.model or None):
            self.trying, self.answer, self.answer_problem = False, answer or "", problem or ""
            self.app.server_changed()


def _host(url: str) -> str:
    try:
        return urlsplit(url).netloc.lower()
    except ValueError:
        return url
