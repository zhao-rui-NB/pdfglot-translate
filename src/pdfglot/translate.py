"""Translate blocks with a model behind an OpenAI-compatible API such as LM Studio."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import astuple, dataclass, field
from pathlib import Path
from queue import Empty, SimpleQueue

from . import __version__
from .answers import TAG, contains, find_problem, fixed_parts, tidy, use_local_words
from .client import Client, RequestFailed
from .languages import LANGUAGES, Language, has_han
from .model import Block, PdfglotError, Span
from .progress import ProgressFile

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


@dataclass(frozen=True)
class _Prompt:
    kind: str
    text: str


def make_prompts(
    source: str, context: str, glossary: dict[str, str], names: list[str], target: Language
) -> list[_Prompt]:
    """The ways to ask for a translation, in the order in which they are tried."""
    style = TRADITIONAL if target.code == "zh-TW" else SIMPLIFIED
    hint = TAG_HINT if TAG.search(source) else ""
    terms = [style.term.format(*pair) for pair in glossary.items()]
    forms = [("english", PROMPT, target.name), ("plain", style.plain, target.prompt_name)]
    if terms:
        forms.insert(0, ("terms", style.with_terms, target.prompt_name))
    elif context and not hint:
        forms.insert(0, ("context", style.with_context, target.prompt_name))
    prompts = [
        _Prompt(
            kind,
            form.format(text=source, hint=hint, terms="\n".join(terms), context=context, name=name),
        )
        for kind, form, name in forms
    ]
    if names:  # tell the model that names such as RESTART stay as they are
        terms += [style.term.format(name, name) for name in names]
        text = style.with_terms.format(text=source, terms="\n".join(terms), name=target.prompt_name)
        prompts.append(_Prompt("names", text))
    return prompts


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
        plain = TAG.sub("", source)
        target, chinese = self.settings.target, has_han(plain)
        if not chinese and all(re.search(r"\d|\w_\w", word) for word in plain.split()):
            return source, None  # only names such as GPIO24
        glossary = {
            term: wanted
            for term, wanted in self.settings.glossary.items()
            if re.search(term_pattern(term), plain, re.I)
        }
        names = [part for part in dict.fromkeys(fixed_parts(source)) if part.isalpha()]
        prompts = make_prompts(source, context, glossary, names, target)
        # Chinese is much shorter than other languages
        most = len(source) + 4 if chinese or not target.han else 0.8 * len(source) + 2
        problem = fallback = None
        while prompts:
            prompt = prompts.pop(0)
            answer = tidy(self.ask(prompt.text), source, target)
            answer = use_local_words(answer, self.settings.glossary.values(), target)
            reason = find_problem(source, answer, target)
            if prompt.kind == "context" and len(answer) > most:
                reason = "譯文混入了下一段的內容"
            if reason is None and not self.can_draw(TAG.sub("", answer)):
                reason = "字型缺少譯文裡的字"
            if reason is None:
                if all(wanted in answer for wanted in glossary.values()):
                    return answer, None
                fallback = fallback or answer  # correct, but not all terms were used
            elif any(not contains(answer, name) for name in names):
                prompts.sort(key=lambda p: p.kind != "names")  # most likely to help, so next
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
    if has_han(term):
        return re.escape(term)  # Chinese has no spaces between words
    return rf"\b{re.escape(term)}(?:e?s)?\b"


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
