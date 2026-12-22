"""Tests with a window must clean up after themselves, however they fail."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from guard import wait_until_gone

pytest.importorskip("pdfglot_desktop", reason="the desktop app is not installed")
if sys.platform != "win32":
    pytest.skip("the app is made for Windows", allow_module_level=True)
if not os.environ.get("CI"):  # GitHub sets it
    pytest.skip("opens windows that freeze on purpose, set CI=1 to run it", allow_module_level=True)

START = """
import time
import pytest
from pdfglot_desktop import tab
from pdfglot_desktop.app import App

old = tab.Tab.start_core
def start_core(self):
    old(self)
    with open("processes.txt", "a") as file:
        file.write(f"{self.process.pid}\\n")
tab.Tab.start_core = start_core
"""
BREAK = "def build(self): raise RuntimeError('on purpose')\nApp.build = build\n"
FAILURES = {
    "at the start": BREAK + "def test_one(app): pass\ndef test_two(app): pass",
    "in the middle": "def test_one(app): app.root.update(); raise RuntimeError('on purpose')",
    "in a callback": (
        "def test_one(app):\n"
        "    app.root.after(1, lambda: 1 / 0)\n"
        "    for _ in range(20): app.root.update(); time.sleep(0.01)"
    ),
    "frozen": (
        "def test_one(app):\n"
        "    app.root.title('PDFGlot 測試，故意卡住，會自己關閉')\n"
        "    app.root.update()\n"
        "    time.sleep(600)"
    ),
    "frozen core": (
        "def test_one(app):\n"
        "    app.root.update()\n"
        "    app.tab.process.join = lambda *_: time.sleep(600)"
    ),
}


@pytest.mark.parametrize("name", FAILURES)
def test_nothing_is_left_after_a_failure(tmp_path, name):
    (tmp_path / "test_bad.py").write_text(START + FAILURES[name], encoding="utf-8")
    here = str(Path(__file__).parent)
    start = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "conftest", "test_bad.py"],
        cwd=tmp_path, env={**os.environ, "PYTHONPATH": here, "PDFGLOT_TEST_LIMIT": "8"},
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )  # fmt: skip
    assert result.returncode != 0, result.stdout
    assert time.monotonic() - start < 30
    processes = [int(line) for line in (tmp_path / "processes.txt").read_text().split()]
    assert len(processes) == 1, "after a failed start no other window may open"
    assert not wait_until_gone(processes, 5)
