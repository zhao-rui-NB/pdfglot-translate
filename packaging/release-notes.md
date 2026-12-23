把英文 PDF datasheet、技術文件和論文翻成繁體中文，並保留原本的排版。

## 這一版的改變

- **搜尋：** 左邊新增放大鏡，可以同時在原文和譯文裡找字，並在頁面上標出來。也可以按 Ctrl+F。
- **目錄：** 目錄的標題也會翻譯，編號、點線、頁碼和連結留在原位。
- **公式：** 分數公式整塊保留原樣，不會再拆開重排。V 加上小的 DD 這類名稱，在譯文裡也會保留下標。
- **版本號：** 在「設定」的最下面。
- **修正：** 測試連線、重新整理模型或改設定時，畫面會停在原本的位置，不會再跳回開頭。程式遇到一次意外的錯誤後，畫面也會繼續更新。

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

- **AI 會翻錯。** 重要的數值和規格，請一定要對照原文。
- **句子裡的次方可能會消失。** 有些 PDF 的 2¹⁵ 在譯文裡會變成 2。
- **Mac 和 Linux 版是測試版。** 它們通過了自動測試，但還沒有人搭配真正的 LM Studio 用過。
- 雲端服務只用模擬的伺服器測試過。
- 掃描或拍照的 PDF 沒有文字，不能翻譯。
- 只測試過翻成繁體中文，介面也只有繁體中文。

[使用說明](https://github.com/zhao-rui-NB/pdfglot-translate/blob/vVERSION/desktop/README.md)，[文字辨識的規則和限制](https://github.com/zhao-rui-NB/pdfglot-translate/blob/vVERSION/docs/rules.zh-TW.md)，[回報問題](https://github.com/zhao-rui-NB/pdfglot-translate/issues)
