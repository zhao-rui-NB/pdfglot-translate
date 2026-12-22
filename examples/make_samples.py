"""Make a PDF with the layouts of typical technical documents, as long as wanted.

    python examples/make_samples.py 300 long.pdf

Everything in it is invented, so it may be shared. The layouts repeat, but numbers, names and
sentences are different on every page. Otherwise a translation would be used again and again,
and the speed of a long document could not be measured. The same call always gives the same text.
"""

import argparse
from collections.abc import Callable
from pathlib import Path
from random import Random

from drawing import BLUE, LANDSCAPE, Sheet, save, width

LEFT, ROOM = 50, 495
PARTS = ("sensor", "timer", "clock generator", "voltage regulator", "serial interface", "converter")
SIGNALS = ("READY", "ENABLE", "RESET", "TRIGGER", "WAKE", "SELECT")
UNITS = (("supply voltage", "V", 1.6, 5.5), ("output current", "mA", 1, 400),
         ("clock frequency", "MHz", 1, 200), ("start-up time", "us", 2, 900))  # fmt: skip
SENTENCES = (
    "The {part} starts {n} microseconds after the supply voltage has reached {v} V.",
    "If the temperature rises above {t} degrees, the device reduces the output current to {n} mA.",
    "Connect a capacitor of at least {n} nF close to pin {p}, because long wires cause noise.",
    "The {part} stays active in sleep mode {m}, so that it can wake the processor.",
    "A higher sampling rate than {n} kHz improves the response but needs more current.",
    "After {n} failed attempts the {part} stops and waits for a new command.",
    "The default value of {n} is suitable for most applications with a {v} V supply.",
    "Use the {part} only when the internal clock runs faster than {n} kHz.",
)
RESEARCH = (
    "We compare {m} methods on {n} circuits and measure the error after each step.",
    "Our approach reduces the average delay by {t} percent without additional hardware.",
    "The results show that small models reach the same accuracy with {n} training samples.",
    "In contrast to earlier work, the {part} is calibrated only once every {n} hours.",
    "Figure {m} shows the measured noise for a load of {n} ohms.",
    "This effect disappears when the input signal is averaged over {n} periods.",
)


class Writer:
    """Invents text that depends only on the number of the page."""

    def __init__(self, number: int):
        self.number, self.random = number, Random(number)
        self.name = f"PG{1000 + number}"

    def sentence(self, choices: tuple[str, ...] = SENTENCES) -> str:
        pick = self.random
        return pick.choice(choices).format(
            part=pick.choice(PARTS), n=pick.randint(11, 989), m=pick.randint(2, 9),
            v=round(pick.uniform(1.6, 5.5), 2), t=pick.randint(20, 125), p=pick.randint(1, 64),
        )  # fmt: skip

    def text(self, count: int, choices: tuple[str, ...] = SENTENCES) -> str:
        found: list[str] = []
        for template in self.random.sample(choices, count):
            found.append(self.sentence((template,)))
        return " ".join(found)


def frame(sheet: Sheet, w: Writer) -> None:
    """The lines at the top and bottom of a page."""
    wide, high = sheet.size
    sheet.text(LEFT, high - 47, f"{w.name} Datasheet", 9, color=BLUE)
    sheet.line(LEFT, high - 54, wide - LEFT, high - 54, BLUE)
    sheet.text(LEFT, 34, f"Revision {w.number % 9 + 1}.{w.number % 7}", 8)
    sheet.text(wide - LEFT - width(str(w.number), 8), 34, str(w.number), 8)


def contents(w: Writer) -> Sheet:
    """A title and a table of contents with dots."""
    sheet = Sheet()
    sheet.box(0, 700, 595, 142, BLUE)
    sheet.sentences.append(f"{w.name} Reference Manual")
    sheet.text(LEFT, 752, f"{w.name} Reference Manual", 26, "F2", "1 1 1")
    y = sheet.heading(LEFT, 650, "Contents", 16) - 4
    page = w.number
    for chapter, title in enumerate(
        ("Getting started", "Power supply", "Clock and reset", "Serial interface",
         "Interrupts and events", "Electrical characteristics", "Package information"), 1
    ):  # fmt: skip
        words = f"{chapter}. {title}"
        page += w.random.randint(2, 30)
        end = LEFT + ROOM - width(str(page), 10)
        dots = "." * int((end - LEFT - width(words, 10) - 8) / width(".", 10))
        sheet.text(LEFT, y, f"{words} {dots}", 10)
        sheet.text(end, y, str(page), 10)
        sheet.links.append((LEFT, y - 2, LEFT + ROOM, y + 10))
        y -= 21
    return sheet


