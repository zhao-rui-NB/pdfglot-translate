"""What the signs in the formula fonts of TeX mean, and how high they are.

Papers often only have the code of such a sign. Read as text, a root is then a "p" and the bars
of a norm are a "k". The fonts also give one height for all their signs, although the large ones
hang down from the line. The codes are the same in every document made with TeX.
"""

from __future__ import annotations

import re

ROOT = "√"
NOT = "\u0338"  # a stroke through the next sign
EXTENSION = re.compile(r"cmex|lmex|mtex|lmmathextension", re.I)  # large signs, brackets, accents
SYMBOLS = re.compile(r"cmsy|cmbsy|lmsy|mtsy|lmmathsymbols", re.I)
MORE = re.compile(r"msam", re.I)

_LARGE = {  # sign: codes, each with the depth of the sign below its origin, in letter sizes
    "(": {0x00: 1.2, 0x10: 1.8, 0x12: 2.4, 0x20: 3.0},
    ")": {0x01: 1.2, 0x11: 1.8, 0x13: 2.4, 0x21: 3.0},
    "[": {0x02: 1.2, 0x14: 2.4, 0x22: 3.0, 0x68: 1.8},
    "]": {0x03: 1.2, 0x15: 2.4, 0x23: 3.0, 0x69: 1.8},
    "⌊": {0x04: 1.2, 0x16: 2.4, 0x24: 3.0, 0x6A: 1.8},
    "⌋": {0x05: 1.2, 0x17: 2.4, 0x25: 3.0, 0x6B: 1.8},
    "⌈": {0x06: 1.2, 0x18: 2.4, 0x26: 3.0, 0x6C: 1.8},
    "⌉": {0x07: 1.2, 0x19: 2.4, 0x27: 3.0, 0x6D: 1.8},
    "{": {0x08: 1.2, 0x1A: 2.4, 0x28: 3.0, 0x6E: 1.8},
    "}": {0x09: 1.2, 0x1B: 2.4, 0x29: 3.0, 0x6F: 1.8},
    "|": {0x0C: 0.6},
    "‖": {0x0D: 0.6},
    "∑": {0x50: 1.0, 0x58: 1.4},
    "∏": {0x51: 1.0, 0x59: 1.4},
    "∫": {0x52: 1.1, 0x5A: 2.2},
    ROOT: {0x70: 1.2, 0x71: 1.8, 0x72: 2.4, 0x73: 3.0, 0x74: 1.8},
}
LARGE = {code: (sign, depth) for sign, codes in _LARGE.items() for code, depth in codes.items()}
ACCENTS = dict.fromkeys((0x62, 0x63, 0x64), "ˆ") | dict.fromkeys((0x65, 0x66, 0x67), "˜")
SMALL = {
    0x00: "−", 0x01: "·", 0x02: "×", 0x03: "∗", 0x04: "÷", 0x06: "±", 0x07: "∓", 0x08: "⊕",
    0x0A: "⊗", 0x0C: "⊙", 0x0E: "∘", 0x0F: "•", 0x11: "≡", 0x12: "⊆", 0x14: "≤", 0x15: "≥",
    0x18: "∼", 0x19: "≈", 0x1A: "⊂", 0x1C: "≪", 0x1D: "≫", 0x20: "←", 0x21: "→", 0x24: "↔",
    0x27: "≃", 0x28: "⇐", 0x29: "⇒", 0x2C: "⇔", 0x2F: "∝", 0x30: "′", 0x31: "∞", 0x32: "∈",
    0x36: NOT, 0x38: "∀", 0x39: "∃", 0x3A: "¬", 0x3B: "∅", 0x5B: "∪", 0x5C: "∩", 0x5E: "∧",
    0x5F: "∨", 0x62: "⌊", 0x63: "⌋", 0x64: "⌈", 0x65: "⌉", 0x66: "{", 0x67: "}", 0x68: "⟨",
    0x69: "⟩", 0x6A: "|", 0x6B: "‖", 0x6E: "\\", 0x70: ROOT, 0x72: "∇",
}  # fmt: skip
OTHERS = {0x2C: "≜", 0x2E: "≲", 0x2F: "⪅", 0x26: "≳", 0x36: "⩽", 0x3E: "⩾"}


def read_sign(font_name: str, code: bytes, text: str) -> tuple[str, float, float] | None:
    """The sign, and how far it reaches above and below its origin, in letter sizes.

    None for every other font.
    """
    if len(code) != 1:
        return None
    number = code[0]
    unknown = re.fullmatch(r"[\w\s\x00-\x2f\ufffd]|\(cid:\d+\)", text, re.ASCII)
    if EXTENSION.search(font_name):
        if number in ACCENTS:
            return ACCENTS[number], 0.75, -0.5
        sign, depth = LARGE.get(number, (text, 0.6))
        return sign, 0.05, depth
    if SYMBOLS.search(font_name):
        sign = SMALL.get(number, text) if unknown else text
        return (sign, 0.05, 0.95) if number == 0x70 else (sign, 0.75, 0.25)
    if MORE.search(font_name) and unknown and number in OTHERS:
        return OTHERS[number], 0.75, 0.25
    return None
