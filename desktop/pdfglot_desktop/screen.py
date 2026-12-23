"""Everything that differs between Windows, macOS and Linux in the window."""

from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from collections.abc import Callable
from time import monotonic

MAC = sys.platform == "darwin"
FAMILIES = {  # fonts with Traditional Chinese, the best one first
    "win32": ("Microsoft JhengHei UI",),
    "darwin": ("PingFang TC", "Heiti TC"),
}.get(sys.platform, ("Noto Sans CJK TC", "Noto Sans TC", "Source Han Sans TC", "Noto Sans"))
KEY, KEY_NAME = ("Command", "Command") if MAC else ("Control", "Ctrl")  # for shortcuts
WHEEL = 4 if MAC else 120  # what one step of the wheel counts in an event


def watch_wheel(root: tk.Misc, plain: Callable, zoom: Callable, side: Callable) -> None:
    """Each function gets the event and the steps, which are positive for up."""
    for prefix, action in (("", plain), (f"{KEY}-", zoom), ("Shift-", side)):
        if sys.platform == "linux":  # there the wheel is two buttons
            for number, steps in ((4, 1), (5, -1)):
                root.bind_all(
                    f"<{prefix}Button-{number}>", lambda event, a=action, s=steps: a(event, s)
                )
        else:
            root.bind_all(
                f"<{prefix}MouseWheel>", lambda event, a=action: a(event, event.delta / WHEEL)
            )


def make_borderless(window: tk.Toplevel) -> None:
    """For lists and hints. Call it before the window is shown."""
    if MAC:
        window.tk.call("::tk::unsupported::MacWindowStyle", "style", window, "help", "noActivates")
    else:
        window.overrideredirect(True)


def outside() -> dict[str, str]:
    """The environment for other programs. A packed app has its own libraries in it."""
    variables = dict(os.environ)
    if getattr(sys, "frozen", False) and sys.platform == "linux":
        before = variables.pop("LD_LIBRARY_PATH_ORIG", None)
        variables.pop("LD_LIBRARY_PATH", None)
        if before:
            variables["LD_LIBRARY_PATH"] = before
    return variables


def show(target: object) -> None:
    """Open a file or an address with the program the person uses for it."""
    if sys.platform == "win32":
        os.startfile(target)
    else:
        try:
            subprocess.Popen(["open" if MAC else "xdg-open", str(target)], env=outside())
        except OSError:
            pass  # there is no such program


if sys.platform == "win32":
    import ctypes
    import winreg
    from ctypes import wintypes

    _user = ctypes.WinDLL("user32")
    _user.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    _user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user.GetAncestor.restype = wintypes.HWND
    _user.GetDpiForWindow.argtypes = [wintypes.HWND]
    _user.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user.GetAsyncKeyState.restype = ctypes.c_short
    _user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user.MonitorFromWindow.restype = wintypes.HMONITOR
    _user.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
    _dwm = ctypes.WinDLL("dwmapi")
    _dwm.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
    ]  # fmt: skip

    PER_MONITOR_AWARE_V2 = -4
    ROOT, LEFT_BUTTON, DARK_TITLE, CORNERS, ROUND = 2, 1, 20, 33, 2
    NEAREST = 2

    class _Monitor(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD), ("whole", wintypes.RECT), ("work", wintypes.RECT),
            ("flags", wintypes.DWORD),
        ]  # fmt: skip

    def be_scale_aware() -> None:
        """Without this, Windows enlarges a blurred picture of the window."""
        try:
            _user.SetProcessDpiAwarenessContext(ctypes.c_void_p(PER_MONITOR_AWARE_V2))
        except AttributeError:  # before Windows 10 1703
            pass

    def _frame(window: tk.Misc) -> int:
        return _user.GetAncestor(window.winfo_id(), ROOT)

    def scale_of(window: tk.Misc) -> float:
        """1.0 for 100 %, 1.25 for 125 %, for the monitor the window is on."""
        return (_user.GetDpiForWindow(_frame(window)) or 96) / 96

    def room_of(window: tk.Misc) -> tuple[int, int]:
        """The first and the last row of the monitor the window is on, without the taskbar."""
        monitor = _Monitor(size=ctypes.sizeof(_Monitor))
        _user.GetMonitorInfoW(
            _user.MonitorFromWindow(_frame(window), NEAREST), ctypes.byref(monitor)
        )
        return monitor.work.top, monitor.work.bottom

    def is_dragging() -> bool:
        return bool(_user.GetAsyncKeyState(LEFT_BUTTON) & 0x8000)

    def system_is_dark() -> bool:
        path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
        except OSError:
            return False

    def colour_title(window: tk.Misc, dark: bool) -> None:
        _set(window, DARK_TITLE, dark)

    def round_corners(window: tk.Misc) -> None:
        """Round corners and a shadow for menus. Windows 10 ignores it."""
        _set(window, CORNERS, ROUND)

    def _set(window: tk.Misc, attribute: int, value: int) -> None:
        number = ctypes.c_int(value)
        _dwm.DwmSetWindowAttribute(_frame(window), attribute, ctypes.byref(number), 4)

else:

    def be_scale_aware() -> None:
        pass

    def scale_of(window: tk.Misc) -> float:
        return max(1.0, window.winfo_fpixels("1i") / 96)

    def room_of(window: tk.Misc) -> tuple[int, int]:
        return 0, window.winfo_screenheight()

    def is_dragging() -> bool:
        return False

    _dark = [False, 0.0]  # the last answer, and until when it counts

    def system_is_dark() -> bool:
        if monotonic() > _dark[1]:
            command = (
                ["defaults", "read", "-g", "AppleInterfaceStyle"]
                if MAC
                else ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"]
            )
            try:
                answer = subprocess.run(
                    command, capture_output=True, text=True, timeout=2, env=outside()
                ).stdout
            except (OSError, subprocess.TimeoutExpired):
                answer = ""
            _dark[:] = ["dark" in answer.lower(), monotonic() + 10]
        return _dark[0]

    def colour_title(window: tk.Misc, dark: bool) -> None:
        if MAC:
            try:
                name = "darkaqua" if dark else "aqua"
                window.tk.call("::tk::unsupported::MacWindowStyle", "appearance", window, name)
            except tk.TclError:  # an older Tk
                pass

    def round_corners(window: tk.Misc) -> None:
        pass
