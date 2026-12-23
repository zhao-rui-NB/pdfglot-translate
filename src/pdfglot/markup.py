"""The text of a block as the model gets it, with short tags instead of styles."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from unicodedata import combining

from .font import can_draw
from .geometry import centre_in
from .languages import HAN, has_han
from .lines import ADDRESS, PRIVATE, SENTENCE, is_lowered, is_raised, is_under
from .model import SECTIONS, STRESSED, Block, Glyph, Line, Link, Shape, Span

# A name such as SIGNED or FIFO_EN, also with small letters elsewhere in the text
NAME = re.compile(r"[A-Z][A-Z0-9_]*[A-Z0-9]")

# A name with its sign, such as "Raspberry Pi®" or "Cortex®-M0+"
SIGNED = r"(?:[A-Z][\w.&+-]* )?[\w.&+/-]*\w ?[®™℠](?:[-‑–][\w+.]*\w\+?)?"
SIGNED_NAMES = re.compile(rf"{SIGNED}(?: {SIGNED})*")
NOT_A_NAME = re.compile(
    r"(?:\w+ing|all|each|every|see|use|both|other|some|any|new|only|most|your|our|its|no) ", re.I
)
UNREADABLE = re.compile(r"\(cid:\d+\)|[\ufffd\x00-\x08\x0e-\x1f]")
# How a command is written, such as "git clone <address>"
PROGRAM = re.compile(  # lines of an algorithm that have only the words of its language
    r"(?:\d+:\s*)?(?:end (?:if|for|while|loop|procedure|function|switch|case)"
    r"|(?:procedure|function) [\w-]+ ?\([^)]*\))"
)
PLACEHOLDER = re.compile(r"<[a-z][\w ]{0,30}>")
FUNCTIONS = r"(?:abs|arg|min|max|log|ln|exp|sin|cos|tan|sqrt|mod|div|round|floor|ceil|int)"
QUANTITY = r"(?!Pin\b|Tin\b)[VIPRCTLQft](?:in|out|on|off|max|min|typ|ref|bat|set|sat|th|load)"
COPYRIGHT = re.compile(r"\W*(?:©|\(c\)|copyright\b.*?(?:©|\(c\)|\b(?:19|20)\d\d\b))", re.I)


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
                if not before.endswith("-"):
                    pieces.append((" ", None))
        pieces += line.pieces
    return pieces


def signed_names(text: str) -> list[tuple[int, int]]:
    """Where names with a trademark sign start and end."""
    found = []
    for match in SIGNED_NAMES.finditer(text):
        start, first = match.start(), match[0].split(" ")[0]
        if " " in match[0] and (NOT_A_NAME.match(match[0]) or SENTENCE.fullmatch(first)):
            start += len(first) + 1
        found.append((start, match.end()))
    return found


def is_notice(text: str) -> bool:
    """Whether it is only a short line about rights, or only a name with its sign."""
    if COPYRIGHT.match(text):
        return len(text.split()) <= 15
    names = signed_names(text)
    for start, end in reversed(names):
        text = text[:start] + text[end:]
    return bool(names) and not has_words(text)


def without_names(text: str, pieces: list[tuple[str, Glyph | None]]) -> str:
    """The text without names with a subscript, and without divisions as in "(2 V/div)"."""
    for match in reversed(find_names(lowered_names(pieces), text)):
        text = text[: match.start()] + " " + text[match.end() :]
    return re.sub(r"/ ?[Dd]iv\b", " ", text)


def fixed_parts(pieces: list[tuple[str, Glyph | None]]) -> dict[int, int]:
    """Pieces that look right only as they are, each with the number of its part.

    These are names with a trademark sign, signs that the fonts for the translation do not have,
    words with an unreadable letter, and superscripts together with what they belong to:
    I²C, 10⁻⁶ or mm². After an ordinary word they are notes, and the word is translated.
    """
    text, owner = "", []
    for index, (part, _) in enumerate(pieces):
        text += part
        owner += [index] * len(part)
    ranges = signed_names(text)
    for index, (part, _) in enumerate(pieces):
        if UNREADABLE.search(part) or (part and combining(part[0])):
            start = owner.index(index)
            end = start + len(part)
            before = re.search(r"\w*$", text[:start])[0]
            after = re.match(rf"(?:[\w\u0300-\u036f]|{UNREADABLE.pattern})*", text[end:])[0]
            ranges.append((start - len(before), end + len(after)))
        elif part.strip() and not can_draw(part):
            start = owner.index(index)
            end = start + len(part)
            while end < len(text) and text[end].strip() and is_lowered(pieces[owner[end]][1]):
                end += 1  # its index
            ranges.append((start, end))
    for word in re.finditer(r"\S+", text):
        spots = range(*word.span())
        raised = [i for i in spots if (g := pieces[owner[i]][1]) and is_raised(g)]
        letters = "".join(text[i] for i in raised)
        if not re.search(r"\w", letters) or letters.lower() in ("st", "nd", "rd", "th"):
            continue
        first, last = raised[0], raised[-1] + 1
        before = text[word.start() : first].lstrip("([{\"'“‘")
        note = not re.fullmatch(r"\w", letters[0]) or not re.search(r"\w$", before)
        if not note and not re.fullmatch(r"[A-Za-z]?[a-z]{3,}", before) and not has_han(before):
            first -= len(before)
            last += len(re.match(r"(?:[\w-]*\w)?", text[last : word.end()])[0])
            for left, right in ("()", "[]", "{}"):
                part = text[first:last]
                if part.count(left) > part.count(right) and text[last : last + 1] == right:
                    last += 1  # as in GF(2⁸)
        ranges.append((first, last))
    found: dict[int, int] = {}
    for number, (start, end) in enumerate(ranges):
        for i in range(start, end):
            found.setdefault(owner[i], number)
    return found


def lowered_names(pieces: list[tuple[str, Glyph | None]]) -> dict[str, list[list[Glyph]]]:
    """Names with a subscript, such as V with a small DD, and their letters, each time.

    The model gets them as plain text. They are put back where the translation has the name.
    """
    found: dict[str, list[list[Glyph]]] = {}
    text, glyphs = "", []
    before: tuple[str, list[Glyph]] = "", []  # a name that ends where this one starts
    for part, glyph in [*pieces, (" ", None)]:
        if glyph is None or glyph.stack or is_raised(glyph):  # a stack stays in one piece anyway
            inside = False
        elif glyphs and (is_lowered(glyph) or _is_small_capital(glyph, part, glyphs[0])):
            inside = True
        elif any(is_lowered(g) or g.size < 0.8 * glyphs[0].size for g in glyphs):
            inside = bool(re.fullmatch(r"[A-Z0-9_]", part))  # as in VCC_SPI, with a small CC
        else:
            inside = bool(re.fullmatch(r"\w", part)) and not is_lowered(glyph)
        if inside:
            text, glyphs = text + part, [*glyphs, glyph]
            continue
        first = glyphs[0] if glyphs else None
        if any(is_lowered(g) or g.size < 0.8 * first.size for g in glyphs):
            if before[0]:  # a product of two
                found[before[0]].remove(before[1])
                text, glyphs = before[0] + text, before[1] + glyphs
            found.setdefault(text, []).append(glyphs)
            before = text, glyphs
        else:
            before = "", []
        text, glyphs = "", []
        if glyph and re.fullmatch(r"\w", part) and not (glyph.stack or is_raised(glyph)):
            if not is_lowered(glyph):
                text, glyphs = part, [glyph]
                continue
        before = "", []
    return {name: places for name, places in found.items() if places}


def _is_small_capital(glyph: Glyph, text: str, first: Glyph) -> bool:
    """Some programs write the index of a name in small capitals, on the line of the name."""
    return glyph.size < 0.8 * first.size and bool(re.fullmatch(r"[A-Z0-9]", text))


def find_names(names: Iterable[str], text: str) -> list[re.Match]:
    longest_first = sorted(names, key=len, reverse=True)
    choice = "|".join(re.escape(name) for name in longest_first)
    return list(re.finditer(rf"(?<![A-Za-z0-9_])(?:{choice})(?![A-Za-z0-9_])", text))


def is_formula(text: str) -> bool:
    """Whether it only calculates or compares: names, numbers and operators, but no words."""
    if re.search("[∑∏∫]", text) and len(re.findall(r"[A-Za-z]{3,}", text)) < 3:
        return True
    if re.fullmatch(r"\w+(?: ?[·⋅] ?\w+)+", text):
        return True  # only names multiplied with each other
    if not re.search(r"[=≤≥≈<>]", text) or re.search(r"[A-Z]{4,} [A-Z]{4,}", text):
        return False
    rest = re.sub(rf"\b(?:{FUNCTIONS}|{QUANTITY})\b|\w*[\d_]\w*", " ", text)
    # Names that touch an operator, and the words between a formula and its condition
    rest = re.sub(r"\w+(?=[(*∗+])|(?<=[*∗+])\w+|^where\b|\b(?:for|if|and)\b", " ", rest)
    words = re.findall(r"[a-z]{3,}|[A-Z][a-z]{3,}", " ".join(re.findall(r"[A-Za-z]+", rest)))
    calculates = re.search(r"[*∗×/+−≤≥≈]|\d ?- ?\d|\) ?- ?|- ?\(|= ?\w+\(|\barg m", text)
    several = len(re.findall(r"\w = ", text)) >= 2  # such as "A = 1, B = 2"
    if several and len(words) <= 1 and not re.search(r"[a-z]{3}:", text):
        return not SENTENCE.search(text)
    return bool(calculates) and len(words) <= (1 if re.match(r"[A-Z][a-z]+ =", text) else 0)


def is_syntax(text: str) -> bool:
    """Whether it shows how to write a command, with names in the place of its values."""
    if PROGRAM.fullmatch(text):
        return True
    rest = PLACEHOLDER.sub(" ", text)
    short = len(re.findall(r"[A-Za-z]{2,}", rest)) <= 4
    return rest != text and short and not SENTENCE.search(rest) and not re.search(r"[:.] ", rest)


def make_markup(
    block: Block,
    pieces: list[tuple[str, Glyph | None]],
    chips: list[Shape],
    underlines: list[Shape],
    links: list[Link],
) -> None:
    """Turn styled text into plain text with short tags that a model can keep."""

    fixed = fixed_parts(pieces)
    names = lowered_names(pieces)
    first_letters = {id(g): name[0] for places in names.values() for name in places for g in name}
    drawn = [
        [b for b in underlines if glyph and not glyph.stack and text.strip() and is_under(b, glyph)]
        for text, glyph in pieces
    ]
    stacks = dict.fromkeys(glyph.stack for _, glyph in pieces if glyph and glyph.stack)
    in_stacks = [shape for stack in stacks for shape in stack.shapes]
    block.bars = list(dict.fromkeys([*(bar for bars in drawn for bar in bars), *in_stacks]))

    def look(index: int, text: str, glyph: Glyph) -> tuple:
        if glyph.stack:
            return True, False, "", False, None, False, id(glyph.stack)
        if index in fixed:
            return (
                True,
                False,
                "",
                False,
                None,
                False,
                fixed[index],
            )  # in one piece, whatever its styles
        glyph = first_letters.get(id(glyph), glyph)  # an index has the look of its name
        chip = next((c for c in chips if centre_in(glyph.bbox, c.bbox)), None)
        link = next((x for x in links if centre_in(glyph.bbox, x.bbox)), None)
        colour = str(glyph.paint.fill)
        # Parts of one link or one word on a background may be spread over two lines
        target = str(link.annotation.get("/A") or link.annotation.get("/Dest")) if link else None
        # Signs without a meaning cannot be written with another font
        original = glyph.mono or bool(re.match(f"[{PRIVATE}]", text))
        return original, glyph.bold, colour, chip is not None, target, bool(drawn[index]), None

    runs: list[tuple[tuple, list[tuple[str, Glyph | None]]]] = []
    for index, (text, glyph) in enumerate(pieces):
        if not text.strip() or glyph is None:
            if runs:
                runs[-1][1].append((text, glyph))
            continue
        key = look(index, text, glyph)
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
    first = None
    for key, run in runs:
        text = "".join(t for t, _ in run)
        space = " " if text.endswith(" ") else ""
        text = text.strip()
        glyphs = [g for _, g in run if g]
        ink = [g for g in glyphs if g.text.strip()]
        link = next((x for x in links if centre_in(ink[0].bbox, x.bbox)), None)
        protected = key[0] or bool(link and ADDRESS.fullmatch(text))
        if key != normal and re.fullmatch(r"[\d\W]+", text) and re.search(r"\d", text):
            protected = True  # a number needs no words, and models lose such tags easily
        if key != normal and mixed and NAME.fullmatch(text) and text.lower() not in STRESSED:
            protected = True  # bold or coloured, so it is a field or register, not a word
        span = Span(ink, text, protected, key[1], ink[0].paint, link)
        span.stack = ink[0].stack
        if not span.stack:
            under = (b for b in block.bars if b not in in_stacks and is_under(b, ink[0]))
            span.underline = next(under, None)
        span.boxes = [c for c in chips if any(centre_in(g.bbox, c.bbox) for g in ink)]
        first = first or span
        if key == normal or (not protected and not re.search(r"\w", text)):
            if block.base is None and key == normal:
                block.base = span
            out.append(text + space)
            continue
        name = f"{'x' if protected else 'b'}{len(block.spans) + 1}"
        block.spans[name] = span
        out.append((f"<{name}/>" if protected else f"<{name}>{text}</{name}>") + space)
    if block.base is None:
        block.base = next(iter(block.spans.values()), first)
    block.source = "".join(out).strip()
    plain = without_tags(block.source)
    written = Counter(match[0] for match in find_names(names, plain)) if names else {}
    for name, places in names.items():
        # If it also stands there without a subscript, nobody knows which one is meant
        if written[name] == len(places):
            block.names[name] = [Span(p, name, True, p[0].bold, p[0].paint) for p in places]


def without_tags(source: str) -> str:
    """Also without values such as <label>, but with all that stands in "a < b and c > d"."""
    return re.sub(r"<(?! )[^<>]*>", " ", source)


def ordinary_words(block: Block) -> list[str]:
    """Words that are not names such as RP2040, clk_sys or GPIO."""
    text = without_tags(block.source)
    return re.findall(r"(?<![\w/.-])[A-Za-z]?[a-z]+(?![\w/]|[.-]\w)", text)


def has_words(text: str) -> bool:
    """Whether there is more than names and units such as USB, PIN39, mA or GPIOs."""
    text = re.sub(r"[^\sa-z]+/[^\sa-z]*(?:/|\d)[^\sa-z]*", " ", text)  # pins such as PA2/TX/SCK
    word = rf"(?<![\w/])[A-Za-z][a-z]{{2,}}(?!\w)|[a-z]{{3}}|\b[A-Z]{{4,}}\b|[{HAN}]"
    return bool(re.search(word, text) or SENTENCE.search(text))


def lone_names(text: str) -> list[str]:
    """The words of a text such as PULL, GPIO / ADC or READ (0x84), which has only capitals."""
    text = re.sub(r" ?\((?:0x)?[A-Z0-9_]*\)$", "", text.strip().rstrip(":"))
    words = re.split(r" ?[/,&+|] ?", text)
    return words if all(re.fullmatch(r"[A-Z]{2,}", word) for word in words) else []


def is_headline(text: str) -> bool:
    """Whether a text is written in capitals although it is no name, as MAXIMUM RATINGS."""
    if re.search(r"[a-z]{2}", text):
        return False
    words = lone_names(text)
    if words:
        return any(word.lower() in SECTIONS for word in words)
    return bool(
        re.search(r"\b[A-Z]{5,} (?:[A-Z]+ )*[A-Z]{3,}\b|\b[A-Z]{3,} (?:[A-Z]+ )*[A-Z]{5,}\b", text)
    )


def is_sentence(block: Block) -> bool:
    """Whether a text in a table describes something, unlike a name or a short term."""
    words = ordinary_words(block)
    small = any(SENTENCE.fullmatch(w) for w in words)
    return not block.keep and len(words) >= 5 and small
