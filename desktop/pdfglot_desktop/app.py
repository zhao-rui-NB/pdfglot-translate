"""The window: connects the core process, the pages and the columns."""

from __future__ import annotations

import multiprocessing
import os
import sys
import threading
import tkinter as tk
from collections import Counter
from pathlib import Path
from queue import SimpleQueue
from tkinter import filedialog, messagebox

from pdfglot.model import PdfglotError
from pdfglot.pipeline import parse_pages
from pdfglot.session import Review, settings_for
from pdfglot.translate import Settings, load_glossary

from . import screen
from .core import serve
from .editor import Editor
from .look import Look, app_icon
from .messages import in_chinese
from .preferences import Preferences, data_folder
from .render import Renderer
from .sidebar import PANEL_CLASSES, IconBar, Panel
from .viewer import JOINED, SIDES, PageData, Position, Viewer
from .widgets import Button, Grip, Progress, Segments, line

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except ImportError:  # the app works without dropping files
    TkinterDnD = None

SIZES = (70, 80, 90, 100, 110, 120, 130, 140, 150, 160, 180, 200)  # percent, of the interface
LEAST = 860, 480  # the smallest window, at 100 %
POLL = 25  # milliseconds between two looks at the core and the renderer
MODES = [
    ("joined", "拼接對照"),
    ("step", "同步對照"),
    ("translation", "譯文"),
    ("original", "原文"),
]
ICONS_WIDTH, LEAST_CENTRE = 62, 260  # at 100 %
LEAST_COLUMNS = {"left": 210, "right": 250}