def article(w: Writer) -> Sheet:
    """Running text with styles inside a line, a list and a note."""
    sheet = Sheet()
    frame(sheet, w)
    y = sheet.heading(LEFT, 750, f"{w.number}. Using the {w.random.choice(PARTS)}", 18)
    y = sheet.paragraph(LEFT, y, ROOM, w.text(3))
    y = sheet.paragraph(
        LEFT, y, ROOM,
        f"Call `init_{w.number}()` before you use the device. The **{w.random.choice(SIGNALS)}** "
        f"signal shows when it is ready, see [chapter {w.number + 1}] for details. {w.sentence()}",
    )  # fmt: skip
    y = sheet.paragraph(
        LEFT, y, ROOM,
        f"Set `MODE_{w.number}` to `0x{w.random.randint(16, 255):02x}` and then read "
        f"`STATUS_{w.number}` until the value changes. {w.sentence()}",
    )  # fmt: skip
    y = sheet.heading(LEFT, y - 8, f"{w.number}.1 Before you start", 12)
    for _ in range(4):
        y = sheet.bullet(LEFT + 8, y, ROOM - 8, w.sentence())
    note, top = w.text(2), y - 4
    sheet.box(LEFT, top - 52, 3, 60, BLUE)
    y = sheet.heading(LEFT + 14, top - 2, "Note", 10)
    y = min(sheet.paragraph(LEFT + 14, y + 4, ROOM - 24, note), top - 70)
    y = sheet.heading(LEFT, y - 8, f"{w.number}.2 Operation", 12)
    for _ in range(3):
        y = sheet.paragraph(LEFT, y, ROOM, w.text(3))
    return sheet


def paper(w: Writer) -> Sheet:
    """Two columns, with letters placed in small groups as typesetting programs do."""
    sheet = Sheet()
    y = sheet.heading(70, 770, f"Fast Calibration of a {w.random.choice(PARTS).title()}", 18)
    sheet.text(70, y, f"A. Example, B. Sample   Vol. {w.number}", 9)
    y = sheet.heading(70, y - 26, "Abstract", 11)
    bottom = sheet.paragraph(70, y, 455, w.text(3, RESEARCH), 9, pieces=True) - 14
    for column, titles in enumerate((("Introduction", "Method"), ("Results", "Conclusion"))):
        x, y = 50 + column * 255, bottom
        for row, title in enumerate(titles):
            y = sheet.heading(x, y, f"{2 * column + row + 1} {title}", 11)
            for _ in range(2):
                y = sheet.paragraph(x, y, 240, w.text(3, RESEARCH), 9, pieces=True)
            if not row:
                formula = f"E = {w.random.randint(2, 99)} x + {w.number}"
                sheet.keep(x + 80, y - 6, formula, 10)
                y -= 34
    return sheet


def registers(w: Writer) -> Sheet:
    """A table with names, numbers and long sentences in its cells."""
    sheet = Sheet()
    frame(sheet, w)
    y = sheet.heading(LEFT, 750, f"{w.number}.3 Control register", 14)
    y = sheet.paragraph(LEFT, y, ROOM, f"Offset: 0x{w.number * 4:04x}", 9)
    rows: list[tuple[str, ...]] = [("Bits", "Name", "Description", "Type", "Reset")]
    high = 31
    for name in w.random.sample(SIGNALS, 6):
        low = high - w.random.randint(0, 5)
        words = w.text(w.random.randint(1, 2))
        bits = str(high) if low == high else f"{high}:{low}"
        kind = w.random.choice(("RW", "RO", "WO"))
        rows.append((bits, name, words, kind, f"0x{w.random.randint(0, 255):02x}"))
        high = low - 1
    sheet.table(LEFT, y, (45, 70, 290, 40, 50), rows)
    return sheet


