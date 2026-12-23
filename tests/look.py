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

    box = find(app.current_panel)
    box._open()
    shot("list")
    if screen.MAC:
        import ctypes

        cg = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )

        class P(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

        cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        cg.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32, P, ctypes.c_uint32]
        cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]

        def click(x, y):
            for kind in (5, 1, 2):
                cg.CGEventPost(0, cg.CGEventCreateMouseEvent(None, kind, P(x, y), 0))
                end = time.monotonic() + 0.3
                while time.monotonic() < end:
                    app.root.update()
                    time.sleep(0.01)

        p = box.popup
        print("popup", p and (p.winfo_ismapped(), p.winfo_geometry()), box.current, flush=True)
        click(p.winfo_rootx() + 40, p.winfo_rooty() + p.winfo_height() - 20)
        shot("clicked", 1)
        box = find(app.current_panel)
        print("after a click on the last row", box.popup, box.current, flush=True)
        click(box.winfo_rootx() + 40, box.winfo_rooty() + 15)
        shot("again", 1)
        print("after a click on the box", box.popup, flush=True)
        click(box.winfo_rootx() + 40, box.winfo_rooty() + 15)
        print("after a second click on the box", box.popup, flush=True)
        click(box.winfo_rootx() + 40, box.winfo_rooty() + 15)
        print("opened", box.popup, flush=True)
        click(700, 500)
        shot("elsewhere", 1)
        print("after a click elsewhere", box.popup, flush=True)
        box._open()
        app.root.update()
        subprocess.run(["open", "-a", "Finder"])
        shot("other_app", 2)
        print("after a change to the Finder", box.popup, flush=True)
        if box.popup:
            box._close()
    app.preferences.theme = "dark"
    app.build()
    shot("dark")
    app.quit()
    print("ended")


if __name__ == "__main__":
    main()
