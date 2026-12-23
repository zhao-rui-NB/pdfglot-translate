"""Clean up the answers of a model and check them, as far as this works without understanding."""

from __future__ import annotations

import re
from collections.abc import Iterable
from math import prod

from .languages import HAN, LANGUAGES, Language, has_han, letters_for
from .lines import SENTENCE
from .model import STRESSED

TAG = re.compile(r"</?b\d+>|<x\d+/>")
# Parts that must be the same in the translation: numbers, names with digits, capitals
# or underscores such as GPIO25, 0x40, USB, CMake, clk_sys
FIXED = re.compile(r"[A-Za-z0-9_]+(?:[.\-/][A-Za-z0-9_]+)*")
# Two or more words in capitals, one of them long, are a title such as PIN CONNECTION
HEADLINE = re.compile(
    r"(?<![\w-])(?=(?:[A-Z]+ )*[A-Z]{5,}(?![\w-]))(?:[A-Z]{2,} )+[A-Z]{2,}(?![\w-])"
)
HIDDEN = 101  # first number for the tags of hidden names, above those of styles
UNIT = r"(?:mm|cm|m|s|ms|us|[µμ]s|ns|Hz|kHz|MHz|V|mV|A|mA|[µμ]A|W|mW|[Bb]its?|[Bb]ytes?)"
UNITS = re.compile(rf"[\d.]+{UNIT}")
VOLTS = re.compile(r"(?<![\w.])\d+(?:\.\d+)? [mµμk]?[VAW](?![\w-])")  # units a model may leave out
NUMBER_WORDS = re.compile(
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|half|quarter|tenth|"
    r"first|second|third|once|twice|both|single|double|dual|hundred|thousand|million|"
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
    r"Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b|"
    r"[一二两兩三四五六七八九十百千半]",
    re.I,
)
ENGLISH_WORDS = re.compile(r"\b(?:[a-z]{2,} ){3,}[a-z]{2,}\b")  # part of a sentence
QUOTED = re.compile('["“”][^"“”]*["“”]|[「『][^」』]*[」』]')
MEASURE = "個種次條項組位倍對層段顆份隻台"  # stand between a number and what is counted
NUMERALS = {"1": "一", "2": "二兩雙", "3": "三", "4": "四", "5": "五", "6": "六", "8": "八"}
# Money and large amounts. Models often take a billion for 億, which is ten times less
AMOUNT = re.compile(
    r"(?P<currency>(?:\b[A-Z]{1,3})?\$|€|£|¥)?\s?(?P<number>\d[\d,]*(?:\.\d+)?)"
    r"(?:\s(?P<unit>million|billion|trillion)\b)?"
)
LARGE = {"million": (10**6, "百萬"), "billion": (10**9, "十億"), "trillion": (10**12, "兆")}
LARGE_LETTERS = {
    "十": 10, "百": 100, "千": 1000, "萬": 10**4, "万": 10**4, "億": 10**8, "亿": 10**8,
    "兆": 10**12,
}  # fmt: skip
LARGE_UNIT = rf"[{''.join(LARGE_LETTERS)}]+|(?:million|billion|trillion)\b"
CURRENCIES = {  # how Chinese may write them, and what it must not say instead
    "NT$": (r"NT\$|[台臺]幣|台币", r"美[元金]"),
    "US$": (r"US\$|美[元金]", r"[台臺]幣|台币"),
}
# Numbers that a translation may add: what the original says, and how the translation writes it
ADDED = {
    "0": (r"\b(?:clear|reset)(?:s|ed|ing)?\b", r"(?:為|成|至|到)\s?0(?!\d)"),
    "1": (
        r"\b(?:an?|each|every|per|set|in?crements?|decrements?)\b",
        rf"(?<!\d)1\s?[{MEASURE}]|(?:為|成|至|到|加|減|增加|減少)\s?1(?!\d)",
    ),
}