def program(w: Writer) -> Sheet:
    """Source code between paragraphs. None of it may change, not even the comments."""
    sheet = Sheet()
    frame(sheet, w)
    y = sheet.heading(LEFT, 750, f"{w.number}.4 Example program", 14)
    for part in range(2):
        y = sheet.paragraph(LEFT, y, ROOM, w.text(2)) - 6
        address, wait = w.random.randint(16, 250), w.random.randint(11, 989)
        y = sheet.code(
            LEFT, y, ROOM,
            [
                f"#define DEVICE_{part} 0x{address:02x}",
                f"int start_{w.number}_{part}(void) {{",
                f"    write_register(DEVICE_{part}, {wait});  // start",
                f"    sleep_ms({wait});",
                f"    return read_register(DEVICE_{part});",
                "}",
            ],
        )  # fmt: skip
    return sheet


def figure(w: Writer) -> Sheet:
    """A drawing with labels, its caption, and a table of numbers."""
    sheet = Sheet()
    frame(sheet, w)
    y = sheet.heading(LEFT, 750, f"{w.number}.5 Structure", 14)
    y = sheet.paragraph(LEFT, y, ROOM, w.text(2))
    for i, name in enumerate(
        w.random.sample(("Sensor", "Filter", "Memory", "Control", "Output"), 4)
    ):
        x = 70 + 120 * i
        sheet.box(x, y - 44, 80, 34)
        sheet.text(x + 40 - width(name, 9.5) / 2, y - 30, name)
        sheet.sentences.append(name)
        if i < 3:
            sheet.arrow(x + 80, x + 120, y - 27)
    caption = f"Figure {w.number}. Signal path of the {w.name} from the input to the output"
    y = sheet.paragraph(LEFT, y - 64, ROOM, caption, 9) - 10
    y = sheet.heading(LEFT, y, f"{w.number}.6 Electrical characteristics", 14)
    rows: list[tuple[str, ...]] = [("Symbol", "Parameter", "Min", "Typ", "Max", "Unit")]
    for i, (name, unit, low, high) in enumerate(UNITS):
        values = sorted(round(w.random.uniform(low, high), 2) for _ in range(3))
        rows.append((f"X{i}{w.number}", name.capitalize(), *map(str, values), unit))
    y = sheet.table(LEFT, y, (70, 185, 60, 60, 60, 60), rows)
    # The names of parameters are short terms, which may be translated or stay
    sheet.fixed = [words for words in sheet.fixed if words not in {row[1] for row in rows}]
    sheet.paragraph(LEFT, y, ROOM, w.text(2))
    return sheet


def wide_table(w: Writer) -> Sheet:
    """A lying page. Every second one is an upright page that is only shown turned."""
    sheet = Sheet(LANDSCAPE, turned=w.number // len(LAYOUTS) % 2 == 1)
    frame(sheet, w)
    y = sheet.heading(LEFT, 503, f"{w.number}.7 Pin functions", 14)
    rows: list[tuple[str, ...]] = [("Pin", "Signal", "Function", "Level", "Remark")]
    for pin in range(1, 7):
        name = f"{w.random.choice(SIGNALS)}_{pin}"
        level = f"{w.random.uniform(1.6, 5.5):.1f} V"
        rows.append((str(pin), name, w.sentence(), level, w.sentence()))
    sheet.table(LEFT, y, (35, 85, 290, 50, 280), rows)
    return sheet


LAYOUTS: tuple[Callable[[Writer], Sheet], ...] = (
    contents, article, paper, registers, program, figure, wide_table,
)  # fmt: skip


def make(count: int) -> list[Sheet]:
    return [LAYOUTS[i % len(LAYOUTS)](Writer(i + 1)) for i in range(count)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("pages", type=int, nargs="?", default=len(LAYOUTS))
    parser.add_argument("output", type=Path, nargs="?", default=Path("samples.pdf"))
    options = parser.parse_args()
    save(make(options.pages), options.output)
