"""The flow charts for readers must follow the rules in the code."""

import re
from hashlib import sha256
from pathlib import Path

from pdfglot.model import Keep

ROOT = Path(__file__).parents[1]
SOURCE = ROOT / "src" / "pdfglot"
# What the charts show
RULES = (
    "analyze.py",
    "answers.py",
    "columns.py",
    "contents.py",
    "formulas.py",
    "lines.py",
    "markup.py",
    "translate.py",
)
CHARTS = (ROOT / "docs" / "flow.zh-TW.md").read_text(encoding="utf-8")


def fingerprint() -> str:
    """Changes with the code of the rules, but not with comments and empty lines."""
    lines = [
        line.rstrip()
        for name in RULES
        for line in (SOURCE / name).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    return sha256("\n".join(lines).encode()).hexdigest()[:16]


def test_somebody_has_looked_at_the_charts():
    noted = re.search(r"<!-- rules: (\w+) -->", CHARTS)[1]
    assert noted == fingerprint(), (
        "The rules have changed. Read docs/flow.zh-TW.md, correct what is no longer true, "
        f"and then write <!-- rules: {fingerprint()} --> at its end."
    )


def test_every_reason_is_explained():
    rows = set(re.findall(r"^\| ([^|]+?) \|", CHARTS, re.M))
    assert {str(reason) for reason in Keep} <= rows
    code = "".join((SOURCE / f"{name}.py").read_text(encoding="utf-8") for name in
                   ("answers", "translate", "document"))  # fmt: skip
    for row in rows:
        if row.startswith(("譯文", "只翻", "模型", "字型")):
            assert re.sub("簡體字| …", "", row) in code, row


def test_named_functions_exist():
    named = re.findall(r"`(\w+\.py)` 的 ((?:`\w+`、?)+)", CHARTS)
    assert len(named) > 15
    for file, functions in named:
        text = (SOURCE / file).read_text(encoding="utf-8")
        for function in re.findall(r"\w+", functions):
            assert re.search(rf"^ *(?:def|class) {function}\b", text, re.M), (file, function)
