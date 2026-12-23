"""The window: connects the core process, the pages and the columns."""

from __future__ import annotations

import gc
import tkinter as tk
from collections.abc import Iterator
from dataclasses import replace
from math import log
from multiprocessing.process import BaseProcess
from pathlib import Path
from queue import SimpleQueue
from time import monotonic, sleep
from tkinter import filedialog, messagebox

from pdfglot.client import is_local
from pdfglot.model import PdfglotError
from pdfglot.pipeline import parse_pages
from pdfglot.session import Review, saved_work, settings_for
from pdfglot.translate import Settings, load_glossary

from . import screen
from .columns import Columns
from .editor import Editor
from .guide import Guide
from .look import Look, app_icons
from .messages import in_chinese
from .preferences import Preferences, data_folder
from .render import Renderer
from .search import Hit
from .server import Server
from .sidebar import PANEL_CLASSES, IconBar, Panel
from .tab import Tab
from .viewer import JOINED, LARGEST, SIDES, SMALLEST, PageData, Viewer
from .widgets import Button, Progress, Segments, Slider, TabBar, Tip, line

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except ImportError:  # the app works without dropping files
    TkinterDnD = None

SIZES = (70, 80, 90, 100, 110, 120, 130, 140, 150, 160, 180, 200)  # percent, of the interface
LEAST = 860, 480  # the smallest window, at 100 %
AHEAD, KEPT_PAGES = 40, 120  # translated pages to prepare and to keep, about 150 KB each
REPEAT = 1500  # milliseconds before a search is repeated
POLL = 25  # milliseconds between two looks at the core and the renderer
MODES = [
    ("joined", "拼接對照"),
    ("step", "同步對照"),
    ("translation", "譯文"),
    ("original", "原文"),
]


