"""Translate blocks with a model behind an OpenAI-compatible API such as LM Studio."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import astuple, dataclass, field
from pathlib import Path
from queue import Empty, SimpleQueue

from . import __version__
from .client import Client, RequestFailed
from .languages import HAN, LANGUAGES, Language
from .model import STRESSED, Block, PdfglotError, Span
from .progress import ProgressFile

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
PROMPT = (
    "Translate the following segment into {name}, without additional explanation.{hint}\n\n{text}"
)


@dataclass(frozen=True)
class _ChinesePrompts:
    """Prompts in the form that Hunyuan-MT models were trained on."""

    plain: str
    with_terms: str
    with_context: str
    term: str


TRADITIONAL = _ChinesePrompts(
    "將以下文字翻譯為{name}，注意只需要輸出翻譯後的結果，不要額外解釋。{hint}\n\n{text}",
    "參考下面的翻譯：\n{terms}\n\n"
    "將以下文字翻譯為{name}，注意只需要輸出翻譯後的結果，不要額外解釋：\n\n{text}",
    "{context}\n參考上面的資訊，把下面的文字翻譯成{name}，"
    "注意不需要翻譯上文，也不要額外解釋：\n{text}",
    "{} 翻譯成 {}",
)
SIMPLIFIED = _ChinesePrompts(
    "将以下文本翻译为{name}，注意只需要输出翻译后的结果，不要额外解释。{hint}\n\n{text}",
    "参考下面的翻译：\n{terms}\n\n"
    "将以下文本翻译为{name}，注意只需要输出翻译后的结果，不要额外解释：\n\n{text}",
    "{context}\n参考上面的信息，把下面的文本翻译成{name}，"
    "注意不需要翻译上文，也不要额外解释：\n{text}",
    "{} 翻译成 {}",
)
MOST_FAILURES = 5  # in a row; after that the server is taken to be down
TAG_HINT = " Keep tags such as <b1></b1> and <x1/> unchanged."


@dataclass
class Settings:
    # Not "localhost": Windows then tries IPv6 first, which costs two seconds per request
    url: str = "http://127.0.0.1:1234/v1"
    model: str | None = None  # None: use the only suitable model that is loaded
    key: str | None = field(default=None, repr=False)
    ask_key: Callable[[], str] | None = None  # called once if the server wants a key
    workers: int | None = None  # None: as many as LM Studio works on at once
    timeout: float = 180
    glossary: dict[str, str] = field(default_factory=dict)
    source: Language = LANGUAGES["en"]
    target: Language = LANGUAGES["zh-TW"]


def load_glossary(path: Path) -> dict[str, str]:
    """Read a CSV file with a column for the original and one for the translation."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as file:
            rows = [[cell.strip() for cell in row] for row in csv.reader(file) if any(row)]
    except (OSError, UnicodeDecodeError) as error:
        raise PdfglotError(f"cannot read the glossary {path}: {error}") from error
    if any(len(row) < 2 or not row[0] or not row[1] for row in rows):
        raise PdfglotError(f"every line of {path} needs a term and its translation")
    return {row[0]: row[1] for row in rows}


