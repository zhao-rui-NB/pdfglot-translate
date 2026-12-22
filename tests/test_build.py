"""The packed program, given as PDFGLOT_EXE, in an environment that knows nothing of Python."""

import os
import subprocess
import sys
from pathlib import Path

import pdfplumber
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "examples"))
from drawing import save  # noqa: E402
from make_samples import make  # noqa: E402

PROGRAM = os.environ.get("PDFGLOT_EXE")


@pytest.mark.skipif(not PROGRAM, reason="PDFGLOT_EXE does not name a packed program")
def test_packed_program(tmp_path, server):
    folder = tmp_path / "資料夾 with spaces"
    folder.mkdir()
    source, target = folder / "in.pdf", folder / "out.pdf"
    save(make(28), source)  # enough pages for the export to use several processes
    windows = os.environ["SYSTEMROOT"]
    names = (
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "PROCESSOR_ARCHITECTURE",
        "LOCALAPPDATA",
        "APPDATA",
    )
    result = subprocess.run(
        [PROGRAM, "--check", source, target, server.settings.url],
        env={n: os.environ[n] for n in names if n in os.environ} | {"PATH": rf"{windows}\System32"},
        timeout=240,
    )
    log = target.with_suffix(".log").read_text(encoding="utf-8")
    assert result.returncode == 0, log
    assert "translated 28 pages, drop of files: True" in log
    with pdfplumber.open(target) as pdf:
        assert len(pdf.pages) == 28
        assert "譯" in pdf.pages[1].extract_text()
