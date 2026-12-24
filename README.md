<h1>
  <img src="docs/images/readme-zh.svg" alt="PDFGlot" width="640">
</h1>

用自己電腦上的 AI 模型，把英文 PDF datasheet 和技術文件翻成繁體中文，並保留原本的排版。

**[下載 App](https://github.com/zhao-rui-NB/pdfglot-translate/releases/latest)**（Windows、macOS、Linux）｜[English](README.en.md)

![左邊是英文原文，右邊是翻譯後的同一頁](docs/images/demo.png)

這是用 [examples/demo.pdf](examples/demo.pdf) 實際翻譯的結果，沒有人工修改。小型模型仍會出錯：圖中 RATE 說明的「較高的電壓」，原文其實是「較高的測量頻率」。

> **使用前請知道：** 重要的數值、表格和算式，請一定要對照原文。譯文偶爾會把單位或否定的意思翻錯（例如漏掉「不」），複雜的頁面排版也可能出錯，見[目前的限制](#目前的限制)。

## 翻譯前後對照

左邊是原文，右邊是譯文。以下都是用自己電腦上的 `hy-mt3-1.8b` 模型實際翻譯的結果，沒有人工修改。頁面由[程式](examples/make_samples.py)產生，內容是虛構的。

**暫存器表格：** 只翻譯說明，位元、名稱和數值不動。

![暫存器表格的原文和譯文](docs/images/sample-registers.png)

**句子裡的程式碼：** 灰底、粗體和連結跟著句子移到正確的位置。

![內文的原文和譯文](docs/images/sample-text.png)

<details>
<summary>更多：雙欄論文、程式碼區塊</summary>

![雙欄論文的原文和譯文](docs/images/sample-paper.png)

![程式碼區塊的原文和譯文](docs/images/sample-code.png)

</details>

## 特色

- **排版不變：** 只替換文字。圖片、線條、表格和程式碼沿用原檔，不重新繪製。
- **左右對照：** 左邊原文，右邊譯文。也可以只輸出譯文。
- **適合 datasheet：** 表格只翻譯說明的句子，暫存器名稱、數值和單位保持原樣。目錄只翻標題，點線、頁碼和連結不動。
- **會檢查譯文：** 少了數字或名稱時會重翻，再不行就保留原文，並列在報告裡。
- **詞彙表：** 可以指定專業用語的翻法。
- **中斷後接著翻：** 再執行一次同樣的指令，就會從停下的地方繼續。
- **在自己的電腦上執行：** 使用 LM Studio 時，文件內容不會傳到網路上。

## 安裝指令版

只想用視窗操作的話，直接看[桌面 App](#桌面-app)，不用做這一段。

需要 [Python](https://www.python.org/downloads/) 3.11 以上和 [Git](https://git-scm.com/)。

```
git clone https://github.com/zhao-rui-NB/pdfglot-translate.git
cd pdfglot-translate
python -m venv .venv
```

啟用虛擬環境。Windows：

```
.venv\Scripts\activate
```

如果 PowerShell 顯示「已停用指令碼執行」，先執行 `Set-ExecutionPolicy -Scope Process RemoteSigned`，它只影響目前這個視窗。

Linux、macOS：

```
source .venv/bin/activate
```

安裝：

```
pip install .
```

以後每次開新的終端機，都要先啟用虛擬環境。

## 開始使用

1. 安裝 [LM Studio](https://lmstudio.ai)，下載並載入一個翻譯模型。我們測試的是 Tencent 的 `hy-mt3-1.8b`（Q8_0）。
2. 在 LM Studio 的 Developer 頁面啟動伺服器，連接埠用預設的 1234。
3. 翻譯範例：

```
pdfglot translate examples/demo.pdf
```

完成後，`examples` 資料夾會多出兩個檔案：`demo.zh-TW.pdf` 是左右對照的譯文，`demo.zh-TW.report.md` 是報告，列出沒有翻成的段落。

## 桌面 App

![桌面 App：左邊原文，右邊譯文，最右邊可以修改](docs/images/desktop.png)

左右對照原文和譯文，點一段就能修改、重翻或保留原文。可以同時在原文和譯文裡搜尋，找到的字會標在頁面上。可以同時開好幾份文件，進度會自動儲存。支援 Windows、macOS 和 Linux，不用先裝 Python。到 [Releases](https://github.com/zhao-rui-NB/pdfglot-translate/releases/latest) 下載，那裡也寫了要選哪個檔案、第一次怎麼打開。macOS 和 Linux 版還是測試版。

也可以從原始碼執行。安裝好指令版以後，在同一個虛擬環境裡再執行：

```powershell
pip install -e ./desktop
pdfglot-desktop
```

第一次打開時，會一步一步帶你準備模型：找到 LM Studio、下載推薦的模型，或改用雲端服務。更多說明在 [desktop/README.md](desktop/README.md)。

## 指令

| 指令 | 用途 |
| --- | --- |
| `pdfglot translate 檔案.pdf` | 翻譯 |
| `pdfglot inspect 檔案.pdf` | 用顏色標出哪些會翻譯、哪些保持原樣，不需要模型 |
| `pdfglot roundtrip 檔案.pdf` | 移除文字再寫回去，比對畫面，用來測試這份 PDF 能不能處理 |

三個指令都可以加上 `--pages 8-10,21` 選擇頁數，用 `-o 輸出.pdf` 指定輸出的檔名。原檔不會被修改，已有的檔案也不會被覆蓋。

`translate` 的其他選項：

| 選項 | 說明 | 預設 |
| --- | --- | --- |
| `--glossary 詞彙表.csv` | 每行一個原文詞和譯文，例如 `register,暫存器`。範例在 [examples/glossary.csv](examples/glossary.csv) | 無 |
| `--mode translated` | 只輸出譯文，不要左右對照 | `bilingual` |
| `--target` | 翻成繁體中文 `zh-TW` 或簡體中文 `zh-CN` | `zh-TW` |
| `--model` | 伺服器上有好幾個模型時，指定要用哪一個 | 唯一的文字模型 |
| `--url` | 改用其他 OpenAI 相容的伺服器。文件的文字會傳到那個伺服器 | `http://127.0.0.1:1234/v1` |
| `--workers` | 同時送出幾段文字，可以填任何數量，例如 `--workers 8` | 自動：照 LM Studio 載入模型時的並行設定。其他伺服器問不到，先用 4 |

## 中斷後接著翻

翻譯途中按 Ctrl+C、關機或伺服器中斷時，已經翻好的段落會留在輸出位置旁的 `.pdfglot-progress.jsonl` 檔案。再執行一次同樣的指令就會接著翻。如果換了模型、語言或詞彙表，會重新翻譯。

這個檔案含有譯文內容，順利完成後會自動刪除。不打算繼續時，可以自己刪掉。

伺服器忙碌或暫時斷線時，程式會自動重試。連續失敗太多次才會停下來，並保留進度。

## 使用需要金鑰的伺服器

LM Studio 預設不需要金鑰，可以跳過這一段。

使用其他 OpenAI 相容的服務時，用 `--url` 指定網址，用 `--model` 指定模型：

```
pdfglot translate 檔案.pdf --url https://服務的網址/v1 --model 模型名稱
```

伺服器要求金鑰時，程式會請你輸入。輸入時畫面不會顯示，金鑰也不會存檔。不想每次輸入的話，可以設定環境變數 `PDFGLOT_API_KEY`。請不要把金鑰寫進指令或專案檔案。

**使用雲端服務時，文件的文字會傳到那家公司，也可能要付費。** 有保密限制的文件請用自己電腦上的模型。

## 運作方式

1. 讀取每個字的位置、字型和顏色。
2. 分辨段落、標題、清單、表格、程式碼和圖片。
3. 把要翻譯的段落交給模型，再檢查數字、名稱和格式。
4. 只移除已翻好的原文，在同一個位置寫上譯文。
5. 比對前後畫面，確認其他地方沒有改變。

判斷靠的是文字位置、字型和線條，沒有針對特定廠商或文件的規則。怎麼一步一步決定要不要翻譯，請看[流程圖](docs/flow.zh-TW.md)。完整的[判斷規則與限制](docs/rules.zh-TW.md)也都有列出來。

## 目前的限制

- **複雜的頁面會出錯：** 我們另外找了 28 份沒有直接用來開發的 PDF，逐頁看了 74 頁譯文的畫面，大約每 7 頁有 1 頁的問題嚴重到會影響閱讀，例如左右兩欄或表格的兩列混在一起、算式被譯文蓋住。另外有 3 頁整頁沒有翻譯，沒有算在內。小問題更常見，例如少翻一段，或位置稍微跑掉。
- **不確定時保留英文：** 算式裡有搬不動的符號、表格的句子接不起來時，整段會留英文。
- **沒有 OCR：** 掃描的 PDF 無法翻譯。
- **沒有框線的表格：** 看得出是表格時整個保留原文，認不出來時會被當成一般文字翻譯。
- **測試範圍：** 翻譯品質只在 Windows 11、Python 3.11 和上面那個模型測試過，使用 115 份 PDF，包括 datasheet、應用說明、論文和標準文件。每份只抽查一部分頁面，沒有全部翻譯過。macOS 和 Linux 只跑過自動測試。
- **雲端服務：** 金鑰和自動重試只用模擬的伺服器測試過，還沒有連過真正的雲端服務。
- **語言：** 只能翻英文。翻成繁體中文測試過，翻成簡體中文可以執行，但沒有測試。
- **報告：** 報告和標色圖上的說明只有中文。

遇到排版錯誤時，歡迎開 issue，並附上頁碼和 `pdfglot inspect` 的結果。請不要上傳有保密限制的文件。

## 開發

```
pip install -e .[dev]
pytest
ruff check .
```

程式架構在 [docs/architecture.md](docs/architecture.md)。改了辨識或判斷的方法時，請同時更新[流程圖](docs/flow.zh-TW.md)和[判斷規則](docs/rules.zh-TW.md)；忘記更新流程圖時，測試會提醒。請不要把原廠 PDF 加進專案，測試會自己產生 PDF。

需要長文件來測速度或試排版時，可以用程式產生，頁數自己決定：

```
python examples/make_samples.py 300 long.pdf
```

找出譯文頁面上可疑的地方，例如文字重疊、公式被改動、上下標不見。第二行不用模型，用假的譯文檢查整個資料夾：

```
python tools/find_faults.py 原文.pdf 譯文.pdf --pictures 圖片資料夾
python tools/try_layout.py PDF資料夾 結果資料夾 --most 40 --pictures
```

README 的對照圖也是用這些頁面做的，做法寫在 [examples/make_pictures.py](examples/make_pictures.py)。

產生的文件會輪流使用 7 種排版：封面和目錄、文章、兩欄論文、暫存器表格、程式碼、方塊圖和電氣特性表、橫向表格。每頁的句子和數字都不同，內容全是虛構的，可以自由分享。這些頁面只用 PDF 內建的字型，比真實文件單純，所以發布前仍要用真實的 PDF 抽查。

## 授權

程式採用 [MIT](LICENSE)。內附的 Noto Sans TC 和 SC 字型採用 [SIL Open Font License](src/pdfglot/fonts/OFL.txt)。把簡體字換成正體字的[對照表](src/pdfglot/letters/zh-TW.txt)取自 OpenCC，採用 [Apache-2.0](src/pdfglot/letters/LICENSE.txt)。