def tidy(answer: str, source: str, target: Language = LANGUAGES["zh-TW"]) -> str:
    """Remove wrapping some models add and use the punctuation of the target language."""
    answer = re.sub(r"<think>.*?</think>|</?(?:target|source)>", "", answer, flags=re.S)
    answer = " ".join(answer.split())
    if not target.han:
        for chinese, western in {
            "，": ", ",
            "；": "; ",
            "：": ": ",
            "。": ". ",
            "、": ", ",
        }.items():
            answer = answer.replace(chinese, western)
        return " ".join(answer.translate(str.maketrans("（）？！", "()?!")).split())
    close = rf"(?<=[{HAN}）」])((?:</b\d+>)?)\s*"
    for western, chinese in {",": "，", ";": "；", ":": "：", "?": "？", "!": "！"}.items():
        answer = re.sub(close + re.escape(western) + r"(?!\w)\s*", rf"\1{chinese}", answer)
    if has_han(answer):
        answer = re.sub(r"(?<=[^.\d])\.$", "。", answer)
    if not re.search(r"[.!?:。！？：]\W*$", TAG.sub("", source)):
        answer = answer.rstrip("。")
    if re.fullmatch(r"(?:Figure|Table)\s[\d.-]+\.", TAG.sub("", source).strip()):
        answer = answer.replace("。", ".")  # a label, not a sentence
    return answer


def use_local_words(
    answer: str, chosen: Iterable[str], target: Language = LANGUAGES["zh-TW"]
) -> str:
    """Replace words of a related language, except those the glossary asks for."""
    answer = answer.translate(letters_for(target.code))
    chosen = "\n".join(chosen)
    for pattern, word in target.words.items():
        if not re.search(pattern, chosen):
            answer = re.sub(pattern, word, answer)
    return answer


def amounts(source: str) -> list[re.Match]:
    """Those with a unit that is easy to get wrong, or with one of the known currencies."""
    found = AMOUNT.finditer(TAG.sub("", source))
    return [amount for amount in found if amount["unit"] or amount["currency"] in CURRENCIES]


def fix_amounts(source: str, answer: str, target: Language = LANGUAGES["zh-TW"]) -> str:
    """Correct the unit behind a large amount: "2.5 billion" is 2.5 十億 and not 2.5 億."""
    for amount in amounts(source) if target.han else ():
        if not amount["unit"]:
            continue
        value, unit = LARGE[amount["unit"]]
        if target.code == "zh-CN":
            unit = {"百萬": "百万", "十億": "十亿", "兆": "万亿"}[unit]

        def replace(match: re.Match, value: int = value, unit: str = unit) -> str:
            return match[0] if _large(match[2]) == value else f"{match[1]} {unit}"

        number = rf"((?<![\d.,]){re.escape(amount['number'])})\s?({LARGE_UNIT})"
        answer = re.sub(number, replace, answer)
    return answer


def _large(unit: str) -> int:
    """0 for an English word, which has to be replaced."""
    return prod(LARGE_LETTERS.get(letter, 0) for letter in unit)


def wrong_amounts(source: str, answer: str) -> list[str]:
    """Amounts whose unit or currency is not next to the number in the translation."""
    answer = TAG.sub("", answer)
    found = []
    for amount in amounts(source):
        wanted, other = CURRENCIES.get(amount["currency"] or "", ("", "$^"))
        number = rf"(?<![\d.,]){re.escape(amount['number'])}(?![\d,]|\.\d)\s?({LARGE_UNIT})?"
        for match in re.finditer(number, answer):
            after = answer[match.end() :][:4]
            value = _large(match[1]) if match[1] else 1
            unit = value == (LARGE[amount["unit"]][0] if amount["unit"] else 1)
            near = re.search(wanted, answer[: match.start()][-6:] + " " + after)
            if unit and near and not re.search(other, after):
                break
        else:
            found.append(amount[0].strip())
    return found


