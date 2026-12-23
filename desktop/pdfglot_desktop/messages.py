"""The messages of the core in Chinese. Unknown ones are shown as they are."""

from __future__ import annotations

import re

MESSAGES = {
    r"no answer from (\S+).*": r"連不上模型伺服器 \1。請打開 LM Studio 並啟動伺服器。",
    r"stopped after (\d+) failed requests: (.*)": r"連續 \1 次沒有成功，先停下來了。\2",
    r"choose a model with --model \(available: none\)": "沒有載入文字模型，請先在 LM Studio 載入。",
    r"choose a model with --model .*": "伺服器上有好幾個模型，請到「翻譯設定」選一個。",
    r"the server needs an API key.*": "這個伺服器需要 API 金鑰，請到「翻譯設定」填寫。",
    r"the server did not accept the API key": "伺服器不接受這個 API 金鑰，請到「翻譯設定」檢查。",
    r"the API key contains .*": "API 金鑰裡有空格或不能使用的字元。",
    r"the account has no credit left.*": "這個帳號的額度用完了。",
    r"the server has no list of models.*": "伺服器沒有提供模型清單，請到「翻譯設定」輸入名稱。",
    r"the server sends requests to another address.*": "伺服器網址不正確，它把要求轉到別的地方。",
    r"the server sent an answer that is not understood": "看不懂伺服器的回答，請檢查網址。",
    r"the model server refused the request \((\d+)\): (.*)": r"模型伺服器拒絕了要求（\1）：\2",
    r"LM Studio could not download the model": "LM Studio 沒有下載完成，請到 LM Studio 看原因。",
    r"--url must start with .*": "伺服器網址要用 http:// 或 https:// 開頭。",
    r"--url must not contain .*": "伺服器網址裡不要放密碼或金鑰，請填在金鑰欄位。",
    r"file not found: (.*)": r"找不到檔案：\1",
    r"the file is password protected": "這個 PDF 有密碼保護，目前不能開啟。",
    r"the file cannot be read as a PDF.*": "這個檔案讀不出來，可能不是 PDF，或是已經損壞。",
    r"cannot understand the page range '(.*)', .*": r"看不懂頁數「\1」，請寫成像 8-10,21 這樣。",
    r"page range '(.*)' is outside this (\d+)-page file": r"這份文件只有 \2 頁，沒有「\1」。",
    r"cannot read the glossary (.*?): .*": r"詞彙表讀不出來：\1",
    r"every line of (.*) needs a term .*": r"詞彙表每一行都要有原文和譯文：\1",
    r".*Permission denied.*?'(.*)'": r"沒有權限寫入，或檔案正被其他程式開著：\1",
    r"a font uses a character encoding .*": "這頁的字型用了還不支援的編碼",
    r"the text could not be matched .*|the text positions could not be confirmed": (
        "這頁的文字位置無法確認，所以整頁保持原樣"
    ),
}  # fmt: skip


def in_chinese(text: str) -> str:
    text = " ".join(text.split())
    for pattern, chinese in MESSAGES.items():
        match = re.fullmatch(pattern, text)
        if match:
            # A message can contain another one
            return re.sub(
                r"\\(\d)", lambda m, found=match: in_chinese(found[int(m[1])] or ""), chinese
            )
    return text
