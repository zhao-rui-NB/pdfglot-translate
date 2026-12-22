"""The icon bar at the far left and the five panels that open next to it."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from pdfglot.client import is_local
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
DIRECTIONS = [
    ("en>zh-TW", "英文翻繁體中文"),
    ("zh-CN>zh-TW", "簡體中文翻繁體中文"),
    ("en>zh-CN", "英文翻簡體中文（沒有仔細測試）"),
]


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


class Tip:
    """The name of an icon, shown while the mouse rests on it."""

    def __init__(self, widget: tk.Widget, look: Look, text: str):
        self.widget, self.look, self.text = widget, look, text
        self.window: tk.Toplevel | None = None
        self.timer: str | None = None
        widget.bind("<Enter>", self._wait, add=True)
        for event in ("<Leave>", "<Button-1>", "<Destroy>"):
            widget.bind(event, self._hide, add=True)

    def _wait(self, event: tk.Event) -> None:
        self.timer = self.widget.after(500, self._show)

    def _show(self) -> None:
        self.timer = None
        c, px = self.look.colours, self.look.px
        self.window = tk.Toplevel(self.widget)
        self.window.overrideredirect(True)
        tk.Label(
            self.window, text=self.text, font=self.look.text, background=c.field,
            foreground=c.text, padx=px(8), pady=px(4), highlightthickness=1,
            highlightbackground=c.field,
        ).pack()  # fmt: skip
        x = self.widget.winfo_rootx() + self.widget.winfo_width() + px(4)
        self.window.geometry(f"+{x}+{self.widget.winfo_rooty() + px(10)}")
        self.window.update_idletasks()
        screen.round_corners(self.window)

    def _hide(self, event: tk.Event) -> None:
        if self.timer:
            self.widget.after_cancel(self.timer)
            self.timer = None
        if self.window:
            self.window.destroy()
            self.window = None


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
        recent = [Path(path) for path in app.preferences.recent if path != str(app.path)]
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
        if not app.path:
            self.name["text"] = "還沒有開啟檔案"
            return
        self.name["text"] = app.path.name
        if not self.pages.winfo_manager():
            self._add(self.work, 10)
            self.pages.pack(fill="both", expand=True, pady=(self.look.px(10), 0))
        self.work.say(app.work_label())
        can_work = app.running or bool(app.pages_left())
        self.work.enable(can_work and not app.pausing)
        failed = app.failed_pages()
        rows = []
        for number in range(1, len(app.frames) + 1):
            note, colour = "", ""
            if number in failed:
                note, colour = f"{failed[number]} 段需要查看", c.warn
            elif number in app.finished:
                note = "完成"
            elif number in app.active:
                note, colour = "翻譯中 {} / {}".format(*app.active[number]), c.changed
            elif app.running and number in app.wanted:
                note = "等待"
            rows.append(Row(number, f"第 {number} 頁", note, colour))
        self.pages.show(rows, app.position.page)

    def moved(self) -> None:
        if self.pages.current != self.app.position.page:
            self.pages.reveal(self.app.position.page)


class ReviewPanel(Panel):
    def build(self, px) -> None:
        self.list = RowList(self, self.look, lambda key: self.app.pick(*key, reveal=True), True)
        self.list.pack(fill="both", expand=True, pady=(px(8), 0))

    def refresh(self) -> None:
        app, c = self.app, self.look.colours
        groups = [
            ("failed", "沒有翻成", "都處理好了" if app.finished else "還沒有開始翻譯"),
            ("changed", "你改過的", "還沒有修改"),
            ("lost", "找不到位置的舊修改", None),
        ]
        rows = []
        for state, title, empty in groups:
            found = [review for review in app.reviews if review.state == state]
            if found or empty:
                title = f"{title}（{len(found)}）" if found else f"{title}：{empty}"
                rows.append(Row(None, title, heading=True))
            colour = c.warn if state == "failed" else ""
            for review in found:
                note = f"第 {review.page} 頁，{review.reason}"
                rows.append(Row((review.page, review.id), review.source, note, colour))
        self.list.show(rows, app.position.selected)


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
        inside, c = self.inside, look.colours

        self._label("模型伺服器")
        self._add(Field(inside, look, preferences.url, app.set_url), 4)
        self._label("模型")
        names = [(name, name) for name in app.models]
        if app.models:
            choices = [("", "自動選擇唯一的模型"), *names] if len(names) == 1 else names
            current = preferences.model or ("" if len(names) == 1 else "請選擇")
            self._add(Choice(inside, look, choices, current, app.set_model), 4)
        else:
            self._add(Field(inside, look, preferences.model, app.set_model), 4)
        self._label("API 金鑰（LM Studio 不用填）")
        self._add(Field(inside, look, app.key, app.set_key, show="•"), 4)
        self._label("翻譯方向")
        self._add(Choice(inside, look, DIRECTIONS, preferences.direction, app.set_direction), 4)
        self._label("要翻哪幾頁（空白是全部，例如 8-10,21）")
        self._add(Field(inside, look, app.page_range, app.set_pages), 4)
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

    def refresh(self) -> None:
        self.again.enable(bool(self.app.finished) and not self.app.running)


class SettingsPanel(Panel):
    def build(self, px) -> None:
        app, look, c = self.app, self.look, self.look.colours
        preferences = app.preferences
        self._add(Paragraph(self, look, "外觀"), 10)
        themes = [("system", "跟隨系統"), ("light", "淺色"), ("dark", "深色")]
        self._add(Segments(self, look, themes, preferences.theme, app.set_theme), 4)
        self._add(Paragraph(self, look, "介面大小"), 16)
        row = self._add(tk.Frame(self, background=c.side), 4)
        row.columnconfigure(1, weight=1)
        for column, (text, step) in enumerate(
            (("−", -1), (f"{app.interface_zoom()}%", 0), ("+", 1))
        ):
            button = Button(row, look, text, lambda s=step: app.zoom_all(s))
            button.grid(row=0, column=column, sticky="ew", padx=px(4) if column == 1 else 0)
        hint = "也可以按 Ctrl 和 +、−，按 Ctrl 和 0 回到 100%。頁面用 Ctrl 和滾輪放大。"
        self._add(Paragraph(self, look, hint, c.quiet), 6)
        self._add(Paragraph(self, look, "匯出格式"), 16)
        formats = [("both", "左右對照"), ("translated", "只有譯文")]
        current = "both" if preferences.bilingual else "translated"
        self._add(Segments(self, look, formats, current, app.set_format), 4)
        self._add(Paragraph(self, look, "在頁面上標出每一段"), 16)
        marks = [("on", "顯示"), ("off", "不顯示")]
        current = "on" if preferences.marks else "off"
        self._add(Segments(self, look, marks, current, app.set_marks), 4)
        hint = "綠色是已翻譯，藍色是你改過的，橘色虛線是沒有翻成的，灰色虛線是保留原文的。"
        self._add(Paragraph(self, look, hint, c.quiet), 8)


PANEL_CLASSES = {
    "files": FilesPanel,
    "review": ReviewPanel,
    "glossary": GlossaryPanel,
    "translation": TranslationPanel,
    "settings": SettingsPanel,
}
