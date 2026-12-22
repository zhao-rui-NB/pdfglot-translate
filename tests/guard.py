"""Makes sure that tests with a window end, whatever goes wrong.

Two things work together. A second program watches the clock and ends the test when its time is
over, which also works when the test itself is frozen. And Windows ends every process that the
test has started as soon as the test is gone. Nothing else is ever touched.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

WATCH = """
import os, queue, signal, sys, threading
orders = queue.SimpleQueue()
def listen():
    for line in sys.stdin:
        orders.put(float(line))
    orders.put(None)
threading.Thread(target=listen, daemon=True).start()
limit = 0
while True:
    try:
        limit = orders.get(timeout=limit or None)
    except queue.Empty:
        print("a test with a window was ended after its time limit", file=sys.stderr, flush=True)
        os.kill(int(sys.argv[1]), signal.SIGTERM)
        break
    if limit is None:
        break
"""


class Guard:
    def __init__(self) -> None:

        self.watcher = subprocess.Popen(
            [sys.executable, "-c", WATCH, str(os.getpid())], stdin=subprocess.PIPE, text=True
        )
        if sys.platform == "win32":
            self.job = _end_children_with_me()

    def allow(self, seconds: float) -> None:
        """The time from now on. 0: no limit until the next call."""
        self.watcher.stdin.write(f"{seconds}\n")
        self.watcher.stdin.flush()


def is_alive(process: int) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(process, 0)
        except ProcessLookupError:
            return False
        return True
    synchronize, running = 0x100000, 0x102
    handle = _kernel.OpenProcess(synchronize, False, process)
    if not handle:
        return False
    try:
        return _kernel.WaitForSingleObject(handle, 0) == running
    finally:
        _kernel.CloseHandle(handle)


def wait_until_gone(processes: list[int], seconds: float) -> list[int]:
    """Those that are still there after the time."""
    end = time.monotonic() + seconds
    while (left := [p for p in processes if is_alive(p)]) and time.monotonic() < end:
        time.sleep(0.05)
    return left


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _kernel.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]  # fmt: skip
    _kernel.OpenProcess.restype = wintypes.HANDLE
    _kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    class _Limits(ctypes.Structure):
        """JOBOBJECT_EXTENDED_LIMIT_INFORMATION, of which only the flags are used."""

        _fields_ = [
            ("times", ctypes.c_int64 * 2),
            ("flags", wintypes.DWORD),
            ("sizes", ctypes.c_size_t * 2),
            ("active", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("classes", wintypes.DWORD * 2),
            ("counters", ctypes.c_uint64 * 6),
            ("memory", ctypes.c_size_t * 4),
        ]

    def _end_children_with_me() -> int:
        """A job that Windows ends together with its last handle, which is ours."""
        extended_limits, kill_on_close = 9, 0x2000
        job = _kernel.CreateJobObjectW(None, None)
        limits = _Limits(flags=kill_on_close)
        for done in (
            _kernel.SetInformationJobObject(
                job, extended_limits, ctypes.byref(limits), ctypes.sizeof(limits)
            ),
            _kernel.AssignProcessToJobObject(job, _kernel.GetCurrentProcess()),
        ):
            if not done:
                raise ctypes.WinError(ctypes.get_last_error())
        return job
