"""The text of a block as the model gets it, with short tags instead of styles."""

from __future__ import annotations

import re
from collections import Counter

from .geometry import centre_in
from .languages import HAN, is_han
from .lines import PRIVATE, SENTENCE
from .model import STRESSED, Block, Glyph, Line, Link, Shape, Span

ADDRESS = re.compile(r"(?:https?://|www\.)\S+|\S+@\S+\.\w+")
# A name such as SIGNED or FIFO_EN, also with small letters elsewhere in the text
NAME = re.compile(r"[A-Z][A-Z0-9_]*[A-Z0-9]")


def words_of(text: str) -> set[str]:
    """Words for deciding about hyphens. The last word of a line may be cut off."""
    words: set[str] = set()
    for line in text.splitlines():
        for word in line.split()[:-1]:
            if word.endswith("-"):  # cut off at the end of a line in the left column
                continue
            words.add(word.strip(".,;:()\"'“”‘’").lower())
            words.update(re.findall(r"[a-z]+", word.lower()))
    return words


def join_lines(lines: list[Line], vocabulary: set[str]) -> list[tuple[str, Glyph | None]]:
    """Connect lines with a space, or without one after a hyphen or inside a path."""
    pieces: list[tuple[str, Glyph | None]] = []
    for line in lines:
        if pieces:
            before = "".join(t for t, _ in pieces[-40:])
            head = re.search(r"([A-Za-z]+)[-\u2010\u00ad]$", before)
            tail = re.match(r"[a-z]+|[A-Z]+(?![a-z])", line.text)
            if head and tail and head[1][-1].islower() == tail[0].islower():
                whole = (head[1] + tail[0]).lower()
                hyphenated = f"{head[1]}-{tail[0]}".lower()
                parts = {head[1].lower(), tail[0].lower()} <= vocabulary
                if hyphenated not in vocabulary and (whole in vocabulary or not parts):
                    if head[1].islower() or head[1].isupper() or whole in vocabulary:
                        pieces.pop()
            elif not (pieces[-1][1] and pieces[-1][1].mono and before[-1] in "/_-="):
                if not before.endswith("-") and not (is_han(before[-1]) and is_han(line.text[0])):
                    pieces.append((" ", None))
        pieces += line.pieces
    return pieces


def make_markup(
    block: Block, pieces: list[tuple[str, Glyph | None]], chips: list[Shape], links: list[Link]
) -> None:
    """Turn styled text into plain text with short tags that a model can keep."""

    def look(glyph: Glyph) -> tuple:
        chip = next((c for c in chips if centre_in(glyph.bbox, c.bbox)), None)
        link = next((x for x in links if centre_in(glyph.bbox, x.bbox)), None)
        colour = str(glyph.paint.fill)
        # Parts of one link or one word on a background may be spread over two lines
        target = str(link.annotation.get("/A") or link.annotation.get("/Dest")) if link else None
        # Signs without a meaning cannot be written with another font
        original = glyph.mono or bool(re.match(f"[{PRIVATE}]", glyph.text))
        return original, glyph.bold, colour, chip is not None, target

    runs: list[tuple[tuple, list[tuple[str, Glyph | None]]]] = []
    for text, glyph in pieces:
        if not text.strip() or glyph is None:
            if runs:
                runs[-1][1].append((text, glyph))
            continue
        key = look(glyph)
        if runs and runs[-1][0] == key:
            runs[-1][1].append((text, glyph))
        else:
            runs.append((key, [(text, glyph)]))

    # The normal look is the most common one, but never bold if there is a choice
    plain = [(k, run) for k, run in runs if not k[0] and k[4] is None]
    words = [(k, run) for k, run in plain if re.search(r"\w", "".join(t for t, _ in run))]
    light = [(k, run) for k, run in words if not k[1]]
    weight: Counter = Counter()
    for key, run in light or words or plain:
        weight[key] += len(run)
    normal = weight.most_common(1)[0][0] if weight else None

    block.glyphs = [g for _, g in pieces if g]
    mixed = re.search(rf"[a-z]{{2}}|[{HAN}]", "".join(t for t, _ in pieces))
    out = []
    for key, run in runs:
        text = "".join(t for t, _ in run)
        space = " " if text.endswith(" ") else ""
        text = text.strip()
        glyphs = [g for _, g in run if g]
        ink = [g for g in glyphs if g.text.strip()]
        link = next((x for x in links if centre_in(ink[0].bbox, x.bbox)), None)
        protected = key[0] or bool(link and ADDRESS.fullmatch(text))
        if key != normal and mixed and NAME.fullmatch(text) and text.lower() not in STRESSED:
            protected = True  # bold or coloured, so it is a field or register, not a word
        span = Span(ink, text, protected, key[1], ink[0].paint, link)
        span.boxes = [c for c in chips if any(centre_in(g.bbox, c.bbox) for g in ink)]
        if key == normal or (not protected and not re.search(r"\w", text)):
            if block.base is None and key == normal:
                block.base = span
            out.append(text + space)
            continue
        name = f"{'x' if protected else 'b'}{len(block.spans) + 1}"
        block.spans[name] = span
        out.append((f"<{name}/>" if protected else f"<{name}>{text}</{name}>") + space)
    if block.base is None:
        block.base = next(iter(block.spans.values()))
    block.source = "".join(out).strip()


def without_tags(source: str) -> str:
    return re.sub(r"<[^>]*>", " ", source)


def ordinary_words(block: Block) -> list[str]:
    """Words that are not names such as RP2040, clk_sys or GPIO."""
    text = without_tags(block.source)
    english = re.findall(r"(?<![\w/.-])[A-Za-z]?[a-z]+(?![\w/]|[.-]\w)", text)
    return english + re.findall(rf"[{HAN}]{{1,2}}", text)  # most Chinese words have two letters


def has_words(text: str) -> bool:
    """Whether there is more than names and units such as USB, PIN39, mA or GPIOs."""
    word = rf"(?<![\w/])[A-Za-z][a-z]{{2,}}(?!\w)|[a-z]{{3}}|\b[A-Z]{{4,}}\b|[{HAN}]"
    return bool(re.search(word, text) or SENTENCE.search(text))


def is_sentence(block: Block) -> bool:
    """Whether a text in a table describes something, unlike a name or a short term."""
    words = ordinary_words(block)
    small = any(SENTENCE.fullmatch(w) or is_han(w[0]) for w in words)
    return not block.keep and len(words) >= 5 and small
