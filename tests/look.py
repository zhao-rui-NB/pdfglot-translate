# ruff: noqa
import subprocess, sys, tempfile, time, threading
from pathlib import Path

sys.path.insert(0, "examples")
from drawing import save
from make_samples import make
from pdfglot_desktop.app import App
from pdfglot_desktop import screen
import os


def main():
    out = Path(sys.argv[1]).resolve()
    t = threading.Timer(150, os._exit, [3])
    t.daemon = True
    t.start()
    app = App(folder=Path(tempfile.mkdtemp()))
    print(
        screen.FAMILIES,
        app.look.family,
        app.can_drop,
        app.scale,
        app.root.tk.call("info", "patchlevel"),
        app.root.tk.call("info", "library"),
        flush=True,
    )

    def shot(name, secs=2):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            app.root.update()
            time.sleep(0.01)
        cmd = ["screencapture", "-x"] if screen.MAC else ["import", "-window", "root"]
        print(
            name,
            subprocess.run([*cmd, str(out / f"{name}.png")], capture_output=True, text=True),
            flush=True,
        )

    app.root.lift()
    app.server.check()
    shot("guide", 6)
    pdf = Path(tempfile.mkdtemp()) / "sample.pdf"
    save(make(4), pdf)
    app.open(pdf)
    shot("document", 8)
    app.toggle_panel("translation")
    shot("settings")
    app.current_panel.inside.winfo_children()
    from pdfglot_desktop.widgets import Choice

    def find(w):
        for c in w.winfo_children():
            if isinstance(c, Choice):
                return c
            f = find(c)
            if f:
                return f

    find(app.current_panel)._open()
    shot("list")
    app.preferences.theme = "dark"
    app.build()
    shot("dark")
    app.quit()
    print("ended")


if __name__ == "__main__":
    main()