def is_unchanged(source: str, answer: str) -> bool:
    """Whether a model gave back a name or a formula, because it has nothing to translate."""
    plain = TAG.sub(" ", source)
    words = re.findall(r"(?<![\w.])(?:[a-z]{4,}|[A-Z]{5,})(?!\w)", plain)
    same = "".join(source.split()) == "".join(answer.split())
    return same and len(words) <= 2 and not has_han(plain) and not SENTENCE.search(plain)


def fixed_parts(text: str) -> list[str]:
    """Numbers and names that must be in the translation.

    "32-bit" and "Input/Output" may be translated in part, so their pieces count one by
    one. Endings that Chinese does not have are ignored: GPIOs, ORed, 4th. In a text without
    small letters, capitals say nothing about names.
    """
    text = HEADLINE.sub(" ", TAG.sub(" ", text).replace("I/O", "IO"))
    shouting = not re.search(rf"[a-z]{{3,}}|[{HAN}]", text)
    found = VOLTS.findall(text)
    for part in re.split(r"[/\-]", " ".join(FIXED.findall(text)).replace(" ", "/")):
        part = re.sub(r"(?<=[A-Z0-9])s$|(?<=[A-Z]{2})ed$|(?<=\d)(?:st|nd|rd|th)$", "", part)
        capitals = (
            len(re.findall(r"[A-Z]", part)) >= 2 and not shouting and part.lower() not in STRESSED
        )
        if re.search(r"\d|_", part) or capitals:
            found.append(part)
    return found


def contains(text: str, part: str) -> bool:
    """Whether a name or value is in the text. "3.3V" may be written "3.3 V"."""
    part, text = part.replace("µ", "μ"), text.replace("µ", "μ")  # two signs that look the same
    if VOLTS.fullmatch(part):
        number, unit = part.split(" ")
        if re.search(rf"(?<![\w.]){re.escape(number)}\s?[至到~～–、/-]\s?[\d.]+\s?{unit}", text):
            return True  # "0 V to 5 V" as "0 至 5 V"
        part = number + unit
    pattern = re.escape(part)
    if re.fullmatch(r"[\d.]+[A-Za-zµμ]+", part):
        pattern = re.sub(r"(?<=\d)(?=[A-Za-zµμ])", r"\\s?", part.replace(".", r"\."))
    if UNITS.fullmatch(part):  # "50ms" may become "50 毫秒"
        number = re.escape(re.match(r"[\d.]+", part)[0])
        if re.search(rf"(?<![\w.]){number}\s?(?=[毫微奈公千兆秒赫伏安瓦位字比])", text):
            return True
    return bool(re.search(rf"(?<![A-Za-z0-9_])(?<!\d\.){pattern}(?![A-Za-z0-9_]|\.\d)", text))


def in_other_form(source: str, answer: str, part: str) -> bool:
    """Whether a number is written differently: "2-wire" as 雙線, "02 July" as 7 月 2 日."""
    numerals = NUMERALS.get(part, "")
    if numerals and re.search(f"[{numerals}][{MEASURE}]", answer):
        return True
    if part == "0" and re.search("[清歸]零", answer):
        return True
    if f"{part}$" in CURRENCIES and f"{part}$" in source:
        return bool(re.search(CURRENCIES[f"{part}$"][0], answer))
    if re.search(rf"\b{re.escape(part)}(?:st|nd|rd|th|-[a-z]+)\b", source):
        return any(letter in answer for letter in numerals)
    date = re.fullmatch(r"0\d", part) and re.search(rf"\b{part} [A-Z][a-z]+ \d{{4}}\b", source)
    return bool(date) and contains(answer, part[1])


