"""Clean up the answers of a model and check them, as far as this works without understanding."""

from __future__ import annotations

import re
from collections.abc import Iterable

from .languages import HAN, LANGUAGES, Language, has_han
from .model import STRESSED

TAG = re.compile(r"</?b\d+>|<x\d+/>")
# Parts that must be the same in the translation: numbers, names with digits, capitals
# or underscores such as GPIO25, 0x40, USB, CMake, clk_sys
FIXED = re.compile(r"[A-Za-z0-9_]+(?:[.\-/][A-Za-z0-9_]+)*")
# Two or more words in capitals, one of them long, are a title such as PIN CONNECTION
HEADLINE = re.compile(
    r"(?<![\w-])(?=(?:[A-Z]+ )*[A-Z]{5,}(?![\w-]))(?:[A-Z]{2,} )+[A-Z]{2,}(?![\w-])"
)
UNITS = re.compile(r"[\d.]+(?:mm|cm|m|s|ms|us|µs|ns|Hz|kHz|MHz|V|mV|A|mA|W|[Bb]its?|[Bb]ytes?)")
NUMBER_WORDS = re.compile(
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|half|quarter|tenth|"
    r"first|second|third|once|twice|both|single|double|dual|hundred|thousand|million|"
    r"January|February|March|April|May|June|July|August|September|October|November|December)\b|"
    r"[一二两兩三四五六七八九十百千半]",
    re.I,
)
ENGLISH_WORDS = re.compile(r"\b(?:[a-z]{2,} ){3,}[a-z]{2,}\b")  # part of a sentence
NUMERALS = {"1": "一", "2": "二兩雙", "3": "三", "4": "四", "5": "五", "6": "六", "8": "八"}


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
    chosen = "\n".join(chosen)
    for pattern, word in target.words.items():
        if not re.search(pattern, chosen):
            answer = re.sub(pattern, word, answer)
    return answer


def fixed_parts(text: str) -> list[str]:
    """Numbers and names that must be in the translation.

    "32-bit" and "Input/Output" may be translated in part, so their pieces count one by
    one. Endings that Chinese does not have are ignored: GPIOs, 4th. In a text without
    small letters, capitals say nothing about names.
    """
    text = HEADLINE.sub(" ", TAG.sub(" ", text).replace("I/O", "IO"))
    shouting = not re.search(rf"[a-z]{{2,}}|[{HAN}]", text)
    found = []
    for part in re.split(r"[/\-]", " ".join(FIXED.findall(text)).replace(" ", "/")):
        part = re.sub(r"(?<=[A-Z0-9])s$|(?<=\d)(?:st|nd|rd|th)$", "", part)
        capitals = (
            len(re.findall(r"[A-Z]", part)) >= 2 and not shouting and part.lower() not in STRESSED
        )
        if re.search(r"\d|_", part) or capitals:
            found.append(part)
    return found


def contains(text: str, part: str) -> bool:
    """Whether a name or value is in the text. "3.3V" may be written "3.3 V"."""
    pattern = re.escape(part)
    if re.fullmatch(r"[\d.]+[A-Za-z]+", part):
        pattern = re.sub(r"(?<=\d)(?=[A-Za-z])", r"\\s?", part.replace(".", r"\."))
    if UNITS.fullmatch(part):  # "50ms" may become "50 毫秒"
        number = re.escape(re.match(r"[\d.]+", part)[0])
        if re.search(rf"(?<![\w.]){number}\s?(?=[毫微奈公千兆秒赫伏安瓦位字比])", text):
            return True
    return bool(re.search(rf"(?<![A-Za-z0-9_])(?<!\d\.){pattern}(?![A-Za-z0-9_]|\.\d)", text))


def in_other_form(source: str, answer: str, part: str) -> bool:
    """Whether a number is written differently: "2-wire" as 雙線, "02 July" as 7 月 2 日."""
    if re.search(rf"\b{re.escape(part)}(?:st|nd|rd|th|-[a-z]+)\b", source):
        return any(letter in answer for letter in NUMERALS.get(part, ""))
    date = re.fullmatch(r"0\d", part) and re.search(rf"\b{part} [A-Z][a-z]+ \d{{4}}\b", source)
    return bool(date) and contains(answer, part[1])


def wrong_letters(text: str, target: Language) -> str:
    """Chinese letters that the other way of writing Chinese uses.

    The encodings from the time before Unicode only have the letters of one of them.
    """
    encoding = {"zh-TW": "cp950", "zh-CN": "gb2312"}[target.code]
    letters = dict.fromkeys(re.findall(f"[{HAN}]", text))
    return "".join(c for c in letters if not c.encode(encoding, "ignore"))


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
    if not NUMBER_WORDS.search(source) and not re.search(
        "[一二两兩三四五六七八九十百千半]", source
    ):
        old, new = (set(re.findall(r"\d+", TAG.sub(" ", t))) for t in (source, answer))
        counted = re.search(r"\b(?:an?|each|every|per)\b", source) and re.search(
            r"(?<!\d)1\s?[個次種條項位組]", plain
        )
        if new - old - ({"1"} if counted else set()):
            return f"譯文多了數字 {'、'.join(sorted(new - old))}"
    if target.han and any(words in source for words in ENGLISH_WORDS.findall(plain)):
        return "只翻譯了一部分"
    longest = 8 if chinese and not target.han else 3  # Chinese needs fewer letters
    if len(TAG.sub("", answer)) > longest * len(TAG.sub("", source)) + 20:
        return "譯文長度異常"
    return None