class App:
    def __init__(self, path: Path | None = None, folder: Path | None = None):
        self.folder = folder or data_folder()
        self.preferences_path = self.folder / "preferences.json"
        self.preferences = Preferences.load(self.preferences_path)
        self.first = path
        self._forget_document()
        self.panel: str | None = "files"
        self.key = ""
        self.models: list[str] = []
        self.connection = "正在連接模型伺服器"
        self.saved = ""
        self.viewer: Viewer | None = None
        self.editor: Editor | None = None
        self.checking: str | None = None
        self.rescaling: str | None = None

        self.root = self._make_root()
        self.root.title("PDFGlot")
        self.root.iconphoto(True, app_icon(self.root))
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.report_callback_exception = self._callback_failed
        self.renderer = Renderer()
        self.events: SimpleQueue = SimpleQueue()
        self.process = None
        self._start_core()
        self.scale = screen.scale_of(self.root)
        self._place_window()
        self.build()
        self.root.bind("<Configure>", self._configured)
        self.root.bind_all("<MouseWheel>", self._wheel)
        self.root.bind_all("<Control-MouseWheel>", self._zoom_wheel)
        self.root.bind_all("<Shift-MouseWheel>", self._side_wheel)
        for key, action in {
            "o": self.ask_file, "e": self.ask_export, "plus": lambda: self.zoom_all(1),
            "equal": lambda: self.zoom_all(1), "minus": lambda: self.zoom_all(-1),
            "0": lambda: self.zoom_all(0), "KP_Add": lambda: self.zoom_all(1),
            "KP_Subtract": lambda: self.zoom_all(-1),
        }.items():  # fmt: skip
            self.root.bind(f"<Control-{key}>", lambda event, a=action: a())
        self.root.after(POLL, self._poll)
        self.root.after(3000, self._watch_theme)

    def _make_root(self) -> tk.Tk:
        if TkinterDnD:
            try:
                root = TkinterDnD.Tk()
                root.drop_target_register(DND_FILES)
                root.dnd_bind("<<Drop>>", self._dropped)
                return root
            except (tk.TclError, RuntimeError):
                pass
        return tk.Tk()

    def _forget_document(self) -> None:
        self.path: Path | None = None
        self.frames: list[tuple[float, float, float, float]] = []
        self.pages: dict[int, PageData] = {}
        view = self.preferences.view
        self.position = Position(mode=view if view in SIDES else JOINED)
        self.reviews: list[Review] = []
        self.finished: set[int] = set()
        self.active: dict[int, tuple[int, int]] = {}
        self.wanted: list[int] = []  # pages the person wants to have translated
        self.running = self.pausing = False
        self.page_range = ""
        self.asked: int | None = None  # page the core was asked for
        self.stale: set[int] = set()  # pages that look different now
        self.message = ""
        self.exported: float | None = None  # share of a running export

    def run(self) -> None:
        self.check_server()
        if self.first:
            self.open(self.first)
        self.root.mainloop()

    # ------------------------------------------------------------ core process

    def _start_core(self) -> None:
        here, there = multiprocessing.Pipe()
        context = multiprocessing.get_context("spawn")
        self.process = context.Process(target=serve, args=(there, self.folder))
        self.process.start()
        there.close()  # so that the end of the process ends the connection
        self.pipe = here

        def listen() -> None:
            try:
                while True:
                    self.events.put((here, *here.recv()))
            except (EOFError, OSError):
                self.events.put((here, "gone"))

        threading.Thread(target=listen, daemon=True).start()

    def send(self, *command: object) -> None:
        try:
            self.pipe.send(command)
        except OSError:
            pass  # the thread that listens notices it too
        if command[0] in ("set_text", "use", "keep", "restore", "choose"):
            self.saved = "正在儲存"
            self._show_status()

    def _poll(self) -> None:
        for _ in range(200):  # leave time for the mouse and the keyboard
            if self.events.empty():
                break
            pipe, name, *values = self.events.get()
            if pipe is self.pipe:
                getattr(self, f"on_{name}")(*values)
        if self.viewer:
            self.viewer.take_pictures()
            self._ask_for_pages()
        self.root.after(POLL, self._poll)

    def _ask_for_pages(self) -> None:
        """One page at a time, so that scrolling does not fill the queue of the core."""
        if self.asked is None:
            for number in self.viewer.visible():
                if number not in self.pages or number in self.stale:
                    self.stale.discard(number)
                    self.asked = number
                    self.send("view", number)
                    break

    def on_gone(self) -> None:
        self.running = self.pausing = False
        self.asked, self.active = None, {}
        self._start_core()
        path = self.path
        if path and messagebox.askretrycancel(
            "PDFGlot", "處理 PDF 的程式意外停止了。你的修改都已經存好。要重新載入這份文件嗎？"
        ):
            position = self.position
            self.open(path)
            self.position = position
        elif path:
            self.close()

    def on_error(self, command: str, message: str) -> None:
        if command == "open":
            self.close()
        if command == "view":
            self.asked = None
        self.message, self.exported = "發生問題，請看訊息", None
        self._refresh()
        messagebox.showerror("PDFGlot", message)
        self.message = ""
        self._show_status()

    # ------------------------------------------------------------ document

    def ask_file(self) -> None:
        name = filedialog.askopenfilename(
            parent=self.root, title="開啟 PDF", filetypes=[("PDF 文件", "*.pdf")]
        )
        if name:
            self.open(Path(name))

    def _dropped(self, event: tk.Event) -> str:
        names = [Path(name) for name in self.root.tk.splitlist(event.data)]
        files = [name for name in names if name.suffix.lower() == ".pdf"]
        if files:
            self.root.after_idle(self.open, files[0])
        else:
            self.message = "只能開啟 PDF 檔"
            self._show_status()
        return event.action

    def settings(self) -> Settings:
        preferences = self.preferences
        glossary = {}
        if preferences.glossary:
            glossary = load_glossary(Path(preferences.glossary))
        return settings_for(
            preferences.source, preferences.target, url=preferences.url,
            model=preferences.model or None, key=self.key or None, glossary=glossary,
        )  # fmt: skip

    def open(self, path: Path) -> None:
        try:
            settings = self.settings()
        except PdfglotError as error:  # the glossary has gone
            messagebox.showwarning("PDFGlot", in_chinese(str(error)) + "\n這次先不使用詞彙表。")
            self.preferences.glossary = ""
            settings = self.settings()
        self.flush()
        self._forget_document()
        self.path = path.resolve()
        self.message = "正在開啟"
        self.send("open", self.path, settings)
        self.panel = self.panel or "files"
        self.build()

    def close(self) -> None:
        self.flush()
        self.send("close")
        self._forget_document()
        self.build()

    def on_opened(self, path: Path, frames: list, finished: set[int]) -> None:
        self.frames, self.finished, self.message = frames, finished, ""
        self.preferences.opened(path)
        self._save_preferences()
        self.build()

    def on_page(self, number: int, data: bytes | None, views: list) -> None:
        version = self.pages[number].version + 1 if number in self.pages else 1
        self.pages[number] = PageData(version, data, views)
        if self.asked == number:
            self.asked = None
        if self.viewer:
            self.viewer.draw()
        if self.editor and self.position.selected and self.position.selected[0] == number:
            self._show_selected()

    def _show_selected(self, message: str = "") -> None:
        number, name = self.position.selected
        page = self.pages.get(number)
        view = next((v for v in page.views if v.id == name), None) if page else None
        self.editor.show(view, message)

    def pick(self, number: int, name: str, reveal: bool = False) -> None:
        self.position.selected = number, name
        self.viewer.select(number, name, reveal)
        if number in self.pages:
            self._show_selected()
            if reveal:
                self.viewer.select(number, name, reveal)
        else:  # come back when the page has been read
            self.go_to(number)
        if self.panel == "review":
            self._refresh()

    def go_to(self, number: int) -> None:
        if self.viewer:
            self.viewer.go_to(number)

    # ------------------------------------------------------------ translation

    def start_or_pause(self) -> None:
        if self.running:
            self.pausing = True
            self.send("pause")
            self._refresh()
        else:
            self._translate(again=False)

    def _translate(self, again: bool) -> None:
        try:
            self.wanted = parse_pages(self.page_range or None, len(self.frames))
            settings = self.settings()
        except PdfglotError as error:
            messagebox.showerror("PDFGlot", in_chinese(str(error)))
            return
        self.flush()
        self.send("settings", settings)
        if again:
            self.send("forget", self.wanted)
            self.finished -= set(self.wanted)
            self.stale |= set(self.wanted)
        self.running = True
        self.send("translate", self.wanted)
        self._refresh()

    def translate_again(self) -> None:
        self._translate(again=True)

    def work_label(self) -> str:
        if self.pausing:
            return "正在暫停"
        if self.running:
            return "暫停"
        if not self.pages_left():
            return "都翻好了"
        return "繼續翻譯" if self.finished else "開始翻譯"

    def pages_left(self) -> set[int]:
        try:
            return set(parse_pages(self.page_range or None, len(self.frames))) - self.finished
        except PdfglotError:
            return set()

    def on_finished(self, number: int) -> None:
        self.stale.add(number)

    def on_progress(self, active: dict, finished: set[int], running: bool) -> None:
        changed = (active, finished, running) != (self.active, self.finished, self.running)
        self.active, self.finished = active, finished
        if self.running and not running:
            self.pausing = False
            self.stale |= set(self.pages)
        self.running = running
        if changed:
            self._refresh()

    def failed_pages(self) -> Counter[int]:
        return Counter(review.page for review in self.reviews if review.state == "failed")

    def on_reviews(self, reviews: list[Review]) -> None:
        self.reviews, self.saved = reviews, "已自動儲存"
        self._refresh()

    # ------------------------------------------------------------ one block

    def on_changed(self, number: int, name: str, message: str | None) -> None:
        if self.editor.is_showing(number, name):
            view = next(v for v in self.pages[number].views if v.id == name)
            rejected = bool(message) and "還沒套用" in message
            self.editor.show(view, message or "")
            if rejected:
                self.saved = ""
                self._show_status()

    def on_choices(self, number: int, name: str, choices: list) -> None:
        if self.editor.is_showing(number, name):
            self.editor.offer(choices)

    def on_unanswered(self, number: int, name: str, message: str) -> None:
        if self.editor.is_showing(number, name):
            self.editor.unanswered(message)

    def flush(self) -> None:
        if self.editor:
            self.editor.flush()

    # ------------------------------------------------------------ export

    def ask_export(self) -> None:
        if not self.frames:
            return
        self.flush()
        bilingual = self.preferences.bilingual
        ending = "左右對照" if bilingual else "譯文"
        name = filedialog.asksaveasfilename(
            parent=self.root, title="匯出 PDF", defaultextension=".pdf",
            initialdir=self.path.parent, initialfile=f"{self.path.stem}_{ending}.pdf",
            filetypes=[("PDF 文件", "*.pdf")],
        )  # fmt: skip
        if not name:
            return
        try:
            numbers = parse_pages(self.page_range or None, len(self.frames))
        except PdfglotError as error:
            messagebox.showerror("PDFGlot", in_chinese(str(error)))
            return
        missing = len(set(numbers) - self.finished)
        if missing and not messagebox.askokcancel(
            "PDFGlot", f"有 {missing} 頁還沒有翻完，這些地方會是原文。還是要匯出嗎？"
        ):
            return
        self.message, self.exported = "正在匯出", 0.0
        self._show_status()
        self.send("export", Path(name), numbers, bilingual)

    def on_exporting(self, done: int, total: int) -> None:
        self.message = f"正在匯出，準備好 {done} / {total} 頁" if done < total else "正在寫入檔案"
        self.exported = done / total
        self._show_status()

    def on_exported(self, target: Path, placed: int, failed: int, damaged: list[int]) -> None:
        self.message, self.exported = f"已匯出 {target.name}", None
        self._show_status()
        text = f"已經匯出到\n{target}\n\n放進了 {placed} 段譯文。"
        if failed:
            text += f"\n有 {failed} 段沒有譯文，保留了原文。"
        if damaged:
            pages = "、".join(map(str, damaged))
            text += f"\n第 {pages} 頁在譯文以外的地方也有變動，請檢查。"
        if sys.platform == "win32":
            if messagebox.askyesno("PDFGlot", text + "\n\n要現在打開它嗎？"):
                os.startfile(target)
        else:
            messagebox.showinfo("PDFGlot", text)

    # ------------------------------------------------------------ settings

    def _save_preferences(self) -> None:
        try:
            self.preferences.save(self.preferences_path)
        except OSError:
            pass  # they are only a convenience

    def check_server(self) -> None:
        self.models, self.connection = [], "正在連接模型伺服器"
        self.send("models", self.preferences.url, self.key or None)
        self._show_status()

    def on_models(self, url: str, models: list[str], problem: str | None) -> None:
        if url != self.preferences.url:
            return
        self.models = models
        if problem:
            self.connection = "模型伺服器沒有連上"
        elif not models:
            self.connection = "已連線，但是沒有載入模型"
        else:
            name = self.preferences.model or (models[0] if len(models) == 1 else "請選擇模型")
            self.connection = f"模型已連線：{name}"
        if self.panel == "translation":
            self._build_panel()
        self._show_status()
        # Look again, so that starting LM Studio later is noticed
        if self.checking:
            self.root.after_cancel(self.checking)
        wait = 30000 if models else 5000
        self.checking = self.root.after(wait, self._check_again)

    def _check_again(self) -> None:
        self.checking = None
        self.send("models", self.preferences.url, self.key or None)

    def _setting(self, name: str, value: object) -> None:
        setattr(self.preferences, name, value)
        self._save_preferences()

    def set_url(self, url: str) -> None:
        self._setting("url", url.strip() or Settings.url)
        self.check_server()
        self._build_panel()

    def set_model(self, model: str) -> None:
        self._setting("model", model.strip())
        self.check_server()

    def set_key(self, key: str) -> None:
        self.key = key.strip()
        self.check_server()

    def set_source(self, source: str) -> None:
        now = self.preferences
        self._set_languages(source, now.source if source == now.target else now.target)

    def set_target(self, target: str) -> None:
        now = self.preferences
        self._set_languages(now.target if target == now.source else now.source, target)

    def swap_languages(self) -> None:
        self._set_languages(self.preferences.target, self.preferences.source)

    def _set_languages(self, source: str, target: str) -> None:
        if (source, target) == (self.preferences.source, self.preferences.target):
            return
        self.preferences.source = source
        self._setting("target", target)
        if self.path:
            page, page_range = self.position.page, self.page_range
            self.open(self.path)  # each pair of languages has its own saved work
            self.position.page, self.page_range = page, page_range
        self._build_panel()
        self._refresh()

    def set_pages(self, pages: str) -> None:
        try:
            if self.frames:
                parse_pages(pages or None, len(self.frames))
        except PdfglotError as error:
            messagebox.showerror("PDFGlot", in_chinese(str(error)))
        self.page_range = pages.strip()

    def ask_glossary(self) -> None:
        name = filedialog.askopenfilename(
            parent=self.root, title="選擇詞彙表", filetypes=[("CSV 檔", "*.csv")]
        )
        if name:
            self.set_glossary(name)

    def set_glossary(self, name: str) -> None:
        try:
            if name:
                load_glossary(Path(name))
        except PdfglotError as error:
            messagebox.showerror("PDFGlot", in_chinese(str(error)))
            return
        self._setting("glossary", name)
        self._build_panel()

    def set_theme(self, theme: str) -> None:
        self._setting("theme", theme)
        self.root.after_idle(self.build)

    def zoom_all(self, direction: int) -> None:
        """Make all letters, icons and controls larger or smaller. 0 goes back to 100 %."""
        now = self.interface_zoom()
        steps = [z for z in SIZES if (z > now if direction > 0 else z < now)]
        new = 100 if direction == 0 else (steps or [now])[0 if direction > 0 else -1]
        self.message = ""
        if direction > 0 and new > self._largest_zoom():
            self.message = "視窗要再大一點，介面才能繼續放大"
        elif new != self.preferences.zoom:
            self._setting("zoom", new)
            self.root.after_idle(self.build)
        self._show_status()

    def interface_zoom(self) -> int:
        """What the person chose, or less if this window is too small for it."""
        return min(self.preferences.zoom, self._largest_zoom())

    def _largest_zoom(self) -> int:
        """With larger controls there would be no room left for the pages."""
        window = self.root.winfo_width(), self.root.winfo_height()
        room = min(have / (need * self.scale) for have, need in zip(window, LEAST, strict=True))
        return max((z for z in SIZES if z <= 100 * room + 1), default=SIZES[0])

    def set_format(self, value: str) -> None:
        self._setting("bilingual", value == "both")

    def set_marks(self, value: str) -> None:
        self._setting("marks", value == "on")
        if self.viewer:
            self.viewer.marks = self.preferences.marks
            self.viewer.draw()

    # ------------------------------------------------------------ window

    @property
    def is_dark(self) -> bool:
        theme = self.preferences.theme
        return screen.system_is_dark() if theme == "system" else theme == "dark"

    def _place_window(self) -> None:
        width = min(round(self.preferences.width * self.scale), self.root.winfo_screenwidth())
        height = min(
            round(self.preferences.height * self.scale), self.root.winfo_screenheight() - 80
        )
        x = (self.root.winfo_screenwidth() - width) // 2
        y = max((self.root.winfo_screenheight() - height) // 2 - 30, 0)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.update_idletasks()

    def build(self) -> None:
        """Make everything again in the present colours and scale."""
        self.flush()
        for child in self.root.winfo_children():
            child.destroy()
        self.viewer, self.editor = None, None
        self.look = look = Look(self.root, self.is_dark, self.scale, self.interface_zoom() / 100)
        c, px = look.colours, look.px
        self.root.configure(background=c.centre)
        self.root.minsize(*map(px, LEAST))
        screen.colour_title(self.root, look.dark)

        footer = tk.Frame(self.root, background=c.bar)
        footer.pack(side="bottom", fill="x")
        line(self.root, look, "bottom")
        options = {"font": look.small, "background": c.bar, "foreground": c.quiet}
        self.left_status = tk.Label(footer, **options)
        self.left_status.pack(side="left", padx=(px(14), px(20)), pady=px(3))
        self.middle_status = tk.Label(footer, **options)
        self.middle_status.pack(side="left")
        self.progress = Progress(footer, look)
        self.progress.pack(side="left", padx=px(12))
        self.right_status = tk.Label(footer, **options)
        self.right_status.pack(side="right", padx=px(14))

        self.icons = IconBar(self.root, look, self.toggle_panel)
        self.icons.pack(side="left", fill="y")
        line(self.root, look, "left")
        self.panel_holder = tk.Frame(self.root, background=c.side, width=1)
        self.panel_holder.pack_propagate(False)
        self.editor_holder: tk.Frame | None = None
        self.panel_grip = self._grip(self.root, "left")
        self.current_panel: Panel | None = None
        self.centre = tk.Frame(self.root, background=c.centre)
        self.centre.pack(side="right", fill="both", expand=True)
        self._build_panel()
        if self.frames:
            self._build_document()
            self._size_columns()
        else:
            self._build_welcome()
        self._refresh()

    def _build_panel(self) -> None:
        if self.current_panel:
            self.current_panel.destroy()
            self.current_panel = None
        if self.panel:
            self.panel_holder.pack(side="left", fill="y", before=self.centre)
            self.panel_grip.pack(side="left", fill="y", before=self.centre)
            self.current_panel = PANEL_CLASSES[self.panel](self.panel_holder, self, self.panel)
            self.current_panel.pack(fill="both", expand=True)
        else:
            self.panel_holder.pack_forget()
            self.panel_grip.pack_forget()
        self._size_columns()

    def _build_welcome(self) -> None:
        look, c = self.look, self.look.colours
        box = tk.Frame(self.centre, background=c.centre)
        box.place(relx=0.5, rely=0.45, anchor="center")
        title = "正在開啟" if self.path else "把 PDF 拖進來"
        options = {"background": c.centre, "foreground": c.text}
        tk.Label(box, text=title, font=look.title, **options).pack()
        if not self.path:
            Button(box, look, "選擇檔案", self.ask_file, primary=True).pack(pady=look.px(18))
            options["foreground"] = c.quiet
            hint = "在左側的「翻譯設定」選語言、頁數和模型"
            tk.Label(box, text=hint, font=look.text, **options).pack()

    def _build_document(self) -> None:
        look, c, px = self.look, self.look.colours, self.look.px
        head = tk.Frame(self.centre, background=c.bar, height=px(48))
        head.pack(fill="x")
        head.pack_propagate(False)
        line(self.centre, look, "top")
        tab = tk.Frame(head, background=c.centre)
        tab.pack(side="left", fill="y")
        tk.Frame(tab, background=c.accent, height=px(2)).pack(fill="x")
        close = tk.Label(
            tab, image=look.icon("close", c.quiet, 18), background=c.centre, cursor="hand2",
            padx=px(10),
        )  # fmt: skip
        close.bind("<Button-1>", lambda event: self.close())
        Button(head, look, "匯出 PDF", self.ask_export, primary=True, height=32).pack(
            side="right", padx=px(10)
        )
        Segments(head, look, MODES, self.position.mode, self._set_mode, height=32).pack(
            side="right"
        )
        zoom = tk.Frame(head, background=c.bar)
        zoom.pack(side="right", padx=px(12))
        self.percent = None
        for text, step in (("−", -1), ("", 0), ("+", 1)):
            button = Button(
                zoom, look, text, lambda s=step: self.zoom(s), quiet=True, height=32, padding=9
            )
            button.pack(side="left")
            if step == 0:
                self.percent = button
        close.pack(side="right", padx=(0, px(8)))
        # Last, so that a long name gives way to the buttons
        tk.Label(
            tab, text=self.path.name, font=look.text, background=c.centre, foreground=c.text,
        ).pack(side="left", padx=(px(16), px(8)), fill="y")  # fmt: skip

        self.editor_holder = tk.Frame(self.centre, background=c.side, width=1)
        self.editor_holder.pack(side="right", fill="y")
        self.editor_holder.pack_propagate(False)
        self._grip(self.centre, "right").pack(side="right", fill="y")
        self.editor = Editor(self.editor_holder, look, self.send)
        self.editor.pack(fill="both", expand=True)
        self.viewer = Viewer(
            self.centre, look, self.path, self.frames, self.pages, self.position,
            self.preferences.marks, self.renderer, self.pick, self._moved,
        )  # fmt: skip
        self.viewer.pack(side="left", fill="both", expand=True)
        if self.position.selected:
            self._show_selected()

    # ------------------------------------------------------------ columns

    def _grip(self, parent: tk.Misc, name: str) -> Grip:
        """The edge of the left or right column, to pull it wider. A double click undoes that."""
        sign = 1 if name == "left" else -1

        def start() -> None:
            self.pulled = self._column_widths()[name]

        def pull(distance: int) -> None:
            self._pull_column(name, self.pulled + sign * distance / self.look.scale)

        def reset() -> None:
            self._pull_column(name, getattr(Preferences, name))

        # The line belongs on the side of the pages
        return Grip(parent, self.look, "right" if name == "left" else "left", start, pull, reset)

    def _pull_column(self, name: str, width: float) -> None:
        room = getattr(self.preferences, name) + self._spare_room()
        setattr(self.preferences, name, round(max(min(width, room), LEAST_COLUMNS[name])))
        self._size_columns()

    def _spare_room(self) -> float:
        """What the pages have more than they need."""
        whole = self.root.winfo_width() / self.look.scale - ICONS_WIDTH - LEAST_CENTRE
        return whole - sum(self._shown_columns().values())

    def _shown_columns(self) -> dict[str, int]:
        shown = {"left": self.panel, "right": self.editor_holder}
        return {name: getattr(self.preferences, name) for name, on in shown.items() if on}

    def _column_widths(self) -> dict[str, float]:
        """The chosen widths, or less if the window is too small for them."""
        widths, spare = dict(self._shown_columns()), self._spare_room()
        for name in ("right", "left"):
            if name in widths and spare < 0:
                less = min(-spare, max(widths[name] - LEAST_COLUMNS[name], 0))
                widths[name] -= less
                spare += less
        return widths

    def _size_columns(self) -> None:
        widths, px = self._column_widths(), self.look.px
        if "left" in widths:
            self.panel_holder.configure(width=px(widths["left"]))
        if "right" in widths:
            self.editor_holder.configure(width=px(widths["right"]))

    def _set_mode(self, mode: str) -> None:
        self._setting("view", mode)
        self.viewer.set_mode(mode)

    def zoom(self, direction: int, at: tuple[int, int] | None = None) -> None:
        if self.viewer:
            self.viewer.zoom(direction, at)

    def _moved(self) -> None:
        if self.viewer and self.percent:
            self.percent.say(f"{self.viewer.percent}%")
        if self.panel == "files" and self.current_panel:
            self.current_panel.moved()

    def toggle_panel(self, name: str) -> None:
        self.panel = None if self.panel == name else name
        self._build_panel()
        self._refresh()

    def _refresh(self) -> None:
        """Show what has changed in the columns and at the bottom."""
        self.icons.show(self.panel, self.failed_pages().total())
        if self.current_panel:
            self.current_panel.refresh()
        self._show_status()

    def _show_status(self) -> None:
        self.left_status["text"] = self.connection
        done = len(self.finished & set(self.wanted))
        if self.message:
            text = self.message
        elif self.pausing:
            text = "正在暫停，等模型答完"
        elif self.running:
            text = f"正在翻譯，完成 {done} / {len(self.wanted)} 頁"
        elif self.frames:
            text = f"已翻譯 {len(self.finished)} / {len(self.frames)} 頁"
        else:
            text = ""
        self.middle_status["text"] = text
        share = done / len(self.wanted) if self.running and self.wanted else None
        self.progress.show(self.exported if self.exported is not None else share)
        count = sum(review.state == "changed" for review in self.reviews)
        edits = f"你改過 {count} 段" if count else "還沒有修改"
        self.right_status["text"] = (
            "，".join(filter(None, [edits, self.saved])) if self.frames else ""
        )

    # ------------------------------------------------------------ monitors and mouse

    def _configured(self, event: tk.Event) -> None:
        if event.widget is self.root:
            self._size_columns()
        if event.widget is self.root and screen.scale_of(self.root) != self.scale:
            if not self.rescaling:
                self.rescaling = self.root.after(120, self._rescale)

    def _window_size(self) -> tuple[float, float]:
        """The size at 100 %. Rounding must not make the window smaller with every move."""
        now = self.root.winfo_width() / self.scale, self.root.winfo_height() / self.scale
        before = self.preferences.width, self.preferences.height
        if max(abs(a - b) for a, b in zip(now, before, strict=True)) > 4:
            self.preferences.width, self.preferences.height = map(round, now)
        return self.preferences.width, self.preferences.height

    def _rescale(self) -> None:
        """The window is on a monitor with another scale: make everything in its size."""
        self.rescaling = None
        if screen.is_dragging():  # wait until the window has been dropped
            self.rescaling = self.root.after(120, self._rescale)
            return
        scale = screen.scale_of(self.root)
        if scale == self.scale:
            return
        if self.root.state() == "normal":
            width, height = self._window_size()
            self.root.minsize(1, 1)
            self.root.geometry(f"{round(width * scale)}x{round(height * scale)}")
            self.root.update_idletasks()
        self.scale = scale
        self.build()

    def _watch_theme(self) -> None:
        if self.is_dark != self.look.dark:
            self.build()
        self.root.after(3000, self._watch_theme)

    def _under(self, event: tk.Event, method: str) -> tk.Misc | None:
        """The closest widget under the mouse that has this method."""
        try:
            widget = self.root.winfo_containing(event.x_root, event.y_root)
        except KeyError:  # a window that is not ours
            return None
        while widget is not None and not hasattr(widget, method):
            if isinstance(widget, tk.Text) and widget.yview() != (0.0, 1.0):
                return None  # it scrolls by itself
            widget = widget.master
        return widget

    def _wheel(self, event: tk.Event) -> None:
        """Turn what is under the mouse, whatever has the focus."""
        widget = self._under(event, "on_wheel")
        if widget:
            widget.on_wheel(-event.delta / 120)

    def _side_wheel(self, event: tk.Event) -> None:
        widget = self._under(event, "on_side_wheel")
        if widget:
            widget.on_side_wheel(-event.delta / 120)

    def _zoom_wheel(self, event: tk.Event) -> None:
        """Make the pages larger or smaller around the mouse."""
        if self._under(event, "on_side_wheel"):
            canvas = self.root.winfo_containing(event.x_root, event.y_root)
            at = event.x_root - canvas.winfo_rootx(), event.y_root - canvas.winfo_rooty()
            self.zoom(1 if event.delta > 0 else -1, at)

    def _callback_failed(self, *error: object) -> None:
        import traceback

        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / "errors.log").open("a", encoding="utf-8") as file:
            traceback.print_exception(*error, file=file)
        traceback.print_exception(*error)

    def quit(self) -> None:
        self.flush()
        if self.root.state() == "normal":
            self._window_size()
        self._save_preferences()
        self.send("quit")
        self.root.withdraw()
        for timer in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.tk.call("after", "cancel", timer)  # the widgets still own the commands
        self.process.join(15)  # it saves the work
        self.root.destroy()
