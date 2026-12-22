"""The languages PDFGlot can translate, and what is special about each of them."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files

HAN = r"\u3400-\u9fff\uf900-\ufaff"


@dataclass(frozen=True)
class Language:
    code: str
    name: str  # English name, for the first prompt and for messages
    prompt_name: str  # name in the Chinese prompts
    han: bool  # written with Chinese characters
    fonts: str  # font files in the folder "fonts"
    # Unwanted words of a related language: pattern to replacement
    words: dict[str, str] = field(default_factory=dict)


LANGUAGES = {
    language.code: language
    for language in (
        Language("en", "English", "英语", False, "NotoSansTC"),
        Language(
            "zh-TW",
            "Traditional Chinese (Taiwan)",
            "台灣繁體中文",
            True,
            "NotoSansTC",
            # Words that models trained on Simplified Chinese use. Only words that cannot mean
            # something else here; the patterns keep 文字節點, 室內存放 and 文字段落 as they are.
            {
                "寄存器": "暫存器",
                "總線(?![長路])": "匯流排",
                "(?<!文)字節(?!點)": "位元組",
                "比特(?!幣)": "位元",
                "(?<!文)字段(?!落)": "欄位",
                "(?<!室)內存(?![放在])": "記憶體",
                "芯片": "晶片",
                "(?<!連)接口": "介面",
                "(?<!連)串行(?!為)": "序列",
                "軟件": "軟體",
                "硬件": "硬體",
                "默認": "預設",
                "窗口": "視窗",
                "數組": "陣列",
                "線程": "執行緒",
                "打印": "列印",
            },
        ),
        Language("zh-CN", "Simplified Chinese", "简体中文", True, "NotoSansSC"),
    )
}


@cache
def letters_for(code: str) -> dict[int, str]:
    """For ``str.translate``: letters of other ways to write Chinese that have one equivalent.

    The list for Taiwan is made from tables of OpenCC. It has none of the letters that are also
    used in Taiwan, and none with several equivalents, such as 发 for both 發 and 髮.
    """
    file = files("pdfglot") / "letters" / f"{code}.txt"
    if not file.is_file():
        return {}
    return {ord(line[0]): line[1] for line in file.read_text(encoding="utf-8").splitlines()}


# Pairs that were tried on real documents
TESTED = {("en", "zh-TW"), ("zh-CN", "zh-TW")}


def has_han(text: str) -> bool:
    """Whether there are Chinese letters in the text."""
    return bool(re.search(f"[{HAN}]", text))


def is_han(text: str) -> bool:
    return bool(re.fullmatch(rf"[{HAN}，。、；：？！（）「」《》]", text))