class Translator:
    def __init__(
        self,
        settings: Settings,
        can_draw: Callable[[str], bool] = lambda text: True,
        progress_file: ProgressFile | None = None,
    ):
        self.settings = settings
        self.can_draw = can_draw
        self.progress_file = progress_file
        self.client = Client(settings.url, settings.timeout, settings.key, settings.ask_key)
        self.model = self.client.find_model(settings.model)
        self.workers = settings.workers or self.client.parallel(self.model)

    def ask(self, prompt: str) -> str:
        return self.client.ask(self.model, prompt)

    def translate(self, source: str, context: str = "") -> tuple[str | None, str | None]:
        """Return the translation, or None and the reason why there is none."""
        problem = fallback = None
        plain = TAG.sub("", source)
        target, chinese = self.settings.target, bool(re.search(f"[{HAN}]", plain))
        if not chinese and all(re.search(r"\d|\w_\w", word) for word in plain.split()):
            return source, None  # only names such as GPIO24
        hint = TAG_HINT if TAG.search(source) else ""
        glossary = {
            term: wanted
            for term, wanted in self.settings.glossary.items()
            if re.search(term_pattern(term), plain, re.I)
        }
        style = TRADITIONAL if target.code == "zh-TW" else SIMPLIFIED
        terms = "\n".join(style.term.format(*pair) for pair in glossary.items())
        prompts = [PROMPT, style.plain]
        if terms:
            prompts.insert(0, style.with_terms)
        elif context and not hint:
            prompts.insert(0, style.with_context)
        names = [part for part in dict.fromkeys(fixed_parts(source)) if part.isalpha()]
        with_names = None
        if names:  # tell the model that names such as RESTART stay as they are
            same = "\n".join(style.term.format(name, name) for name in names)
            with_names = style.with_terms.replace("{terms}", f"{terms}\n{same}".strip())
            prompts.append(with_names)
        while prompts:
            prompt = prompts.pop(0)
            name = target.name if prompt is PROMPT else target.prompt_name
            question = prompt.format(
                text=source, hint=hint, terms=terms, context=context, name=name
            )
            answer = tidy(self.ask(question), source, target)
            answer = use_local_words(answer, self.settings.glossary.values(), target)
            reason = find_problem(source, answer, target)
            # Chinese is much shorter than other languages
            most = len(source) + 4 if chinese or not target.han else 0.8 * len(source) + 2
            if prompt is style.with_context and len(answer) > most:
                reason = "譯文混入了下一段的內容"
            if reason is None and not self.can_draw(TAG.sub("", answer)):
                reason = "字型缺少譯文裡的字"
            if reason is None:
                if all(wanted in answer for wanted in glossary.values()):
                    return answer, None
                fallback = fallback or answer  # correct, but not all terms were used
            elif with_names in prompts and any(not contains(answer, name) for name in names):
                prompts.remove(with_names)  # most likely to help, so it is next
                prompts.insert(0, with_names)
            problem = problem or reason
        return (fallback, None) if fallback else (None, problem)

    def translate_blocks(
        self, blocks: list[Block], progress: Callable[[int, int], None] = lambda done, total: None
    ) -> bool:
        """Fill in ``translation`` or ``problem`` of each block. Equal texts are sent once.

        Return whether the server answered every request."""
        sources = list(dict.fromkeys((b.source, b.context) for b in blocks))
        results: dict[tuple[str, str], tuple[str | None, str | None]] = {}
        for source in sources:
            text = self._known(source)
            if text is not None:
                results[source] = text, None
        waiting = [source for source in sources if source not in results]
        unanswered = in_a_row = 0
        with closing(self._run(waiting)) as answers:
            for source, result, error in answers:
                if error:
                    unanswered += 1
                    in_a_row += 1
                    if in_a_row >= MOST_FAILURES:
                        raise PdfglotError(f"stopped after {in_a_row} failed requests: {error}")
                    result = None, f"模型伺服器沒有成功回答：{error}"
                else:
                    in_a_row = 0
                    if self.progress_file and result[0] is not None:
                        self.progress_file.add(self._key(source), result[0])
                results[source] = result
                progress(len(results), len(sources))
        for block in blocks:
            text, block.problem = results[block.source, block.context]
            if text is not None:
                block.translation = split_spans(text, block)
        return not unanswered

    def _run(self, sources: list[tuple[str, str]]) -> Iterator[tuple]:
        """Yield each source with its result or the failure, in the order they finish."""

        def attempt(source: tuple[str, str]) -> tuple:
            try:
                return source, self.translate(*source), None
            except RequestFailed as error:
                return source, None, error

        left = iter(sources)
        for source in left:  # one at a time until the key is known to be right
            yield attempt(source)
            if self.client.answered:
                break
        finished: SimpleQueue = SimpleQueue()
        pool = ThreadPoolExecutor(max(1, self.workers))
        try:
            futures = [pool.submit(attempt, source) for source in left]
            for future in futures:
                future.add_done_callback(finished.put)
            for _ in futures:
                while True:
                    try:  # without a time limit, Windows does not notice Ctrl+C
                        future = finished.get(timeout=0.5)
                        break
                    except Empty:
                        continue
                yield future.result()
        except BaseException:  # Ctrl+C or too many failures: end the waiting requests too
            self.client.stopped.set()
            raise
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _key(self, source: tuple[str, str]) -> str:
        """Changes with everything that has an influence on the translation."""
        settings = self.settings
        parts = [
            __version__,
            PROMPT,
            astuple(TRADITIONAL),
            astuple(SIMPLIFIED),
            self.model,
            settings.source.code,
            settings.target.code,
            sorted(settings.glossary.items()),
            source,
        ]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    def _known(self, source: tuple[str, str]) -> str | None:
        """The translation from an earlier run, if it still passes the checks."""
        text = self.progress_file.texts.get(self._key(source)) if self.progress_file else None
        if text is None or not self.can_draw(TAG.sub("", text)):
            return None
        return None if find_problem(source[0], text, self.settings.target) else text


def term_pattern(term: str) -> str:
    if re.search(f"[{HAN}]", term):
        return re.escape(term)  # Chinese has no spaces between words
    return rf"\b{re.escape(term)}(?:e?s)?\b"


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
    if re.search(rf"[{HAN}]", answer):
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
    chinese = bool(re.search(f"[{HAN}]", TAG.sub("", source)))
    if answer == source and not chinese and not re.search(r"[a-z]{2,}", source):
        return None  # only a name, such as "PWM" or "USB DP"
    if bool(re.search(rf"[{HAN}]", answer)) != target.han:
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


def split_spans(text: str, block: Block) -> list[tuple[str, Span]]:
    """Turn a checked answer back into text with styles."""
    assert block.base is not None
    result: list[tuple[str, Span]] = []
    current = block.base
    position = 0
    for match in TAG.finditer(text):
        if match.start() > position:
            result.append((text[position : match.start()], current))
        tag = match[0]
        if tag.startswith("<x"):
            result.append(("", block.spans[tag[1:-2]]))
        else:
            current = block.base if tag.startswith("</") else block.spans[tag[1:-1]]
        position = match.end()
    if position < len(text):
        result.append((text[position:], current))
    return result
