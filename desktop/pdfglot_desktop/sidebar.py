"""The icon bar at the far left and the five panels that open next to it."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from pdfglot.client import MOST_PARALLEL, PARALLEL, is_local
from pdfglot.languages import TESTED
from pdfglot.model import PdfglotError
from pdfglot.translate import load_glossary

from . import screen
from .look import BADGE, FOCUS, Look
from .messages import in_chinese
from .widgets import (
    Button,
    Choice,
    Field,
    Paragraph,
    Row,
    RowList,
    ScrollArea,
    Segments,
    Tip,
    follow_keyboard,
)

if TYPE_CHECKING:
    from .app import App

PANELS = {
    "files": "檔案",
    "review": "需要查看",
    "glossary": "詞彙表",
    "translation": "翻譯設定",
    "settings": "設定",
}
LANGUAGE_NAMES = {"en": "英文", "zh-TW": "繁體中文（台灣）", "zh-CN": "簡體中文"}


class IconBar(tk.Frame):
    def __init__(self, parent: tk.Misc, look: Look, pick: Callable[[str], object]):
        c, px = look.colours, look.px
        super().__init__(parent, background=c.bar, width=px(50))
        self.pack_propagate(False)
        self.look, self.badge = look, 0
        self.current: str | None = None
        self.over = self.ring = ""
        self.buttons: dict[str, tk.Canvas] = {}
        for name, title in PANELS.items():
            button = tk.Canvas(
                self, width=px(50), height=px(50), background=c.bar, highlightthickness=0,
                takefocus=True, cursor="hand2",
            )  # fmt: skip
            button.pack(side="bottom" if name == "settings" else "top")
            for event in ("<Button-1>", "<Return>", "<space>"):
                button.bind(event, lambda e, n=name: pick(n))
            button.bind("<Enter>", lambda e, n=name: self._mark(over=n))
            button.bind("<Leave>", lambda e: self._mark(over=""))
            follow_keyboard(button, lambda on, n=name: self._mark(ring=n if on else ""))
            Tip(button, look, title)
            self.buttons[name] = button

    def _mark(self, **names: str) -> None:
        for kind, name in names.items():
            setattr(self, kind, name)
        self.draw()

    def show(self, current: str | None, badge: int) -> None:
        self.current, self.badge = current, badge
        self.draw()

    def draw(self) -> None:
        look, c, px = self.look, self.look.colours, self.look.px
        self.shapes = []  # Tk does not keep them alive

        def put(button: tk.Canvas, x: int, y: int, picture: tk.PhotoImage) -> None:
            self.shapes.append(picture)
            button.create_image(x, y, image=picture)

        for name, button in self.buttons.items():
            on = name == self.current
            button.delete("all")
            if on or name in (self.over, self.ring):
                fill, edge = c.hover if on or name == self.over else c.bar, ""
                if name == self.ring:
                    edge = FOCUS
                put(button, px(25), px(25), look.rounded(px(40), px(40), fill, c.bar, edge, 8))
            put(button, px(25), px(25), look.icon(name, c.link if on else c.quiet, 24))
            if name == "review" and self.badge:
                text = str(self.badge) if self.badge < 100 else "99+"
                high = px(17)
                wide = max(high, look.small.measure(text) + px(9))
                x, y = px(46) - wide // 2, px(36)
                put(button, x, y, look.rounded(wide, high, BADGE, c.hover if on else c.bar, "", 9))
                button.create_text(x, y, text=text, font=look.small, fill="white")


class Panel(tk.Frame):
    """Basis of all panels. ``refresh`` is called when something of the app has changed."""

    def __init__(self, parent: tk.Misc, app: App, name: str):
        self.app, self.look = app, app.look
        c, px = self.look.colours, self.look.px
        super().__init__(parent, background=c.side)
        self._add(tk.Label(self, text=PANELS[name], font=self.look.text, background=c.side,
                           foreground=c.text, anchor="w"), 10)  # fmt: skip
        self.build(px)
        self.refresh()

    def _add(self, widget: tk.Widget, above: int = 0, into: tk.Misc | None = None) -> tk.Widget:
        widget.pack(in_=into, fill="x", padx=self.look.px(14), pady=(self.look.px(above), 0))
        return widget

    def build(self, px: Callable[[float], int]) -> None:
        raise NotImplementedError

    def refresh(self) -> None:
        pass


class FilesPanel(Panel):
    def build(self, px) -> None:
        app, look, c = self.app, self.look, self.look.colours
        self._add(Button(self, look, "開啟 PDF", app.ask_file), 10)
        self.name = self._add(Paragraph(self, look, "", font=look.bold), 12)
        self.work = Button(self, look, "", app.start_or_pause, primary=True)
        self.pages = RowList(self, look, lambda number: app.go_to(number))
        opened = {str(tab.path) for tab in app.tabs}
        recent = [Path(path) for path in app.preferences.recent if path not in opened]
        if recent:
            self.recent = RowList(self, look, lambda path: app.open(path))
            self.recent.canvas.configure(height=min(len(recent), 5) * self.recent.height)
            self.recent.show([Row(path, path.name) for path in recent])
            self.recent.pack(side="bottom", fill="x", pady=(0, px(8)))
            title = tk.Label(self, text="最近開啟", font=look.text, background=c.side,
                             foreground=c.quiet, anchor="w")  # fmt: skip
            title.pack(side="bottom", fill="x", padx=px(14), pady=(px(8), px(4)))

    def refresh(self) -> None:
        app, c = self.app, self.look.colours
        if not app.tab.path:
            self.name["text"] = "還沒有開啟檔案"
            return
        self.name["text"] = app.tab.path.name
        if not self.pages.winfo_manager():
            self._add(self.work, 10)
            self.pages.pack(fill="both", expand=True, pady=(self.look.px(10), 0))
        self.work.say(app.tab.work_label())
        can_work = app.tab.running or bool(app.tab.pages_left())
        self.work.enable(can_work and not app.tab.pausing)
        failed = app.tab.failed_pages()
        rows = []
        for number in range(1, len(app.tab.frames) + 1):
            note = sign = hint = colour = ""
            if number in failed:
                note, sign, colour = f"{failed[number]} 段", "review", c.warn
                hint = f"有 {failed[number]} 段需要查看"
            elif number in app.tab.finished:
                sign, hint = "done", "完成"
            elif number in app.tab.active:
                note, sign, hint = "{} / {}".format(*app.tab.active[number]), "working", "翻譯中"
            elif app.tab.running and number in app.tab.wanted:
                sign, hint = "waiting", "等待翻譯"
            rows.append(Row(number, f"第 {number} 頁", note, colour, sign=sign, hint=hint))
        self.pages.show(rows, app.tab.position.page)

    def moved(self) -> None:
        if self.pages.current != self.app.tab.position.page:
            self.pages.reveal(self.app.tab.position.page)


class ReviewPanel(Panel):
    def build(self, px) -> None:
        self.list = RowList(self, self.look, lambda key: self.app.pick(*key, reveal=True), True)
        self.list.pack(fill="both", expand=True, pady=(px(8), 0))

    def refresh(self) -> None:
        app, c = self.app, self.look.colours
        groups = [
            ("failed", "沒有翻成", "都處理好了" if app.tab.finished else "還沒有開始翻譯"),
            ("changed", "你改過的", "還沒有修改"),
            ("lost", "找不到位置的舊修改", None),
        ]
        rows = []
        for state, title, empty in groups:
            found = [review for review in app.tab.reviews if review.state == state]
            if found or empty:
                title = f"{title}（{len(found)}）" if found else f"{title}：{empty}"
                rows.append(Row(None, title, heading=True))
            colour = c.warn if state == "failed" else ""
            for review in found:
                note = f"第 {review.page} 頁，{review.reason}"
                rows.append(Row((review.page, review.id), review.source, note, colour))
        self.list.show(rows, app.tab.position.selected)


class GlossaryPanel(Panel):
    def build(self, px) -> None:
        app, look, c = self.app, self.look, self.look.colours
        path = app.preferences.glossary
        rows, note = [], "沒有使用詞彙表。詞彙表是一個 CSV 檔，每行寫一個原文和它的譯文。"
        if path:
            try:
                rows = [Row(None, *pair) for pair in load_glossary(Path(path)).items()]
                note = f"目前使用 {Path(path).name}，共 {len(rows)} 個詞"
            except PdfglotError as error:
                note = in_chinese(str(error))
        self._add(Paragraph(self, look, note), 8)
        self._add(
            Button(self, look, "換一個 CSV 檔" if path else "選擇 CSV 檔", app.ask_glossary), 12
        )
        if path:
            self._add(Button(self, look, "不使用詞彙表", lambda: app.set_glossary("")), 8)
        hint = "換了詞彙表以後，已經翻好的部分不會自己改變。要重翻，請到「翻譯設定」。"
        self._add(Paragraph(self, look, hint, c.quiet), 12)
        table = RowList(self, look, columns=True)
        table.pack(fill="both", expand=True, pady=(px(12), 0))
        table.show(rows)


class TranslationPanel(Panel):
    def build(self, px) -> None:
        area = ScrollArea(self, self.look, self.look.colours.side)
        area.pack(fill="both", expand=True)
        self.inside = area.inside
        app, look, preferences = self.app, self.look, self.app.preferences
        inside, c, server = self.inside, look.colours, app.server
        self.fields: list[Field] = []

        languages = list(LANGUAGE_NAMES.items())
        self._label("原文語言")
        self._add(Choice(inside, look, languages, app.tab.languages[0], app.set_source), 4)
        row = self._add(tk.Frame(inside, background=c.side), 8)
        Paragraph(row, look, "翻譯成").pack(side="left", anchor="s")
        swap = Button(row, look, "對調", app.swap_languages, quiet=True, colour=c.link, height=28)
        swap.pack(side="right")
        self._add(Choice(inside, look, languages, app.tab.languages[1], app.set_target), 4)
        if app.tab.languages not in TESTED:
            hint = "這個組合可以翻，但還沒有仔細測試過。"
            self._add(Paragraph(inside, look, hint, c.warn), 6)
        self._label("要翻哪幾頁（空白是全部，例如 8-10,21）")
        self._add(Field(inside, look, app.tab.page_range, app.set_pages), 4)
        self._label("模型伺服器")
        self._add(Button(inside, look, "一步一步設定", app.show_guide), 4)
        self._field(preferences.url, server.set_url, above=8)
        self._label("模型")
        names = [(name, name) for name in server.models]
        if server.models:
            choices = [("", "自動選擇唯一的模型"), *names] if len(names) == 1 else names
            current = preferences.model or ("" if len(names) == 1 else "請選擇")
            self._add(Choice(inside, look, choices, current, server.set_model), 4)
        else:
            self._field(preferences.model, server.set_model)
        self.ask = self._add(Button(inside, look, "重新整理模型清單", self._refresh_models), 8)
        self.models_note = self._add(Paragraph(inside, look, "", c.quiet), 6)
        self._label("同時翻幾段")
        numbers = [("0", "自動"), *((str(n), str(n)) for n in range(1, MOST_PARALLEL + 1))]
        self._add(Choice(inside, look, numbers, str(preferences.workers), self._set_workers), 4)
        hint = (
            "自動會照 LM Studio 載入模型時的並行設定。"
            f"其他伺服器問不到，就用 {PARALLEL}。下次開始翻譯時生效。"
        )
        self._add(Paragraph(inside, look, hint, c.quiet), 6)
        self._label("API 金鑰（LM Studio 不用填）")
        self._field(server.key, server.set_key, show="•")
        self.test = self._add(Button(inside, look, "測試連線", self._try_out), 8)
        self.test_note = Paragraph(inside, look, "")
        if is_local(preferences.url):
            hint = "模型在這台電腦上，文件內容不會傳到網路上。"
        else:
            hint = "這個伺服器不在這台電腦上，文件的文字會傳到那裡。金鑰只留到關閉 App，不會存檔。"
        self._add(Paragraph(inside, look, hint, c.quiet), 12)
        self.again = Button(inside, look, "用新的設定重翻", app.translate_again)
        self._add(self.again, 14)
        self._add(Paragraph(inside, look, "你自己改過的段落會保留。", c.quiet), 6)
        tk.Frame(inside, background=c.side, height=px(14)).pack()

    def _label(self, text: str) -> None:
        self._add(Paragraph(self.inside, self.look, text), 12)

    def _field(self, text: str, command: Callable[[str], object], above: int = 4, **more) -> None:
        self.fields.append(Field(self.inside, self.look, text, command, **more))
        self._add(self.fields[-1], above)

    def _set_workers(self, number: str) -> None:
        self.app.set_preference("workers", int(number))

    def _finish_fields(self) -> None:
        """A click on a button does not leave the field."""
        for field in list(self.fields):
            field.finish()

    def _refresh_models(self) -> None:
        self._finish_fields()
        self.app.server.refresh()

    def _try_out(self) -> None:
        self._finish_fields()
        self.app.server.try_out()

    def refresh(self) -> None:
        self.again.enable(bool(self.app.tab.finished) and not self.app.tab.running)
        server, c = self.app.server, self.look.colours
        self.ask.enable(not (server.refreshing or server.connecting))
        self.models_note["text"] = server.models_note()
        self.models_note["foreground"] = c.warn if server.problem else c.quiet
        self.test.enable(not server.trying)
        if server.trying:
            text = "正在試翻一句。第一次要先載入模型，可能需要一分鐘。"
        elif server.answer_problem:
            text = f"沒有成功：{server.answer_problem}"
        else:
            text = f"連線正常，試翻的結果：{server.answer}" if server.answer else ""
        self.test_note["text"] = text
        self.test_note["foreground"] = c.warn if server.answer_problem else c.text
        if text:
            px = self.look.px
            self.test_note.pack(fill="x", padx=px(14), pady=(px(6), 0), after=self.test)
        else:
            self.test_note.pack_forget()


class SettingsPanel(Panel):
    def build(self, px) -> None:
        area = ScrollArea(self, self.look, self.look.colours.side)
        area.pack(fill="both", expand=True)
        app, look, c, inside = self.app, self.look, self.look.colours, area.inside
        preferences = app.preferences
        self._add(Paragraph(inside, look, "外觀"), 10)
        themes = [("system", "跟隨系統"), ("light", "淺色"), ("dark", "深色")]
        self._add(Segments(inside, look, themes, preferences.theme, app.set_theme), 4)
        self._add(Paragraph(inside, look, "介面大小"), 16)
        row = self._add(tk.Frame(inside, background=c.side), 4)
        row.columnconfigure(1, weight=1)
        for column, (text, step) in enumerate(
            (("−", -1), (f"{app.interface_zoom()}%", 0), ("+", 1))
        ):
            button = Button(row, look, text, lambda s=step: app.zoom_all(s))
            button.grid(row=0, column=column, sticky="ew", padx=px(4) if column == 1 else 0)
        key = screen.KEY_NAME
        hint = f"也可以按 {key} 和 +、−，按 {key} 和 0 回到 100%。頁面用 {key} 和滾輪放大。"
        self._add(Paragraph(inside, look, hint, c.quiet), 6)
        self._add(Paragraph(inside, look, "匯出格式"), 16)
        formats = [("both", "左右對照"), ("translated", "只有譯文")]
        current = "both" if preferences.bilingual else "translated"
        self._add(Segments(inside, look, formats, current, app.set_format), 4)
        self._add(Paragraph(inside, look, "在頁面上標出每一段"), 16)
        marks = [("on", "顯示"), ("off", "不顯示")]
        current = "on" if preferences.marks else "off"
        self._add(Segments(inside, look, marks, current, app.set_marks), 4)
        hint = "藍色是已翻譯，紫色是你改過的，橘色虛線是沒有翻成的，灰色虛線是保留原文的。"
        self._add(Paragraph(inside, look, hint, c.quiet), 8)
        self._add(Paragraph(inside, look, "記錄和已儲存的譯文"), 16)
        button = self._add(Button(inside, look, "清除最近開啟的記錄", app.clear_recent), 4)
        button.enable(bool(preferences.recent))
        kept = app.kept_work()
        button = self._add(Button(inside, look, "清除已儲存的譯文", app.clear_work), 8)
        button.enable(bool(kept))
        size = sum(path.stat().st_size for path in kept) / 1e6
        hint = "譯文和你的修改會自動存在這台電腦，下次打開同一份 PDF 就能接著用。"
        if kept:
            hint += f"可以清除 {len(kept)} 份，共 {size:.1f} MB，不包括打開中的文件。"
        self._add(Paragraph(inside, look, hint, c.quiet), 6)
        show = Button(inside, look, "打開存放的資料夾", lambda: screen.show(app.folder))
        self._add(show, 8)
        tk.Frame(inside, background=c.side, height=px(14)).pack()


PANEL_CLASSES = {
    "files": FilesPanel,
    "review": ReviewPanel,
    "glossary": GlossaryPanel,
    "translation": TranslationPanel,
    "settings": SettingsPanel,
}