class App:
    def __init__(self, path: Path | None = None, folder: Path | None = None):
        self.folder = folder or data_folder()
        self.preferences_path = self.folder / "preferences.json"
        self.preferences = Preferences.load(self.preferences_path)
        self.first = path
        self.panel: str | None = "files"
        self.server = Server(self)
        # A new person sees the guide instead of an empty window
        self.guiding = not (self.preferences.guided or self.preferences.recent)
        self.guide: Guide | None = None
        self.current_panel: Panel | None = None
        self.places: dict = {}  # how far the columns were scrolled before they are built again
        self.viewer: Viewer | None = None
        self.editor: Editor | None = None
        self.rescaling: str | None = None
        self.sliding: float | None = None  # zoom that the slider asks for
        self.searching: str | None = None  # a search that is repeated soon

        self.can_drop = False  # files from other windows
        self.root = self._make_root()
        self.root.title("PDFGlot")
        self.root.iconphoto(True, *app_icons(self.root))
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.report_callback_exception = self._callback_failed
        self.renderer = Renderer()
        self.events: SimpleQueue = SimpleQueue()
        self.tab = self._new_tab()  # the visible one
        self.tabs = [self.tab]
        self.leaving: dict[Path, BaseProcess] = {}  # they still save a closed document
        self.scale = screen.scale_of(self.root)
        try:
            self._place_window()
            self.build()
        except BaseException:  # do not leave a dead window and its process behind
            self.tab.process.kill()
            self.root.destroy()
            raise
        self.root.bind("<Configure>", self._configured)
        screen.watch_wheel(self.root, self._wheel, self._zoom_wheel, self._side_wheel)
        for key, action in {
            "o": self.ask_file, "e": self.ask_export, "f": self.show_search,
            "plus": lambda: self.zoom_all(1),
            "equal": lambda: self.zoom_all(1), "minus": lambda: self.zoom_all(-1),
            "w": lambda: self.close(self.tab), "0": lambda: self.zoom_all(0),
            "KP_Add": lambda: self.zoom_all(1),
            "KP_Subtract": lambda: self.zoom_all(-1),
        }.items():  # fmt: skip
            self.root.bind(f"<{screen.KEY}-{key}>", lambda event, a=action: (a(), "break")[1])
        for key, step in (("Tab", 1), ("Shift-Tab", -1)):  # also on a Mac
            self.root.bind(f"<Control-{key}>", lambda e, s=step: (self._next_tab(s), "break")[1])
        if screen.MAC:
            self.root.createcommand("tk::mac::Quit", self.quit)
            self.root.createcommand("tk::mac::OpenDocument", self._open_all)
        self.root.after(POLL, self._poll)
        self.root.after(3000, self._watch_theme)

    def _make_root(self) -> tk.Tk:
        """Tk sometimes cannot read one of its own files on Windows. The next time it can."""
        before = tk._default_root
        for _ in range(3 if TkinterDnD else 0):
            try:
                root = TkinterDnD.Tk(className="PDFGlot")
                root.drop_target_register(DND_FILES)
                root.dnd_bind("<<Drop>>", self._dropped)
                self.can_drop = True
                return root
            except (tk.TclError, RuntimeError):
                if tk._default_root is not before:  # half made, it would keep the app running
                    tk._default_root.destroy()
            gc.collect()  # here, because Tk crashes if another thread clears a window away
            sleep(0.2)
        return tk.Tk(className="PDFGlot")  # files cannot be dropped, but everything else works

    def run(self) -> None:
        self.server.check()
        if self.first:
            self.open(self.first)
        self.root.mainloop()

    # ------------------------------------------------------------ core process

    def send(self, *command: object) -> None:
        """To the core of the visible document."""
        self.tab.send(*command)
        if command[0] in ("set_text", "use", "keep", "restore", "choose"):
            self.tab.saved = "正在儲存"
            self._show_status()

    def _poll(self) -> None:
        """Again and again, also after an error. Otherwise the window would never change again."""
        try:
            self._take_events()
        finally:
            self.root.after(POLL, self._poll)

    def _take_events(self) -> None:
        for _ in range(200):  # leave time for the mouse and the keyboard
            if self.events.empty():
                break
            tab, name, values = self.events.get()
            if tab in self.tabs:
                owner = self if hasattr(self, f"on_{name}") else self.server
                getattr(owner, f"on_{name}")(tab, *values)
        if self.viewer:
            self.viewer.take_pictures()
            self._ask_for_pages()

    def _ask_for_pages(self) -> None:
        """One page at a time, so that scrolling does not fill the queue of the core."""
        tab = self.tab
        if tab.asked is None:
            for number in (*self.viewer.visible(), *self._pages_ahead()):
                if number not in tab.pages or number in tab.stale:
                    tab.stale.discard(number)
                    tab.asked = number
                    self.send("view", number)
                    break

    def _pages_ahead(self) -> Iterator[int]:
        """Translated pages that will be needed soon, while there is nothing else to do."""
        tab, page = self.tab, self.tab.position.page
        if tab.running or tab.exported is not None or self.viewer.pulling:
            return
        for step in range(1, AHEAD + 1):
            for number in (page + step, page - step) if step <= AHEAD // 4 else (page + step,):
                if number in tab.finished:
                    yield number

    def on_gone(self, tab: Tab) -> None:
        tab.running = tab.pausing = False
        tab.asked, tab.active = None, {}
        tab.start_core()
        self.server.lost(tab)
        if tab.path:
            text = f"處理「{tab.path.name}」的程式意外停止了。你的修改都已經存好。要重新載入嗎？"
            if messagebox.askretrycancel("PDFGlot", text):
                self._load(tab, tab.path, keep=True)
            else:
                self.close(tab)

    def on_error(self, tab: Tab, command: str, message: str) -> None:
        name = f"{tab.path.name}\n\n" if tab.path and len(self.tabs) > 1 else ""
        if command == "open":
            self.close(tab)
        if command == "view":
            tab.asked = None
        tab.message, tab.exported = "發生問題，請看訊息", None
        self._refresh()
        messagebox.showerror("PDFGlot", name + message)
        tab.message = ""
        self._show_status()

    # ------------------------------------------------------------ document

    def ask_file(self) -> None:
        names = filedialog.askopenfilenames(
            parent=self.root, title="開啟 PDF", filetypes=[("PDF 文件", "*.pdf")]
        )
        for name in names:
            self.open(Path(name))

    def _open_all(self, *names: str) -> None:
        """Files that were opened with the app in the Finder."""
        for name in names:
            self.open(Path(name))

    def _dropped(self, event: tk.Event) -> str:
        names = [Path(name) for name in self.root.tk.splitlist(event.data)]
        files = [name for name in names if name.suffix.lower() == ".pdf"]
        for file in files:
            self.root.after_idle(self.open, file)
        if not files:
            self.tab.message = "只能開啟 PDF 檔"
            self._show_status()
        return event.action

    def settings(self, tab: Tab) -> Settings:
        preferences = self.preferences
        glossary = {}
        if preferences.glossary:
            glossary = load_glossary(Path(preferences.glossary))
        return settings_for(
            *tab.languages, url=preferences.url,
            model=preferences.model or None, key=self.server.key or None, glossary=glossary,
            workers=preferences.workers or None,
        )  # fmt: skip

    def _new_tab(self) -> Tab:
        now = self.preferences
        mode = now.view if now.view in SIDES else JOINED
        return Tab(self.folder, self.events, (now.source, now.target), mode)

    def open(self, path: Path) -> None:
        path = path.resolve()
        for tab in self.tabs:
            if tab.path == path:
                self.select(tab)
                return
        if self.tab.path:
            self.tabs.append(self._new_tab())
        self.panel = self.panel or "files"
        self._load(self.tabs[-1], path)

    def _load(self, tab: Tab, path: Path, keep: bool = False) -> None:
        """Read a document into a tab. ``keep``: go on at the same place."""
        self.flush()
        try:
            settings = self.settings(tab)
        except PdfglotError as error:  # the glossary has gone
            messagebox.showwarning("PDFGlot", in_chinese(str(error)) + "\n這次先不使用詞彙表。")
            self.preferences.glossary = ""
            settings = self.settings(tab)
        position, page_range = tab.position, tab.page_range
        tab.forget(position.mode)
        if keep:
            tab.position, tab.page_range = replace(position, selected=None), page_range
        tab.path, tab.message = path, "正在開啟"
        self.select(tab)

        def when_saved() -> None:
            """Closing it a moment ago may still be saving its work."""
            if path in self.leaving and self.leaving[path].is_alive():
                self.root.after(50, when_saved)
            else:
                self.leaving.pop(path, None)
                tab.send("open", path, settings)

        when_saved()

    def select(self, tab: Tab) -> None:
        self.flush()
        self.tab, self.guiding = tab, False
        self._build_centre()
        self._build_panel()
        self._refresh()

    def _next_tab(self, step: int) -> None:
        self.select(self.tabs[(self.tabs.index(self.tab) + step) % len(self.tabs)])

    def close(self, tab: Tab) -> None:
        if not tab.path:
            return
        self.flush()
        if len(self.tabs) == 1:
            tab.send("close")
            tab.forget(tab.position.mode)
            self.select(tab)
        else:
            tab.send("quit")
            self.leaving[tab.path] = tab.process
            index = self.tabs.index(tab)
            self.tabs.remove(tab)
            self.select(self.tabs[max(index - 1, 0)] if tab is self.tab else self.tab)
            self.server.lost(tab)

    def on_opened(self, tab: Tab, path: Path, work: Path, frames: list, finished: set) -> None:
        tab.frames, tab.finished, tab.work, tab.message = frames, finished, work, ""
        for other in self.tabs:
            if other is not tab and other.work == work:  # a copy with the same contents
                self.close(tab)
                self.select(other)
                other.message = "這份文件已經在這個分頁打開了"
                self._show_status()
                return
        self.preferences.opened(path)
        self._save_preferences()
        if tab is self.tab:
            self.select(tab)

    def on_page(self, tab: Tab, number: int, data: bytes | None, views: list) -> None:
        tab.versions += 1
        tab.pages[number] = PageData(tab.versions, data, views)
        if len(tab.pages) > KEPT_PAGES:
            del tab.pages[max(tab.pages, key=lambda other: abs(other - tab.position.page))]
        if tab.asked == number:
            tab.asked = None
        if tab is self.tab and self.viewer:
            self.viewer.draw()
            if tab.position.selected and tab.position.selected[0] == number:
                self._show_selected()

    def _show_selected(self, message: str = "") -> None:
        number, name = self.tab.position.selected
        page = self.tab.pages.get(number)
        view = next((v for v in page.views if v.id == name), None) if page else None
        self.editor.show(view, message)

    def pick(self, number: int, name: str, reveal: bool = False) -> None:
        self.tab.position.selected = number, name
        if not self.preferences.editor:
            self._show_column("right", True)
        self.viewer.select(number, name, reveal)
        if number in self.tab.pages:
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

    # ------------------------------------------------------------ search

    def show_search(self) -> None:
        """Open the panel, or go back to its field."""
        if self.panel != "search":
            self.toggle_panel("search")
        entry = self.current_panel.entry
        entry.focus_set()
        entry.select_range(0, "end")

    def search(self, query: str) -> None:
        search = self.tab.search
        search.start(query if self.tab.frames else "")
        self.send("search", search.run, search.query)
        self._show_found()

    def _search_again(self) -> None:
        """Soon, because the translation has changed. Many pages may change one after another."""
        if self.panel == "search" and self.tab.search.query and not self.searching:
            self.searching = self.root.after(REPEAT, self._repeat_search)

    def _repeat_search(self) -> None:
        self.searching = None
        if self.panel == "search" and self.tab.search.query:
            if self.tab.search.done:
                self.search(self.tab.search.query)
            else:
                self._search_again()

    def on_found(
        self, tab: Tab, run: int, hits: list[Hit], pages: int, done: bool, more: bool
    ) -> None:
        if run == tab.search.run:
            tab.search.add(hits, pages, done, more)
            if tab is self.tab:
                self._show_found()

    def step_search(self, step: int) -> None:
        hit = self.tab.search.step(step, self.tab.position.page)
        if hit:
            self.show_hit(hit)

    def show_hit(self, hit: Hit) -> None:
        self.tab.search.current = hit
        if not self.viewer:
            return
        if hit.side not in self.viewer.sides:  # it would not be visible
            self.modes.show(JOINED)
            self._set_mode(JOINED)
        self._show_found(reveal=True)

    def _show_found(self, reveal: bool = False) -> None:
        """The marks on the pages are there as long as the panel is open."""
        search, is_open = self.tab.search, self.panel == "search"
        if is_open and self.current_panel:
            self.current_panel.refresh()
        if self.viewer:
            query, hit = (search.query, search.current) if is_open else ("", None)
            if reveal or (query, hit) != (self.viewer.query, self.viewer.hit):
                self.viewer.mark(query, hit, reveal)

    # ------------------------------------------------------------ translation

    def start_or_pause(self) -> None:
        if self.tab.running:
            self.tab.pausing = True
            self.send("pause")
            self._refresh()
        else:
            self._translate(again=False)

    def _translate(self, again: bool) -> None:
        if self.server.problem and is_local(self.server.url):
            text = f"還不能翻譯。{self.server.problem}\n\n要打開設定的步驟嗎？"
            if messagebox.askokcancel("PDFGlot", text):
                self.show_guide()
            return
        try:
            self.tab.wanted = self.tab.numbers()
            settings = self.settings(self.tab)
        except PdfglotError as error:
            messagebox.showerror("PDFGlot", in_chinese(str(error)))
            return
        self.flush()
        self.send("settings", settings)
        if again:
            self.send("forget", self.tab.wanted)
            self.tab.finished -= set(self.tab.wanted)
            self.tab.stale |= set(self.tab.wanted)
        self.tab.running = True
        self.send("translate", self.tab.wanted)
        self._refresh()

    def translate_again(self) -> None:
        self._translate(again=True)

    def on_finished(self, tab: Tab, number: int) -> None:
        tab.stale.add(number)
        if tab is self.tab:
            self._search_again()

    def on_progress(self, tab: Tab, active: dict, finished: set[int], running: bool) -> None:
        changed = (active, finished, running) != (tab.active, tab.finished, tab.running)
        tab.active, tab.finished = active, finished
        if tab.running and not running:
            tab.pausing = False
            tab.stale |= set(tab.pages)
        tab.running = running
        if changed:
            self._refresh()

    def on_reviews(self, tab: Tab, reviews: list[Review]) -> None:
        tab.reviews, tab.saved = reviews, "已自動儲存"
        if tab is self.tab:
            self._search_again()
        self._refresh()

    # ------------------------------------------------------------ one block

    def _is_shown(self, tab: Tab, number: int, name: str) -> bool:
        return tab is self.tab and bool(self.editor) and self.editor.is_showing(number, name)

    def on_changed(self, tab: Tab, number: int, name: str, message: str | None) -> None:
        if self._is_shown(tab, number, name):
            view = next(v for v in tab.pages[number].views if v.id == name)
            rejected = bool(message) and "還沒套用" in message
            self.editor.show(view, message or "")
            if rejected:
                tab.saved = ""
                self._show_status()

    def on_choices(self, tab: Tab, number: int, name: str, choices: list) -> None:
        if self._is_shown(tab, number, name):
            self.editor.offer(choices)

    def on_unanswered(self, tab: Tab, number: int, name: str, message: str) -> None:
        if self._is_shown(tab, number, name):
            self.editor.unanswered(message)

    def flush(self) -> None:
        if self.editor:
            self.editor.flush()

    # ------------------------------------------------------------ export

    def ask_export(self) -> None:
        if not self.tab.frames:
            return
        self.flush()
        bilingual = self.preferences.bilingual
        ending = "左右對照" if bilingual else "譯文"
        name = filedialog.asksaveasfilename(
            parent=self.root, title="匯出 PDF", defaultextension=".pdf",
            initialdir=self.tab.path.parent, initialfile=f"{self.tab.path.stem}_{ending}.pdf",
            filetypes=[("PDF 文件", "*.pdf")],
        )  # fmt: skip
        if name:
            self.export(Path(name))

    def export(self, target: Path) -> None:
        try:
            numbers = self.tab.numbers()
        except PdfglotError as error:
            messagebox.showerror("PDFGlot", in_chinese(str(error)))
            return
        missing = len(set(numbers) - self.tab.finished)
        if missing and not messagebox.askokcancel(
            "PDFGlot", f"有 {missing} 頁還沒有翻完，這些地方會是原文。還是要匯出嗎？"
        ):
            return
        self.tab.message, self.tab.exported = "正在匯出", 0.0
        self._show_status()
        self.send("export", target, numbers, self.preferences.bilingual)

    def on_exporting(self, tab: Tab, done: int, total: int) -> None:
        tab.message = f"正在匯出，準備好 {done} / {total} 頁" if done < total else "正在寫入檔案"
        tab.exported = done / total
        self._show_status()

    def on_exported(
        self, tab: Tab, target: Path, placed: int, failed: int, damaged: list[int]
    ) -> None:
        tab.message, tab.exported = f"已匯出 {target.name}", None
        self._show_status()
        text = f"已經匯出到\n{target}\n\n放進了 {placed} 段譯文。"
        if failed:
            text += f"\n有 {failed} 段沒有譯文，保留了原文。"
        if damaged:
            pages = "、".join(map(str, damaged))
            text += f"\n第 {pages} 頁在譯文以外的地方也有變動，請檢查。"
        if messagebox.askyesno("PDFGlot", text + "\n\n要現在打開它嗎？"):
            screen.show(target)

    # ------------------------------------------------------------ settings

    def _save_preferences(self) -> None:
        try:
            self.preferences.save(self.preferences_path)
        except OSError:
            pass  # they are only a convenience

    def server_changed(self, models: bool = False) -> None:
        """``models``: there are other ones to choose from."""
        if models and self.panel == "translation":
            self._build_panel()
        if self.guide:
            self.guide.refresh()
        if self.panel == "translation" and self.current_panel:
            self.current_panel.refresh()
        self._show_status()

    def set_preference(self, name: str, value: object) -> None:
        setattr(self.preferences, name, value)
        self._save_preferences()

    def set_source(self, source: str) -> None:
        old, target = self.tab.languages
        self._set_languages(source, old if source == target else target)

    def set_target(self, target: str) -> None:
        source, old = self.tab.languages
        self._set_languages(old if target == source else source, target)

    def swap_languages(self) -> None:
        self._set_languages(*reversed(self.tab.languages))

    def _set_languages(self, source: str, target: str) -> None:
        """For this document, and for those that are opened later."""
        tab = self.tab
        if (source, target) == tab.languages:
            return
        tab.languages = source, target
        self.preferences.source = source
        self.set_preference("target", target)
        if tab.path:
            self._load(tab, tab.path, keep=True)  # each pair of languages has its own saved work
        else:
            self._build_panel()

    def set_pages(self, pages: str) -> None:
        try:
            if self.tab.frames:
                parse_pages(pages or None, len(self.tab.frames))
        except PdfglotError as error:
            messagebox.showerror("PDFGlot", in_chinese(str(error)))
        self.tab.page_range = pages.strip()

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
        self.set_preference("glossary", name)
        self._build_panel()

    def set_theme(self, theme: str) -> None:
        self.set_preference("theme", theme)
        self.root.after_idle(self.build)

    def zoom_all(self, direction: int) -> None:
        """Make all letters, icons and controls larger or smaller. 0 goes back to 100 %."""
        now = self.interface_zoom()
        steps = [z for z in SIZES if (z > now if direction > 0 else z < now)]
        new = 100 if direction == 0 else (steps or [now])[0 if direction > 0 else -1]
        self.tab.message = ""
        if direction > 0 and new > self._largest_zoom():
            self.tab.message = "視窗要再大一點，介面才能繼續放大"
        elif new != self.preferences.zoom:
            self.set_preference("zoom", new)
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
        self.set_preference("bilingual", value == "both")

    def set_marks(self, value: str) -> None:
        self.set_preference("marks", value == "on")
        if self.viewer:
            self.viewer.marks = self.preferences.marks
            self.viewer.draw()

    # ------------------------------------------------------------ what is kept

    def clear_recent(self) -> None:
        text = "要清除「最近開啟」的記錄嗎？\n\nPDF 檔案和已儲存的譯文都不會動到。"
        if messagebox.askokcancel("PDFGlot", text):
            self.preferences.forget_opened()
            self._save_preferences()
            self._build_panel()

    def kept_work(self) -> list[Path]:
        """Saved work that can be cleared: not that of the open documents."""
        open_ones = {tab.work.stem for tab in self.tabs if tab.work}
        return [path for path in saved_work(self.folder) if path.stem not in open_ones]

    def clear_work(self) -> None:
        if any(tab.path and not tab.work for tab in self.tabs) or any(
            process.is_alive() for process in self.leaving.values()
        ):
            messagebox.showinfo("PDFGlot", "有文件正在開啟或關閉，請等一下再試。")
            return
        text = (
            f"要刪除 {len(self.kept_work())} 份已儲存的譯文嗎？\n\n"
            "你自己改過的段落也會一起刪除，而且不能復原。"
            "下次打開這些文件，要從頭翻譯。\n\n原本的 PDF 和已經匯出的檔案不會動到。"
        )
        if any(tab.work for tab in self.tabs):
            text += "\n現在打開的文件也會保留。"
        if messagebox.askokcancel("PDFGlot", text, icon="warning", default="cancel"):
            self.send("clear", {tab.work for tab in self.tabs if tab.work})

    def on_cleared(self, tab: Tab, gone: int, stayed: int) -> None:
        self.tab.message = f"已清除 {gone} 份譯文"
        if stayed:
            self.tab.message += f"，有 {stayed} 份正在使用，沒有刪除"
        if self.panel == "settings":
            self._build_panel()
        self._show_status()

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
        self._remember_places()
        for child in self.root.winfo_children():
            child.destroy()
        self.viewer, self.editor, self.guide = None, None, None
        self.look = look = Look(self.root, self.is_dark, self.scale, self.interface_zoom() / 100)
        c, px = look.colours, look.px
        self.root.configure(background=c.centre)
        self.root.minsize(*map(px, LEAST))
        screen.colour_title(self.root, look.dark)

        footer = tk.Frame(self.root, background=c.bar)
        footer.pack(side="bottom", fill="x")
        line(self.root, look, "bottom")
        options = {"font": look.small, "background": c.bar, "foreground": c.quiet}
        self.left_status = tk.Label(footer, cursor="hand2", **options)
        self.left_status.bind("<Button-1>", lambda event: self.show_guide())
        Tip(self.left_status, look, "設定模型")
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
        self.columns = Columns(self.root, look, self.preferences, self._show_column)
        self.panel_grip = self.columns.grip(self.root, "left")
        self.current_panel = None
        self.centre = tk.Frame(self.root, background=c.centre)
        self.centre.pack(side="right", fill="both", expand=True)
        self._build_centre()
        self._build_panel()
        self._refresh()

    def _remember_places(self) -> None:
        """Where the columns are scrolled to, before they are built again."""
        self.places = {}
        if self.current_panel:
            self.places["panel"] = self.current_panel.scrolled()
        if self.guide:
            self.places["guide"] = self.guide.area.scrolled()
        if self.editor:
            self.places["editor"] = self._edited(), self.editor.area.scrolled()

    def _edited(self) -> tuple:
        return self.viewer.source, self.viewer.position.selected

    def _build_centre(self) -> None:
        if self.guide or self.editor:
            self._remember_places()
        for child in self.centre.winfo_children():
            child.destroy()
        self.viewer, self.editor, self.percent, self.guide = None, None, None, None
        self.columns.holders.pop("right", None)
        self.tab_bar = TabBar(self.centre, self.look, self.select, self.close, self.ask_file)
        if self.tab.path:
            self.tab_bar.pack(fill="x")
            line(self.centre, self.look, "top")
        if self.guiding:
            self.guide = Guide(self.centre, self)
            self.guide.pack(fill="both", expand=True)
            self.guide.area.go_back(self.places.pop("guide", 0))
        elif self.tab.frames:
            self._build_document()
            self.columns.fit()
        else:
            self._build_welcome()

    def _build_panel(self) -> None:
        if self.current_panel:
            self._remember_places()
            self.current_panel.destroy()
            self.current_panel = None
        if self.panel:
            self.columns.holders["left"] = self.panel_holder
            self.panel_holder.pack(side="left", fill="y", before=self.centre)
            self.panel_grip.pack(side="left", fill="y", before=self.centre)
            self.current_panel = PANEL_CLASSES[self.panel](self.panel_holder, self, self.panel)
            self.current_panel.pack(fill="both", expand=True)
            if "panel" in self.places:
                self.current_panel.go_back(*self.places.pop("panel"))
        else:
            self.panel_holder.pack_forget()
            self.panel_grip.pack_forget()
            self.columns.holders.pop("left", None)
        self.columns.fit()

    def _show_column(self, name: str, shown: bool) -> None:
        """A column was pulled so narrow that it closes, or was opened again."""
        if name == "left":
            self.toggle_panel(self.panel)
        else:
            self.set_preference("editor", shown)
            self._place_editor()

    def _place_editor(self) -> None:
        if self.preferences.editor:
            self.columns.holders["right"] = self.editor_holder
            self.editor_holder.pack(side="right", fill="y", before=self.editor_grip)
        else:
            self.columns.holders.pop("right", None)
            self.editor_holder.pack_forget()
        self.columns.fit()

    def show_guide(self) -> None:
        self.flush()
        self.guiding = True
        self._build_centre()

    def close_guide(self) -> None:
        self.set_preference("guided", True)
        self.select(self.tab)

    def _build_welcome(self) -> None:
        look, c = self.look, self.look.colours
        box = tk.Frame(self.centre, background=c.centre)
        box.place(relx=0.5, rely=0.45, anchor="center")
        title = "正在開啟" if self.tab.path else "把 PDF 拖進來"
        options = {"background": c.centre, "foreground": c.text}
        tk.Label(box, text=title, font=look.title, **options).pack()
        if not self.tab.path:
            Button(box, look, "選擇檔案", self.ask_file, primary=True).pack(pady=look.px(18))
            options["foreground"] = c.quiet
            hint = "在左側的「翻譯設定」選語言、頁數和模型"
            tk.Label(box, text=hint, font=look.text, **options).pack()

    def _build_document(self) -> None:
        look, c, px = self.look, self.look.colours, self.look.px
        head = tk.Frame(self.centre, background=c.centre, height=px(44))
        head.pack(fill="x")
        head.pack_propagate(False)
        line(self.centre, look, "top")
        Button(head, look, "匯出 PDF", self.ask_export, primary=True, height=32).pack(
            side="right", padx=px(10)
        )
        self.modes = Segments(head, look, MODES, self.tab.position.mode, self._set_mode, height=32)
        self.modes.pack(side="left", padx=(px(14), 0))
        zoom = tk.Frame(head, background=c.centre)
        zoom.pack(side="left", padx=px(12))
        for text, step in (("−", -1), ("", 0), ("+", 1)):
            button = Button(
                zoom, look, text, lambda s=step: self.zoom(s), quiet=True, height=32, padding=9,
                room="" if step else "400%",
            )  # fmt: skip
            button.pack(side="left")
            if step == 0:
                self.percent = button
        self.slider = Slider(zoom, look, self._slide)
        # The first thing to go when there is little room
        head.bind(
            "<Configure>",
            lambda event: (
                self.slider.pack(side="left")
                if event.width > px(660)
                else self.slider.pack_forget()
            ),
        )

        self.editor_holder = tk.Frame(self.centre, background=c.side, width=1)
        self.editor_holder.pack_propagate(False)
        self.editor_grip = self.columns.grip(self.centre, "right")
        self.editor_grip.pack(side="right", fill="y")
        self._place_editor()
        self.editor = Editor(self.editor_holder, look, self.send)
        self.editor.pack(fill="both", expand=True)
        self.viewer = Viewer(
            self.centre, look, self.tab.path, self.tab.frames, self.tab.pages, self.tab.position,
            self.preferences.marks, self.renderer, self.pick, self._moved,
        )  # fmt: skip
        self.viewer.pack(side="left", fill="both", expand=True)
        if self.tab.position.selected:
            self._show_selected()
            edited, place = self.places.pop("editor", (None, 0))
            if edited == self._edited():
                self.editor.area.go_back(place)

    def _set_mode(self, mode: str) -> None:
        self.set_preference("view", mode)
        self.viewer.set_mode(mode)

    def zoom(self, direction: int, at: tuple[int, int] | None = None) -> None:
        if self.viewer:
            self.viewer.zoom(direction, at)

    def _slide(self, value: float) -> None:
        """The mouse sends more steps than can be drawn, so only the last one counts."""
        if self.sliding is None:
            self.root.after_idle(self._slide_now)
        self.sliding = SMALLEST * (LARGEST / SMALLEST) ** value

    def _slide_now(self) -> None:
        zoom, self.sliding = self.sliding, None
        if self.viewer and zoom:
            self.viewer.zoom_to(zoom)

    def _moved(self) -> None:
        if self.viewer and self.percent:
            self.percent.say(f"{self.viewer.percent}%")
            # Every step of the slider changes the size by the same share
            self.slider.show(log(self.viewer.percent / 100 / SMALLEST, LARGEST / SMALLEST))
        if self.panel == "files" and self.current_panel:
            self.current_panel.moved()

    def toggle_panel(self, name: str) -> None:
        self.panel = None if self.panel == name else name
        self._build_panel()
        self._refresh()
        if self.panel == "search":
            self.show_search()
            self._search_again()  # the translation may have changed in the meantime

    def _refresh(self) -> None:
        """Show what has changed in the tabs, the columns and at the bottom."""
        self.tab_bar.show(self.tabs, self.tab)
        self.icons.show(self.panel, self.tab.failed_pages().total())
        if self.current_panel:
            self.current_panel.refresh()
        self._show_found()
        self._show_status()

    def _show_status(self) -> None:
        self.left_status["text"] = self.server.status()
        self.middle_status["text"] = self.tab.status()
        self.progress.show(self.tab.progress())
        self.right_status["text"] = self.tab.edits()

    # ------------------------------------------------------------ monitors and mouse

    def _configured(self, event: tk.Event) -> None:
        if event.widget is self.root:
            self.columns.fit()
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

    def _wheel(self, event: tk.Event, steps: float) -> None:
        """Turn what is under the mouse, whatever has the focus."""
        widget = self._under(event, "on_wheel")
        if widget:
            widget.on_wheel(-steps)

    def _side_wheel(self, event: tk.Event, steps: float) -> None:
        widget = self._under(event, "on_side_wheel")
        if widget:
            widget.on_side_wheel(-steps)

    def _zoom_wheel(self, event: tk.Event, steps: float) -> None:
        """Make the pages larger or smaller around the mouse."""
        if self._under(event, "on_side_wheel"):
            canvas = self.root.winfo_containing(event.x_root, event.y_root)
            at = event.x_root - canvas.winfo_rootx(), event.y_root - canvas.winfo_rooty()
            self.zoom(1 if steps > 0 else -1, at)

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
        for tab in self.tabs:
            tab.send("quit")
        self.root.withdraw()
        self.renderer.stop()
        for timer in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.tk.call("after", "cancel", timer)  # the widgets still own the commands
        end = monotonic() + 15
        for process in [*(tab.process for tab in self.tabs), *self.leaving.values()]:
            process.join(max(end - monotonic(), 0))  # it saves the work
        self.root.destroy()
