"""The right column: read and change the selected block."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable

from pdfglot.session import BlockView

from .look import Look
from .widgets import Button, Paragraph, ScrollArea, ScrollBar, Segments

PAUSE = 700  # milliseconds without typing before the page is written again
KINDS = {
    "paragraph": "段落", "heading": "標題", "item": "清單", "cell": "表格欄位", "table": "表格",
    "figure": "圖片", "code": "程式碼", "formula": "公式", "margin": "頁首或頁尾",
    "contents": "目錄", "turned": "旋轉的文字",
}  # fmt: skip
STATES = {
    "translated": "已翻譯", "changed": "你改過", "original": "保留原文", "failed": "需要查看",
    "waiting": "還沒翻譯", "kept": "依規則保留",
}  # fmt: skip


class Note(tk.Frame):
    """A paragraph that takes no room while it is empty."""

    def __init__(self, parent: tk.Misc, look: Look, colour: str, above: int):
        super().__init__(parent, background=str(parent["background"]), height=1)
        self.label = Paragraph(self, look, "", colour)
        self.above = look.px(above)

    def tell(self, text: str) -> None:
        self.label["text"] = text
        if text:
            self.label.pack(fill="x", pady=(self.above, 0))
        else:
            self.label.pack_forget()
            self.configure(height=1)


class Editor(tk.Frame):
    def __init__(self, parent: tk.Misc, look: Look, send: Callable[..., None]):
        super().__init__(parent, background=look.colours.side)
        self.look, self.send = look, send
        self.view: BlockView | None = None
        self.timer: str | None = None
        self.text: tk.Text | None = None
        self.known = ""  # the text the core knows
        self.follows = True  # whether the field takes over what the core says
        self.area = ScrollArea(self, look, look.colours.side)
        self.area.pack(fill="both", expand=True)
        self.show(None)

    def _pack(self, widget: tk.Widget, above: int = 0) -> tk.Widget:
        px = self.look.px
        widget.pack(fill="x", padx=(px(14), px(4)), pady=(px(above), 0))
        return widget

    # ------------------------------------------------------------ what is shown

    def show(self, view: BlockView | None, message: str = "") -> None:
        """Show a block, or its new state if it is shown already."""
        same = view and self.view and (view.page, view.id) == (self.view.page, self.view.id)
        if not same:
            self.flush()
            self.view = view
            self._build()
        self.view = view
        if view:
            self._update(message)

    def _build(self) -> None:
        look, c, px = self.look, self.look.colours, self.look.px
        inside, view = self.area.inside, self.view
        for child in inside.winfo_children():
            child.destroy()
        self.text = None
        if view is None:
            hint = "點一下頁面上的文字，就能在這裡看原文、改譯文，或保留原文。"
            self._pack(Paragraph(inside, look, hint, c.quiet), 14)
            return
        head = self._pack(tk.Frame(inside, background=c.side), 12)
        tk.Label(
            head, text=KINDS.get(view.kind, view.kind), font=look.bold, background=c.side,
            foreground=c.text,
        ).pack(side="left")  # fmt: skip
        self.state = tk.Label(head, font=look.text, background=c.side)
        self.state.pack(side="right")
        self._pack(Paragraph(inside, look, "原文", c.quiet), 12)
        source = view.source if len(view.source) < 1500 else view.source[:1500] + "…"
        self._pack(Paragraph(inside, look, source, background=c.hover, padx=px(10), pady=px(8)), 4)
        self.reason = Note(inside, look, c.quiet, 10)
        self.reason.pack(fill="x", padx=(px(14), px(4)))
        if not view.can_translate:
            return

        choices = [("use", "使用譯文"), ("keep", "保留原文")]
        self.choice = Segments(inside, look, choices, "", self._choose_mode, height=40)
        self._pack(self.choice, 10)
        self._pack(Paragraph(inside, look, "譯文，直接在這裡改，頁面會跟著變", c.quiet), 14)
        box = self._pack(tk.Frame(inside, background=c.field), 4)
        box.configure(highlightthickness=1, highlightbackground=c.edge, highlightcolor=c.accent)
        self.text = tk.Text(
            box, font=look.input, background=c.field, foreground=c.text, insertbackground=c.text,
            relief="flat", borderwidth=0, padx=px(10), pady=px(8), wrap="char", undo=True, height=4,
            width=1, spacing2=px(4), selectbackground=c.accent, selectforeground=c.on_accent,
            highlightthickness=0,
        )  # fmt: skip
        bar = ScrollBar(box, look, self.text.yview)
        self.text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self._put(view.text)
        self.text.bind("<<Modified>>", self._typed)
        self.message = Note(inside, look, c.warn, 6)
        self.message.pack(fill="x", padx=(px(14), px(4)))
        row = self._pack(tk.Frame(inside, background=c.side), 8)
        row.columnconfigure((0, 1), weight=1, uniform="half")
        self.again = Button(row, look, "請模型重翻", self._retry, colour=c.link, height=40)
        self.again.grid(row=0, column=0, sticky="ew", padx=(0, px(4)))
        Button(row, look, "還原這一段", self._restore, height=40).grid(
            row=0, column=1, sticky="ew", padx=(px(4), 0)
        )
        self.offers = self._pack(tk.Frame(inside, background=c.side, height=1), 14)

    def _update(self, message: str) -> None:
        view, c = self.view, self.look.colours
        colour = {"failed": c.warn, "changed": c.changed}.get(view.state, c.link)
        self.state.configure(text=STATES[view.state], foreground=colour)
        if not view.can_translate:
            why = f"原因是「{view.reason}」" if view.reason else "這裡沒有可以翻譯的文字"
            self.reason.tell(f"這裡會照原檔保留，不能改成翻譯。{why}。")
        elif view.state == "kept":
            self.reason.tell(
                f"程式依規則保留這裡的原文，原因是「{view.reason}」。你可以改成要翻譯。"
            )
        elif view.state == "failed":
            self.reason.tell(f"先保留了原文，因為：{view.reason}。請自己輸入，或請模型重翻。")
        else:
            self.reason.tell("")
        if self.text:
            kept = view.state in ("kept", "original")
            self.choice.labels["use"]["text"] = "改成要翻譯" if view.state == "kept" else "使用譯文"
            self.choice.show("keep" if kept else "use" if view.text else "")
            self.message.tell(message)
            self.again.configure(text="請模型重翻")
            self.again.enable(True)
            typed = _joined(self._typed_text())
            if self.follows and typed == self.known and typed != view.text:  # never while typing
                self._put(view.text)
            if view.state == "original" and not self._typed_text().strip():
                self.message.tell("譯文是空的，所以先顯示原文。")

    # ------------------------------------------------------------ typing

    def _put(self, text: str) -> None:
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.edit_reset()
        self.text.edit_modified(False)
        self.known = _joined(text)
        self.follows = True

    def _typed_text(self) -> str:
        return self.text.get("1.0", "end-1c")

    def _typed(self, event: tk.Event) -> None:
        if self.text.edit_modified():
            self.text.edit_modified(False)
            self._stop_timer()
            self.timer = self.after(PAUSE, self.flush)

    def _stop_timer(self) -> None:
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None

    def flush(self) -> None:
        """Hand over what was typed, also before something else is shown."""
        self._stop_timer()
        if self.text and _joined(self._typed_text()) != self.known:
            self.known, self.follows = _joined(self._typed_text()), False
            self._send("set_text", self.known)

    # ------------------------------------------------------------ buttons

    def _press(self, command: str, *values: object) -> None:
        """A button decides about the text, so the field shows the result."""
        self._stop_timer()
        self.known, self.follows = _joined(self._typed_text()), True
        self._send(command, *values)

    def _send(self, command: str, *values: object) -> None:
        self.send(command, self.view.page, self.view.id, *values)

    def _wait(self) -> None:
        self.again.configure(text="翻譯中…")
        self.again.enable(False)
        self.message.tell("")

    def _choose_mode(self, mode: str) -> None:
        self.flush()
        if mode == "use" and not self.view.text:
            self._wait()
        self._press(mode)

    def _retry(self) -> None:
        self.flush()
        self._wait()
        self._send("retry")

    def _restore(self) -> None:
        self._clear_offers()
        self._press("restore")

    def _clear_offers(self) -> None:
        for child in self.offers.winfo_children():
            child.destroy()
        self.offers.configure(height=1)

    def is_showing(self, number: int, name: str) -> bool:
        return self.view is not None and (self.view.page, self.view.id) == (number, name)

    def offer(self, choices: list[tuple[str, str]]) -> None:
        """Show the translations the model suggests."""
        look, c, px = self.look, self.look.colours, self.look.px
        self._clear_offers()
        self.again.configure(text="請模型重翻")
        self.again.enable(True)
        others = [(text, shown) for text, shown in choices if shown != self.view.text]
        if not others:
            hint = "模型沒有別的翻法。你可以直接在上面改。"
            Paragraph(self.offers, look, hint, c.quiet).pack(fill="x")
            return
        Paragraph(self.offers, look, "選一個比較好的翻法", c.quiet).pack(fill="x")
        for text, shown in others:
            card = Paragraph(
                self.offers, look, shown, background=c.hover, padx=px(10), pady=px(9),
                cursor="hand2", highlightthickness=1, highlightbackground=c.edge, takefocus=True,
                highlightcolor=c.accent,
            )  # fmt: skip
            card.pack(fill="x", pady=(px(8), 0))
            for event in ("<Button-1>", "<Return>", "<space>"):
                card.bind(event, lambda e, chosen=text: self._pick(chosen))

    def _pick(self, text: str) -> None:
        self._clear_offers()
        self._press("choose", text)

    def unanswered(self, message: str) -> None:
        self.again.configure(text="請模型重翻")
        self.again.enable(True)
        self.message.tell(message)
        if self.view.state in ("kept", "original"):
            self.choice.show("keep")


def _joined(text: str) -> str:
    return " ".join(text.split())
