"""Make demo.pdf, a page of an invented datasheet that may be shared freely."""

from pathlib import Path

import pikepdf
from pikepdf import Dictionary, Name

FONTS = {"F1": "Helvetica", "F2": "Helvetica-Bold", "F3": "Courier"}
BLUE, GREY, BLACK = "0.1 0.35 0.65", "0.93 0.94 0.96", "0 0 0"
out: list[str] = []


def text(x: float, y: float, words: str, size: float = 9.5, font: str = "F1", color=BLACK) -> None:
    words = words.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
    out.append(f"BT {color} rg /{font} {size} Tf {x} {y} Td ({words}) Tj ET")


def label(x: float, y: float, name: str, words: str) -> None:
    """A bold name followed by normal text."""
    escaped = words.replace("(", r"\(").replace(")", r"\)")
    out.append(f"BT 0 0 0 rg /F2 9 Tf {x} {y} Td ({name}) Tj /F1 9 Tf (: {escaped}) Tj ET")


def box(x: float, y: float, w: float, h: float, fill: str | None = None) -> None:
    out.append(f"{fill} rg {x} {y} {w} {h} re f" if fill else f"0.6 w {x} {y} {w} {h} re S")


def line(x0: float, y0: float, x1: float, y1: float) -> None:
    out.append(f"0.6 w {x0} {y0} m {x1} {y1} l S")


text(50, 795, "PG1000 Datasheet", 9, color=BLUE)
out.append("0.1 0.35 0.65 RG")
line(50, 788, 545, 788)
out.append("0 0 0 RG")

text(50, 752, "PG1000 Temperature Sensor", 20, "F2")
text(50, 722, "1. Overview", 14, "F2")
for i, words in enumerate(
    (
        "The PG1000 is a digital temperature sensor with an I2C interface. It measures from -40 to",
        "125 degrees and needs only one external capacitor. The device sleeps between two",
        "measurements, so that a small battery can power it for several years.",
    )
):
    text(50, 702 - 13 * i, words)
for i, words in enumerate(
    (
        "Supply voltage from 1.8 V to 3.6 V",
        "Average current of 2 uA at one measurement per second",
        "Interrupt output when the temperature leaves the selected range",
    )
):
    text(58, 654 - 15 * i, "\x95", 9.5)
    text(70, 654 - 15 * i, words)

text(50, 596, "2. Block diagram", 14, "F2")
for x, name in ((70, "Sensor"), (190, "ADC"), (310, "Registers"), (430, "I2C")):
    box(x, 540, 80, 34)
    text(x + 40 - 2.4 * len(name), 554, name)
for x in (150, 270, 390):
    line(x, 557, x + 40, 557)
    out.append(f"0 0 0 rg {x + 40} 557 m {x + 34} 560 l {x + 34} 554 l f")
text(50, 522, "Figure 1. Signal path from the sensor to the interface", 9)

text(50, 490, "3. Control register", 14, "F2")
text(50, 471, "Write this register once after power-up. The new settings are used from the next")
text(50, 458, "measurement on.")

columns = (50, 95, 435, 485, 545)
rows = (444, 426, 396, 366, 348)
box(50, 426, 495, 18, GREY)
for y in rows:
    line(50, y, 545, y)
for x in columns:
    line(x, 348, x, 444)
for x, name in zip(columns, ("Bits", "Description", "Type", "Reset"), strict=False):
    text(x + 5, 432, name, 9, "F2")
cells = (
    (414, "7", "SIGNED", "If this bit is set, the temperature is stored as a signed value.", "0x0"),
    (384, "6:4", "RATE", "Selects how many measurements the device makes per second.", "0x1"),
)
for y, bits, name, words, reset in cells:
    text(55, y, bits, 9)
    label(100, y, name, words)
    text(440, y, "RW", 9)
    text(490, y, reset, 9)
text(100, 403, "Otherwise negative temperatures are read as 0.", 9)
text(100, 373, "A higher rate needs more current.", 9)
text(55, 354, "3:0", 9)
text(100, 354, "Reserved", 9)
text(440, 354, "-", 9)
text(490, 354, "-", 9)

text(50, 316, "4. Example", 14, "F2")
text(50, 297, "The following code starts the sensor and reads the temperature:")
box(50, 222, 495, 62, GREY)
for i, words in enumerate(
    (
        "i2c_write(PG1000_ADDR, CTRL, 0x90);",
        "sleep_ms(100);",
        "int t = i2c_read(PG1000_ADDR, TEMP);",
    )
):
    text(60, 266 - 15 * i, words, 9, "F3")
text(
    50,
    200,
    "Do not read the register while a measurement is running, because the result may be wrong.",
)

text(50, 40, "Invented device for demonstration", 8)
text(535, 40, "1", 8)

pdf = pikepdf.new()
page = pdf.add_blank_page(page_size=(595, 842))
page.Contents = pdf.make_stream("\n".join(out).encode("latin-1"))
page.Resources = Dictionary(
    Font=Dictionary(
        {
            f"/{key}": Dictionary(
                Type=Name.Font,
                Subtype=Name.Type1,
                BaseFont=Name(f"/{name}"),
                Encoding=Name.WinAnsiEncoding,
            )
            for key, name in FONTS.items()
        }
    )
)
pdf.save(Path(__file__).with_name("demo.pdf"))
