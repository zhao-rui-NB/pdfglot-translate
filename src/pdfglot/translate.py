"""Translate blocks with a model behind an OpenAI-compatible API such as LM Studio."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import threading
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import astuple, dataclass, field, replace
from pathlib import Path
from queue import Empty, SimpleQueue

from . import __version__
from .answers import (
    TAG,
    contains,
    find_problem,
    fix_amounts,
    fixed_parts,
    hide,
    in_other_form,
    is_unchanged,
    reveal,
    tidy,
    use_local_words,
    wrong_amounts,
)
from .client import Client, RequestFailed
from .languages import LANGUAGES, Language, has_han
from .markup import find_names
from .model import Block, Keep, PdfglotError, Span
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
SENTENCE_END = re.compile(
    r"(?<![A-Z]\.[A-Z]\.)(?:(?<=[.!?])|(?<=[.!?]</b\d>))\s+(?=(?:<b\d+>)?(?:[A-Z]|<x\d+/>))"
)
ABBREVIATION = re.compile(r"\b(?:al|cf|[Ee]qs?|[Ff]igs?|[Nn]os?|[Ss]ec|vs|e\.g|i\.e|[A-Z])\.$")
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


Source = tuple[str, str]  # a text and the text after it, which helps with very short ones


@dataclass(frozen=True)
class Answer:
    source: Source
    text: str | None
    problem: str | None = None  # why there is no text
    answered: bool = True  # False: the server did not answer, so it can be tried again


class Translator:
    def __init__(
        self,
        settings: Settings,
        can_draw: Callable[[str], bool] = lambda text: True,
        progress_file: ProgressFile | None = None,
    ):
        self.settings = settings
        self.target = settings.target
        self._lock = threading.Lock()
        self.can_draw = can_draw
        self.progress_file = progress_file
        self.client = Client(settings.url, settings.timeout, settings.key, settings.ask_key)
        self.model = self.client.find_model(settings.model)
        self.workers = settings.workers or self.client.parallel(self.model)

    def ask(self, prompt: str) -> str:
        return self.client.ask(self.model, prompt)

    def _terms_in(self, source: str) -> dict[str, str]:
        plain = TAG.sub("", source)
        return {
            term: wanted
            for term, wanted in self.settings.glossary.items()
            if re.search(term_pattern(term), plain, re.I)
        }

    def _answer(self, prompt: _Prompt, source: str) -> str:
        answer = tidy(self.ask(prompt.text), source, self.target)
        answer = use_local_words(answer, self.settings.glossary.values(), self.target)
        return fix_amounts(source, answer, self.target)

    def _problem(self, prompt: _Prompt, source: str, answer: str) -> str | None:
        # Chinese is much shorter than other languages
        most = 0.8 * len(source) + 2
        if prompt.kind == "context" and len(answer) > most:
            return "譯文混入了下一段的內容"
        problem = find_problem(source, answer, self.target)
        if problem is None and not self._drawable(answer):
            return "字型缺少譯文裡的字"
        return problem

    def _drawable(self, text: str) -> bool:
        return self.can_draw(TAG.sub("", text))

    def translate(self, source: str, context: str = "") -> tuple[str | None, str | None]:
        """Return the translation, or None and the reason why there is none."""
        plain = TAG.sub("", source)
        if not has_han(plain) and all(re.search(r"\d|\w_\w", word) for word in plain.split()):
            return source, None  # only names such as GPIO24
        glossary = self._terms_in(source)
        names = [part for part in dict.fromkeys(fixed_parts(source)) if part.isalpha()]
        prompts = make_prompts(source, context, glossary, names, self.target)
        problem = fallback = None
        unchanged, lost = 0, set()
        while prompts:
            prompt = prompts.pop(0)
            answer = self._answer(prompt, source)
            reason = self._problem(prompt, source, answer)
            if reason is None:
                if all(wanted in answer for wanted in glossary.values()):
                    return answer, None
                fallback = fallback or answer  # correct, but not all terms were used
                continue
            unchanged += is_unchanged(source, answer)
            lost |= {
                part
                for part in fixed_parts(source)
                if not contains(plain_answer(answer), part)
                and not in_other_form(source, plain_answer(answer), part)
            }
            lost |= set(wrong_amounts(source, answer))
            if any(not contains(answer, name) for name in names):
                prompts.sort(key=lambda p: p.kind != "names")  # most likely to help, so next
            problem = problem or reason
        if fallback is None and unchanged >= 2:
            return source, None  # a name or a formula, there is nothing to translate
        if fallback is None and lost:
            fallback = self._with_hidden(source, lost)
        if fallback is None:
            fallback = self._by_sentence(source)
        return (fallback, None) if fallback else (None, problem)

    def _with_hidden(self, source: str, parts: set[str]) -> str | None:
        """Translate with tags for the names that were lost, and put the names back."""
        text, hidden = hide(source, parts)
        if not re.search(r"[A-Za-z]{3}", TAG.sub("", text)):
            return source  # nothing but names
        for prompt in make_prompts(text, "", self._terms_in(text), [], self.target):
            answer = self._answer(prompt, text)
            if sorted(TAG.findall(answer)) == sorted(TAG.findall(text)):
                answer = fix_amounts(source, reveal(answer, hidden), self.target)
                if not self._problem(prompt, source, answer):
                    return answer
        return None

    def _by_sentence(self, source: str) -> str | None:
        """Translate the sentences one by one. A model can lose track in a long text."""
        parts = split_sentences(source)
        found = []
        for part in parts if len(parts) > 1 else []:
            answer, _ = self.translate(part)
            if answer is None:
                return None
            found.append(answer)
        text = "".join(a if has_han(a[-1:]) or a[-1:] in "。！？：；" else a + " " for a in found)
        return text.strip() or None

    def translate_blocks(
        self, blocks: list[Block], progress: Callable[[int, int], None] = lambda done, total: None
    ) -> bool:
        """Fill in ``translation`` or ``problem`` of each block. Equal texts are sent once.

        Return whether the server answered every request."""
        sources = dict.fromkeys((b.source, b.context) for b in blocks)
        answers: dict[Source, Answer] = {}
        with closing(self.answers(sources)) as found:
            for answer in found:
                if answer:
                    answers[answer.source] = answer
                    progress(len(answers), len(sources))
        for block in blocks:
            answer = answers[block.source, block.context]
            block.problem = answer.problem
            if answer.text == block.source:
                block.keep = Keep.UNCHANGED
            elif answer.text is not None:
                block.translation = split_spans(answer.text, block)
        return all(answer.answered for answer in answers.values())

    def answers(self, sources: Iterable[Source]) -> Iterator[Answer | None]:
        """Translate each source, in the order they finish.

        ``sources`` is read bit by bit while the model works. None is yielded now and then
        while there is nothing new, so that the caller can do something else.
        """
        in_a_row = 0
        with closing(self._run(iter(sources))) as finished:
            for answer in finished:
                if answer and not answer.answered:
                    in_a_row += 1
                    if in_a_row >= MOST_FAILURES:
                        raise PdfglotError(
                            f"stopped after {in_a_row} failed requests: {answer.problem}"
                        )
                    answer = replace(answer, problem=f"模型伺服器沒有成功回答：{answer.problem}")
                elif answer:
                    in_a_row = 0
                yield answer

    def choices(self, source: str, context: str = "") -> list[str]:
        """Different translations of a text that pass the checks, for a person to choose from."""
        names = [part for part in dict.fromkeys(fixed_parts(source)) if part.isalpha()]
        found = []
        for prompt in make_prompts(source, context, self._terms_in(source), names, self.target):
            answer = self._answer(prompt, source)
            if not self._problem(prompt, source, answer):
                found.append(answer)
        return list(dict.fromkeys(found))

    def _attempt(self, source: Source) -> Answer:
        known = self._known(source)
        if known is not None:
            return Answer(source, known)
        try:
            text, problem = self.translate(*source)
        except RequestFailed as error:
            return Answer(source, None, str(error), answered=False)
        if self.progress_file and text is not None:
            with self._lock:
                self.progress_file.add(self._key(source), text)
        return Answer(source, text, problem)

    def _run(self, left: Iterator[Source]) -> Iterator[Answer | None]:
        for source in left:  # one at a time until the key is known to be right
            yield self._attempt(source)
            if self.client.answered:
                break
        finished: SimpleQueue = SimpleQueue()
        pool = ThreadPoolExecutor(max(1, self.workers))
        running, more = 0, True
        try:
            while more or running:
                while more and running < 2 * self.workers:
                    source = next(left, None)
                    if source is None:
                        more = False
                        break
                    pool.submit(self._attempt, source).add_done_callback(finished.put)
                    running += 1
                    if not finished.empty():
                        break
                if not running:
                    continue
                try:  # without a time limit, Windows does not notice Ctrl+C
                    future = finished.get(timeout=0.5)
                except Empty:
                    yield None
                    continue
                running -= 1
                yield future.result()
        except BaseException:  # Ctrl+C or too many failures: end the waiting requests too
            self.client.stopped.set()
            raise
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _key(self, source: Source) -> str:
        """Changes with everything that has an influence on the translation."""
        settings = self.settings
        parts = [
            __version__,
            PROMPT,
            astuple(TRADITIONAL),
            astuple(SIMPLIFIED),
            self.model,
            settings.target.code,
            sorted(settings.glossary.items()),
            source,
        ]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    def _known(self, source: Source) -> str | None:
        """The translation from an earlier run, if it still passes the checks."""
        text = self.progress_file.texts.get(self._key(source)) if self.progress_file else None
        if text is None or not self._drawable(text):
            return None
        return None if find_problem(source[0], text, self.target) else text


def plain_answer(answer: str) -> str:
    return TAG.sub(" ", answer).replace("I/O", "IO")


def split_sentences(source: str) -> list[str]:
    """The sentences of a text. A pair of tags is never cut in two."""
    parts, start = [], 0
    for end in SENTENCE_END.finditer(source):
        part = source[start : end.start()]
        closed = len(re.findall(r"<b\d+>", part)) == part.count("</b")
        if closed and len(TAG.sub("", part)) > 20 and not ABBREVIATION.search(part):
            parts.append(part)
            start = end.end()
    return [*parts, source[start:]]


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
    return [part for piece in result for part in _with_names(*piece, block)]


def _with_names(text: str, span: Span, block: Block) -> Iterator[tuple[str, Span]]:
    """Put names with a subscript back in their original look."""
    kept = span.protected or span.link or span.boxes or span.underline
    if kept or not block.names:
        yield text, span
        return
    at = 0
    for match in find_names(block.names, text):
        if match.start() > at:
            yield text[at : match.start()], span
        looks = block.names[match[0]]
        yield "", next((look for look in looks if look.bold == span.bold), looks[0])
        at = match.end()
    if at < len(text):
        yield text[at:], span
