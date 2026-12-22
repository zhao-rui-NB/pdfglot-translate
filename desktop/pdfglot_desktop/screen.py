"""What Windows knows about monitors and colours. Other systems get plain defaults."""

from __future__ import annotations

import sys
import tkinter as tk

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
    _dwm = ctypes.WinDLL("dwmapi")
    _dwm.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
    ]  # fmt: skip

    PER_MONITOR_AWARE_V2 = -4
    ROOT, LEFT_BUTTON, DARK_TITLE, CORNERS, ROUND = 2, 1, 20, 33, 2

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

    def is_dragging() -> bool:
        return False

    def system_is_dark() -> bool:
        return False

    def colour_title(window: tk.Misc, dark: bool) -> None:
        pass

    def round_corners(window: tk.Misc) -> None:
        pass
