把英文 PDF datasheet、技術文件和論文翻成繁體中文，並保留原本的排版。

## 這一版的改變

- **公式：** 夾在句子裡的分數、根號、求和符號和次方會整組跟著句子搬動，比較不會散開。更多獨立公式會整塊保留原樣。算式裡有搬不走的符號時，整段保留原文，符號不會壓在中文上。
- **分欄和分段：** 先看整頁的空白分出左右欄，再組成行和段落，所以靠得很近的兩欄、圖說和旁邊的內文比較不會混在一起。表格裡每行有自己的數值時，不會再合併成一段。先認出一段一段的內文，再找表格和圖片，圖旁邊的說明文字比較不會漏翻。後面還有空位就換行的短句，也不會再接在一起。「代號：意思」的清單一行一段，一句話也不會只翻一半。
- **名稱和單位：** 更多名稱保留下標和上方的橫線。「0 V」這類數值不會再少掉單位。
- **排版：** 圖說、表名和多行標題保持置中或靠右，Note、Caution 後面的文字對齊原本的欄位。
- **符號：** 有些 PDF 的 µ 會變成 m（300 µs 變成 300 ms），現在會讀出正確的符號。方框、圓點等特殊字型的符號保留原樣，圖裡直排的字不會混進句子。
- **全大寫的名稱：** PULL、FIFO 這類全大寫的字保留英文，標題和目錄也一樣。
- **長段落：** 整段翻譯沒通過檢查時，會改成一句一句翻，比較少留下整段英文。
- **語言：** 現在只支援把英文翻成繁體或簡體中文，不用再選原文語言。打開不是英文的 PDF 時會提醒。
- **程式碼和表格：** 認得更多種等寬字型，程式碼不會再被翻譯。論文裡只有橫線的表格和演算法會整塊保留原樣。
- **圖層：** 有些 PDF 把整頁放在一個圖層裡，以前會整份沒翻，現在可以翻譯。
- **隱藏的字：** 被色塊蓋住，或和其他文字重疊而看不見的字，不會再跑出來。
- **修正：** 有些 PDF 翻譯完存檔時會發生錯誤，現在可以正常存檔。

![PDFGlot 的畫面，左邊是原文，右邊是譯文](https://raw.githubusercontent.com/zhao-rui-NB/pdfglot-translate/vVERSION/docs/images/desktop.png)

## 要下載哪一個？

| 你的電腦 | 下載 |
| --- | --- |
| Windows 10、11 | [安裝版](https://github.com/zhao-rui-NB/pdfglot-translate/releases/download/vVERSION/PDFGlot-VERSION-windows-setup.exe)（一般使用者選這個） |
| Windows 10、11，不想安裝 | [免安裝版](https://github.com/zhao-rui-NB/pdfglot-translate/releases/download/vVERSION/PDFGlot-VERSION-windows-portable.zip)，解壓縮後打開 `PDFGlot.exe` |
| Mac，Apple 晶片（M1 以後），macOS 15 以上 | [mac-apple.dmg](https://github.com/zhao-rui-NB/pdfglot-translate/releases/download/vVERSION/PDFGlot-VERSION-mac-apple.dmg) |
| Mac，Intel，macOS 15 以上 | [mac-intel.dmg](https://github.com/zhao-rui-NB/pdfglot-translate/releases/download/vVERSION/PDFGlot-VERSION-mac-intel.dmg) |
| Linux x64，Ubuntu 22.04 或更新的系統 | [AppImage](https://github.com/zhao-rui-NB/pdfglot-translate/releases/download/vVERSION/PDFGlot-VERSION-linux-x64.AppImage) |

不用先裝 Python。Mac 可以在左上角的蘋果選單「關於這台 Mac」看是哪一種晶片。

## 還需要一個 AI 模型

PDFGlot 負責 PDF 和排版，翻譯交給 AI 模型。第一次打開時，會一步一步帶你準備，有兩種選擇：

- **用自己的電腦：** 安裝免費的 [LM Studio](https://lmstudio.ai)，再下載推薦的 Hy-MT3 1.8B 模型（1.9 GB）。文件內容不會傳到網路上。
- **用雲端服務：** 填入 API 網址和金鑰。文件的文字會傳給那個服務，也可能要付費。

## 第一次打開

程式沒有付費的數位簽章，所以系統會提醒你：

- **Windows：** 按「其他資訊」，再按「仍要執行」。
- **Mac：** 打開 dmg，把 PDFGlot 拖到「應用程式」，再打開它。看到警告後按「完成」，到「系統設定」的「隱私權與安全性」，往下找到 PDFGlot，按「強制打開」。
- **Linux：** 在檔案的「內容」裡打開執行權限，或執行 `chmod +x PDFGlot-VERSION-linux-x64.AppImage`，再點兩下打開。

## 使用前請知道

- **重要的數值、表格和算式，請一定要對照原文。** AI 偶爾會把單位或否定的意思翻錯，例如漏掉「不」。
- **複雜的頁面排版可能出錯。** 我們從 28 份沒有直接用來開發的 PDF 裡，逐頁看了 74 頁譯文的畫面，大約每 7 頁有 1 頁有嚴重的問題，例如兩欄混在一起，或算式被譯文蓋住。另外有 3 頁整頁沒有翻譯，沒有算在內。
- **不確定的地方會保留英文**，例如有特殊符號的算式，和分不清欄位的表格。
- **句子裡的次方可能會消失。** 有些 PDF 的 2¹⁵ 在譯文裡會變成 2。
- **Mac 和 Linux 版是測試版。** 它們通過了自動測試，但還沒有人搭配真正的 LM Studio 用過。
- 雲端服務只用模擬的伺服器測試過。
- 掃描或拍照的 PDF 沒有文字，不能翻譯。
- 只測試過翻成繁體中文，介面也只有繁體中文。

[使用說明](https://github.com/zhao-rui-NB/pdfglot-translate/blob/vVERSION/desktop/README.md)，[文字辨識的規則和限制](https://github.com/zhao-rui-NB/pdfglot-translate/blob/vVERSION/docs/rules.zh-TW.md)，[回報問題](https://github.com/zhao-rui-NB/pdfglot-translate/issues)
