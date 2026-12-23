"""The steps of the first start: get a model, on this computer or from a service."""

from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING

from pdfglot.client import is_local
from pdfglot.translate import Settings

from . import lmstudio, screen
from .core import SAMPLE
from .lmstudio import RECOMMENDED
from .widgets import Button, Choice, Field, Progress, Rounded, ScrollArea, Segments

if TYPE_CHECKING:
    from .app import App

WIDTH = 580
PLACES = [("local", "用這台電腦"), ("cloud", "用雲端服務")]
SERVICES = [  # all have the interface of OpenAI
    ("https://api.openai.com/v1", "OpenAI"),
    ("https://generativelanguage.googleapis.com/v1beta/openai", "Google Gemini"),
    ("https://api.deepseek.com/v1", "DeepSeek"),
    ("https://openrouter.ai/api/v1", "OpenRouter"),
]
OTHER = "other"


class Guide(tk.Frame):
    """``refresh`` is called when something about the server has changed."""

    def __init__(self, parent: tk.Misc, app: App):
        self.app, self.look, self.server = app, app.look, app.server
        look, c, px = self.look, self.look.colours, self.look.px
        super().__init__(parent, background=c.centre)
        self.place_name = "local" if is_local(self.server.url) else "cloud"
        known = self.server.url in dict(SERVICES)
        self.service = "" if self.place_name == "local" else self.server.url if known else OTHER
        self.shown: tuple = ()
        self.tried: tuple = ()  # what the last step shows
        self.fields: list[Field] = []
        self.progress: Progress | None = None

        self.area = ScrollArea(self, look, c.centre)
        self.area.pack(fill="both", expand=True)
        self.area.inside.columnconfigure((0, 2), weight=1)
        page = tk.Frame(self.area.inside, background=c.centre)
        page.grid(row=0, column=1, pady=px(24))
        tk.Frame(page, background=c.centre, width=px(WIDTH)).pack()  # keeps the width
        self._text(page, "先準備翻譯用的模型", font=look.title).pack(fill="x")
        intro = "PDFGlot 處理 PDF 和排版，翻譯交給 AI 模型。\n準備一次就好，之後都能直接用。"
        self._text(page, intro, c.quiet).pack(fill="x", pady=(px(6), px(16)))
        Segments(page, look, PLACES, self.place_name, self._set_place).pack(anchor="w")
        self.steps = tk.Frame(page, background=c.centre)
        self.steps.pack(fill="x", pady=(px(4), 0))
        self.last = tk.Frame(page, background=c.centre)  # apart, so that a test changes only this
        self.last.pack(fill="x")
        row = tk.Frame(page, background=c.centre)
        row.pack(fill="x", pady=(px(14), 0))
        self.start = Button(row, look, "開始使用", app.close_guide, primary=True)
        self.start.pack(side="left")
        text = "關閉" if app.preferences.guided else "先跳過"
        Button(row, look, text, app.close_guide, quiet=True).pack(side="left", padx=px(8))
        self._find_server()
        self.refresh()

    def _find_server(self) -> None:
        """The port of LM Studio may be another one than usual."""
        url = lmstudio.local_url()
        if self.server.url == Settings.url != url:
            self.server.set_url(url)

    def _set_place(self, name: str) -> None:
        self.place_name = name
        if name == "local" and not is_local(self.server.url):
            self.service = ""
            self.server.set_url(lmstudio.local_url())
        self.refresh(by_person=True)

    # ------------------------------------------------------------ what is shown

    def refresh(self, by_person: bool = False) -> None:
        """Build the steps again if they look different now, but not while somebody types."""
        if not by_person and any(field.entry.get() != field.value for field in self.fields):
            return
        server = self.server
        shown = (
            self.place_name, self.service, server.url, server.connecting, server.starting,
            server.problem, tuple(server.models), server.model, server.arrived is None,
            server.download_problem, server.refreshing, server.refreshed, lmstudio.is_installed(),
        )  # fmt: skip
        if shown != self.shown:
            self.shown, self.fields, self.progress = shown, [], None
            _clear(self.steps)
            if self.place_name == "local":
                self._build_local()
            else:
                self._build_cloud()
        here = is_local(server.url) == (self.place_name == "local")
        ready = server.connected and bool(server.model) and server.arrived is None
        can_try = here and (ready or self.place_name == "cloud")
        tried = can_try, self.place_name, server.trying, server.answer, server.answer_problem
        if tried != self.tried:
            self.tried = tried
            _clear(self.last)
            if can_try:
                self._build_try()
            self.start.enable(bool(server.answer) and here)
        if self.progress:
            self.progress.show(server.arrived)
            self.share["text"] = f"{server.arrived:.0%}"

    def _step(
        self, title: str, text: str, done: bool, colour: str = "", into: tk.Frame | None = None
    ) -> tk.Frame:
        """A card with a sign, a title and a text. More can be packed into the result."""
        look, c, px = self.look, self.look.colours, self.look.px
        card = Rounded(into or self.steps, look, c.side, c.line, width=1, height=1)
        card.pack(fill="x", pady=(px(10), 0))
        card.sign = look.sign("done" if done else "waiting")  # Tk does not keep it alive
        tk.Label(card, image=card.sign, background=c.side).pack(
            side="left", anchor="n", padx=(px(14), 0), pady=px(12)
        )
        inside = tk.Frame(card, background=c.side)
        inside.pack(side="left", fill="x", expand=True, padx=px(12), pady=px(11))
        self._text(inside, title, font=look.bold).pack(fill="x")
        if text:
            self._text(inside, text, colour or c.quiet).pack(fill="x", pady=(px(2), 0))
        return inside

    def _text(self, into: tk.Frame, text: str, colour: str = "", font=None) -> tk.Label:
        """The width is fixed, or cards and texts would keep changing each other's."""
        look = self.look
        return tk.Label(
            into, text=text, font=font or look.text, foreground=colour or look.colours.text,
            background=str(into["background"]), wraplength=look.px(WIDTH - 70), justify="left",
            anchor="w",
        )  # fmt: skip

    def _button(self, into: tk.Frame, text: str, command, primary: bool = False) -> Button:
        button = Button(into, self.look, text, command, primary=primary)
        button.pack(anchor="w", pady=(self.look.px(8), 0))
        return button

    def _label(self, into: tk.Frame, text: str) -> None:
        self._text(into, text).pack(fill="x", pady=(self.look.px(8), self.look.px(4)))

    def _field(self, into: tk.Frame, *options, **more) -> None:
        self.fields.append(Field(into, self.look, *options, **more))
        self.fields[-1].pack(fill="x")

    # ------------------------------------------------------------ on this computer

    def _build_local(self) -> None:
        server, c = self.server, self.look.colours
        installed = server.connected or lmstudio.is_installed()
        text = "免費的程式，用來在自己的電腦上執行模型。文件內容不會傳到網路上。"
        step = self._step("1. 安裝 LM Studio", "已經有了" if installed else text, installed)
        if not installed:
            self._button(step, "到官方網站下載", lambda: screen.show(lmstudio.WEBSITE), True)
            hint = "裝好以後先打開一次，這裡會自己發現。"
            self._text(step, hint, c.quiet).pack(fill="x", pady=(self.look.px(8), 0))

        if server.connected:
            text = f"已經連上 {server.url}"
        elif server.starting:
            text = "正在啟動，請等一下"
        elif server.connecting:
            text = "正在連接"
        else:
            text = "讓 PDFGlot 可以把文字交給模型。"
        step = self._step("2. 啟動伺服器", text, server.connected)
        if installed and server.problem:
            self._button(step, "再試一次" if server.starting else "啟動", server.start, True)
            hint = "如果一直沒有連上，請打開 LM Studio 的 Developer 頁面，啟動伺服器。"
            self._text(step, hint, c.quiet).pack(fill="x", pady=(self.look.px(8), 0))
        if server.problem:
            self._add_refresh(step, "重新檢查")

        self._build_model()

    def _build_model(self) -> None:
        server, look, px = self.server, self.look, self.look.px
        text = (
            f"推薦 {RECOMMENDED.title}，專門用來翻譯的小模型，這個專案就是用它測試的。\n"
            f"需要下載 {RECOMMENDED.size}。"
        )
        ready = server.connected and bool(server.model) and server.arrived is None
        if ready and len(server.models) == 1:
            text = f"使用 {server.model}"
        elif server.connected and server.models:
            text = "有好幾個模型，選一個來用。"
        step = self._step("3. 準備模型", text, ready)
        if not server.connected:
            return
        if server.arrived is not None:
            row = tk.Frame(step, background=str(step["background"]))
            row.pack(fill="x", pady=(px(10), 0))
            self.progress = Progress(row, look)
            self.progress.pack(side="left")
            self.share = tk.Label(row, font=look.text, background=str(step["background"]),
                                  foreground=look.colours.text)  # fmt: skip
            self.share.pack(side="left", padx=px(10))
            hint = "由 LM Studio 下載，完成後會自動載入。要暫停或取消，請到 LM Studio。"
            self._text(step, hint, look.colours.quiet).pack(fill="x", pady=(px(6), 0))
            return
        if len(server.models) > 1:
            self._choose_model(step)
        self._add_refresh(step, "重新整理模型清單")
        if RECOMMENDED.name not in server.models:
            text = f"下載 {RECOMMENDED.title}（{RECOMMENDED.size}）"
            self._button(step, text, server.download, not server.models)
        if server.download_problem:
            self._warn(step, server.download_problem)

    def _choose_model(self, step: tk.Frame) -> None:
        names = [(name, name) for name in self.server.models]
        current = self.server.model or "請選擇"
        Choice(step, self.look, names, current, self.server.set_model).pack(
            fill="x", pady=(self.look.px(8), 0)
        )

    def _add_refresh(self, step: tk.Frame, text: str) -> None:
        """A button that asks the server again, and what came of it."""
        row = tk.Frame(step, background=str(step["background"]))
        row.pack(fill="x")
        button = self._button(row, text, self._refresh_models)
        button.pack(side="left")
        button.enable(not (self.server.refreshing or self.server.connecting))
        note = self._text(row, self.server.models_note(), self.look.colours.quiet)
        note["wraplength"] = self.look.px(WIDTH - 240)
        note.pack(side="left", padx=self.look.px(10), pady=(self.look.px(8), 0))

    def _warn(self, step: tk.Frame, text: str) -> None:
        self._text(step, text, self.look.colours.warn).pack(fill="x", pady=(self.look.px(8), 0))

    # ------------------------------------------------------------ from a service

    def _build_cloud(self) -> None:
        server, look, c = self.server, self.look, self.look.colours
        remote = not is_local(server.url)
        text = "文件的文字會傳到那家公司，也可能要付費。有保密限制的文件，請用自己電腦上的模型。"
        step = self._step("1. 選擇服務", text, remote, c.warn)
        self._label(step, "服務")
        choices = [*SERVICES, (OTHER, "其他（OpenAI 相容的服務）")]
        Choice(step, look, choices, self.service or "請選擇", self._set_service).pack(fill="x")
        if self.service == OTHER:
            self._label(step, "網址")
            self._field(step, server.url if remote else "", self._set_url)
        if not remote:
            return

        text = "在服務的網站上建立。只留到關閉 App，不會存檔，所以下次打開要再填一次。"
        step = self._step("2. 填入 API 金鑰", text, bool(server.key))
        self._label(step, "金鑰")
        self._field(step, server.key, server.set_key, show="•")

        step = self._step("3. 選擇模型", "", bool(server.model))
        if server.models:
            self._choose_model(step)
        elif not server.connecting:
            self._label(step, "模型名稱")
            self._field(step, self.app.preferences.model, server.set_model)
        self._add_refresh(step, "重新整理模型清單")

    def _set_service(self, url: str) -> None:
        self.service = url
        if url == OTHER:
            self.refresh(by_person=True)
        else:
            self.server.set_url(url)

    def _set_url(self, url: str) -> None:
        if url.strip():
            self.server.set_url(url)

    # ------------------------------------------------------------ the last step

    def _build_try(self) -> None:
        server, look, px = self.server, self.look, self.look.px
        if self.place_name == "local":
            text = "第一次要先載入模型，可能需要一分鐘。"
        else:
            text = "會把下面這句話傳過去，確認金鑰和模型都能用。"
        step = self._step("4. 測試連線", text, bool(server.answer), into=self.last)
        self._text(step, SAMPLE).pack(fill="x", pady=(px(8), 0))
        if server.answer:
            self._text(step, server.answer, font=look.bold).pack(fill="x", pady=(px(2), 0))
        if server.answer_problem:
            self._warn(step, f"沒有成功：{server.answer_problem}")
        text = "正在測試" if server.trying else "再測一次" if server.answer else "測試連線"
        button = self._button(step, text, self._try_out, not server.answer)
        button.enable(not server.trying)

    def _finish_fields(self) -> None:
        """A click on a button does not leave the field."""
        for field in list(self.fields):
            field.finish()

    def _refresh_models(self) -> None:
        self._finish_fields()
        self.server.refresh()

    def _try_out(self) -> None:
        self._finish_fields()
        self.server.try_out()


def _clear(frame: tk.Frame) -> None:
    for child in frame.winfo_children():
        child.destroy()
    frame.configure(height=1)  # it keeps its height if nothing new comes