def wrong_letters(text: str, target: Language) -> str:
    """Chinese letters that the other way of writing Chinese uses.

    The encodings from the time before Unicode only have the letters of one of them.
    """
    encoding = {"zh-TW": "cp950", "zh-CN": "gb2312"}[target.code]
    letters = dict.fromkeys(re.findall(f"[{HAN}]", text))
    return "".join(c for c in letters if not c.encode(encoding, "ignore"))


def hide(source: str, parts: Iterable[str]) -> tuple[str, dict[str, str]]:
    """Put tags in the place of names and numbers that a model does not keep.

    Return also what the tags stand for.
    """
    hidden: dict[str, str] = {}
    names = [*parts, *(["I/O"] if "IO" in parts else [])]
    names = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    pattern = re.compile(rf"{TAG.pattern}|(?<![A-Za-z0-9_])({names})(?:s|ed)?(?![A-Za-z0-9_])")

    def replace(match: re.Match) -> str:
        if TAG.fullmatch(match[0]):
            return match[0]
        tag = f"<x{HIDDEN + len(hidden)}/>"
        hidden[tag] = match[1]
        return tag

    return pattern.sub(replace, source), hidden


def reveal(answer: str, hidden: dict[str, str]) -> str:
    for tag, part in hidden.items():
        answer = answer.replace(tag, part)
    return answer


def find_problem(source: str, answer: str, target: Language = LANGUAGES["zh-TW"]) -> str | None:
    """Check what can be checked without understanding the text."""
    chinese = has_han(TAG.sub("", source))
    if answer == source and not chinese and not re.search(r"[a-z]{2,}", source):
        return None  # only a name, such as "PWM" or "USB DP"
    if has_han(answer) != target.han:
        return "模型沒有翻成中文" if target.han else "譯文裡還有中文"
    if target.han and wrong_letters(answer, target):
        other = "簡體字" if target.code == "zh-TW" else "繁體字"
        return f"譯文有{other} {wrong_letters(answer, target)}"
    if re.search(r"[\u3040-\u30ff]", answer) and not re.search(r"[\u3040-\u30ff]", source):
        return "譯文混入了日文"
    leak = re.search("翻[譯译]成", answer) and not re.search("translat|翻[譯译]", source, re.I)
    if leak or ("=" in answer and "=" not in source):
        return "譯文混入了給模型的說明"
    if sorted(TAG.findall(source)) != sorted(TAG.findall(answer)):
        return "譯文的格式標記不完整"
    opened = None
    for tag in TAG.findall(answer):
        if tag.startswith("<x"):
            continue
        if tag.startswith("</"):
            if opened != tag[2:-1]:
                return "譯文的格式標記順序錯誤"
            opened = None
        elif opened:
            return "譯文的格式標記順序錯誤"
        else:
            opened = tag[1:-1]
    plain = TAG.sub(" ", answer).replace("I/O", "IO")
    missing = [
        part
        for part in dict.fromkeys(fixed_parts(source))
        if not contains(plain, part) and not in_other_form(source, plain, part)
    ]
    if missing:
        return f"譯文少了 {'、'.join(missing)}"
    if target.han and wrong_amounts(source, answer):
        return "譯文的金額不對"
    if not NUMBER_WORDS.search(source) and not re.search(
        "[一二两兩三四五六七八九十百千半]", source
    ):
        old, new = (set(re.findall(r"\d+", TAG.sub(" ", t))) for t in (source, answer))
        for number, meaning in ADDED.items():
            if re.search(meaning[0], source, re.I) and re.search(meaning[1], plain):
                new.discard(number)
        if new - old:
            return f"譯文多了數字 {'、'.join(sorted(new - old))}"
    running = QUOTED.sub(" ", plain)
    if target.han and any(words in source for words in ENGLISH_WORDS.findall(running)):
        return "只翻譯了一部分"
    longest = 8 if chinese and not target.han else 3  # Chinese needs fewer letters
    if len(TAG.sub("", answer)) > longest * len(TAG.sub("", source)) + 20:
        return "譯文長度異常"
    return None
