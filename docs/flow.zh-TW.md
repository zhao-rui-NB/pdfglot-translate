# 流程圖：程式怎麼判斷要不要翻譯

這裡用四張圖說明一段文字從 PDF 讀出來，到寫上中文的過程。每條規則的細節和限制在[判斷規則與限制](rules.zh-TW.md)。

| 顏色 | 意思 |
| --- | --- |
| 綠色 | 翻成中文 |
| 灰色 | 照規則保留英文，這是正常結果 |
| 紅色 | 應該翻，但是沒有成功，所以退回英文 |
| 藍色六角形 | 判斷 |

## 1. 一段文字的完整流程

```mermaid
flowchart TD
    read["讀進一頁<br/>每個字的位置、字型和顏色<br/>reader.py"] --> regions["依整頁的空白分出左右欄<br/>再在每一欄裡把字組成行<br/>columns.py、lines.py"]
    regions --> prose["先認出內文：連續幾行句子<br/>表格、圖片和換行都以它為準<br/>columns.py"]
    prose --> safe{{"這一頁能安全修改嗎？"}}
    safe -- 不能 --> page["整頁保持原樣<br/>原因列在報告"]
    safe -- 能 --> want{{"這段文字該翻譯嗎？<br/>analyze.py"}}
    want -- 不該翻 --> keep["照規則保留英文<br/>model.py 的 Keep"]
    want -- 該翻 --> ask["請模型翻譯<br/>translate.py、client.py"]
    ask -- 伺服器沒有回答 --> back["退回英文<br/>列在報告，請人查看"]
    ask --> check{{"譯文通過檢查嗎？<br/>answers.py"}}
    check -- 沒過，換方法再問 --> ask
    check -- 都試過仍沒過 --> back
    check -- 通過 --> fit{{"放得進原本的位置嗎？<br/>最多縮到 85%"}}
    fit -- 放不下 --> back
    fit -- 放得下 --> write["擦掉英文，寫上中文<br/>writer.py"]
    write --> compare["比對前後畫面，再寫報告<br/>check.py、report.py"]
    class safe,want,check,fit ask
    class page,keep keep
    class back fail
    class write ok
    classDef ask fill:#dbeafe,stroke:#1766c2,color:#10243a
    classDef keep fill:#e5e7eb,stroke:#6b7280,color:#1e2329
    classDef fail fill:#fbdcdc,stroke:#b3261e,color:#4a0f0b
    classDef ok fill:#d3f0dd,stroke:#1f8a4c,color:#0d3a20
```

## 2. 哪些要翻，哪些不翻

由上往下問，第一個答「是」的就決定結果。全部都不是，才送去翻譯。圖裡把相近的問題合在一起，每一題的順序和認法在圖下面的表。

```mermaid
flowchart TD
    seen{{"看不見，或是轉向的字？"}} -- 是 --> k1["不碰"]
    seen -- 否 --> place{{"在頁首、頁尾、<br/>程式碼、演算法或圖片裡？"}}
    place -- 是 --> k2["保留英文"]
    place -- 否 --> table{{"在有框線的表格裡？"}}
    table -- 是 --> cells["一格一格判斷，看第 3 張圖"]
    table -- 否 --> contents{{"是目錄的一行嗎？<br/>標題、點線或空白、頁碼"}}
    contents -- 是 --> title["只拿標題往下判斷<br/>編號、點線和頁碼留著"]
    title --> content
    contents -- 否 --> fraction{{"是獨立的分數公式嗎？<br/>橫線的上下都有字，<br/>而且不在句子裡"}}
    fraction -- 是 --> k6["整塊保留原樣"]
    fraction -- 否 --> columns{{"像沒有框線，<br/>或只有橫線的表格？"}}
    columns -- 是 --> k3["保留英文<br/>無法確定欄位"]
    columns -- 否 --> join["剩下的字接成一段一段<br/>中間隔著表格線，或旁邊各有<br/>一個數值的字不接在一起<br/>「代號：意思」一行一段<br/>上一行後面還有空位，也不接<br/>句子裡的分數、根號、求和算一個字<br/>以下每一段分開判斷"]
    join --> content{{"只有公式、代號、<br/>商標或指令的寫法？"}}
    content -- 是 --> k4["保留英文"]
    content -- 否 --> language{{"不是英文，<br/>或太多字認不出來？"}}
    language -- 是 --> k5["保留英文"]
    language -- 否 --> signs{{"有算式的線或小字<br/>沒辦法跟著句子搬嗎？"}}
    signs -- 是 --> k7["整段保留英文"]
    signs -- 否 --> yes["送去翻譯，看第 4 張圖"]
    class seen,place,table,contents,fraction,columns,content,language,signs ask
    class k1,k2,k3,k4,k5,k6,k7 keep
    class yes ok
    classDef ask fill:#dbeafe,stroke:#1766c2,color:#10243a
    classDef keep fill:#e5e7eb,stroke:#6b7280,color:#1e2329
    classDef ok fill:#d3f0dd,stroke:#1f8a4c,color:#0d3a20
```

報告裡會寫出保留的原因，依照上面的順序：

| 報告上的原因 | 怎麼認出來 | 程式 |
| --- | --- | --- |
| （不列出） | 被蓋住或看不見的字。重畫會讓它跑出來。拿掉以後畫面沒有改變，就是看不見。被色塊蓋住或和別的字重疊時，單獨畫一次再判斷。文件有預設隱藏的圖層時，圖層裡的字也不碰 | `document.py` 的 `visible_glyphs` |
| 旋轉的文字 | 例如直著放的側邊文字 | `analyze.py` 的 `analyze` |
| 頁首或頁尾 | 在最上或最下 9%，有頁碼或前後頁重複 | `analyze.py` 的 `find_margins` |
| 程式碼或終端輸出 | 等寬字，也就是每個字母一樣寬；或「Algorithm 1」標題下方，兩條橫線之間的演算法 | `reader.py` 的 `has_one_width`，`analyze.py` 的 `find_backgrounds`、`find_ruled`、`find_code_lines` |
| 表格 | 框線圍出至少兩格。上下的橫線伸得比格子遠時，左右沒有直線的欄位也算 | `analyze.py` 的 `find_tables` |
| 圖片或圖中文字 | 在圖片範圍內，或在 6 個以上靠近的圖形裡。圖形被裁掉的部分不算，範圍裡的內文（連續幾行句子）也不算 | `analyze.py` 的 `find_figures` |
| 目錄裡不用翻譯的部分 | 標題和頁碼中間有 5 個以上連續的點，或至少 5 行標題的右邊有對齊、由小到大的頁碼。只留點線和頁碼，標題會翻 | `contents.py` 的 `find_entries` |
| 公式 | 分數：一條短橫線（或等號後面的一排減號）的上下各有一段置中的字，而且整塊裡有 =、×、< 等符號或下標。左右兩邊同高的部分算同一個公式。夾在句子裡的不算，那種會跟著句子搬動 | `formulas.py` 的 `find_formulas` |
| 可能是表格，無法確定欄位 | 至少兩列，每列有三段以上分開的文字，內文和段落旁邊的公式不算；或三條以上切齊的橫線之間都是短文字，這種會比圖片先判斷，其中的說明欄會一格一格翻譯。一格的字換到下一行，或上一行的字接到這一行時，那一行也一起保留，不會只翻半句 | `analyze.py` 的 `find_aligned_columns`、`find_ruled` |
| 公式 | 只有一行時：數學字型，或有 =、≤ 等符號而沒有普通單字，或有 ∑、∫ 而普通單字不到 3 個。緊貼著運算符號的名稱，以及 where、for、if、and 不算普通單字 | `markup.py` 的 `is_formula` |
| 只有編號或符號 | 例如單獨一個「1.」或「•」 | `analyze.py` 的 `_text_block` |
| 只有編號、代號或符號 | 例如 RW、GPIO25、PA2/TX/SCK、rxd，或單獨一個全大寫的字，例如 PULL。同一頁的標題都用大寫，或那個字有 -TION、-ABLE 這類英文字尾時不算。目錄或大標題裡小寫開頭的一個字，例如 mstatus，也是代號 | `markup.py` 的 `has_words`、`lone_names`，`analyze.py` 的 `find_names` |
| 商標或版權標示 | 例如 © 開頭的短行 | `markup.py` 的 `is_notice` |
| 指令的寫法 | 有待填的位置，例如 `git clone <address>`；或只有演算法的關鍵字，例如 end for | `markup.py` 的 `is_syntax` |
| 不是英文 | 中文字的數量超過英文單字的兩倍 | `analyze.py` 的 `_text_block` |
| 有無法辨識的字元 | 平均每 10 個詞超過 1 個 | `analyze.py` 的 `_text_block` |
| 公式 | 段落裡有搬不走的算式符號：穿過文字的線、剛好蓋住一個字的橫線、下面有分母的橫線，或自成一行的小字。畫在同一個圖形裡的幾條線分開看。註解前面的編號、底線（下面沒有分母的）和清單符號裡的線不算 | `analyze.py` 的 `find_leftovers` |
| 名稱或公式，模型沒有更動 | 問過模型才知道，看第 4 張圖 | `answers.py` 的 `is_unchanged` |

## 3. 表格一格一格判斷

說明會翻，名稱和數值不翻。「普通單字」不含數字、底線或連續大寫。

```mermaid
flowchart TD
    cells["找出表格的每一格<br/>跨頁時最後一列可以沒有底線"] --> sure{{"這一格的範圍可靠嗎？<br/>框線沒有穿過文字，<br/>同一行沒有並排好幾段字"}}
    sure -- 不可靠 --> k1["整格保留英文<br/>硬翻可能會蓋到隔壁"]
    sure -- 可靠 --> sentence{{"這一格裡有句子嗎？<br/>至少 5 個普通單字，<br/>而且有 the、of、is 這類小字"}}
    sentence -- 沒有 --> column{{"是說明欄裡的短說明嗎？<br/>同欄 1/3 以上的格子有句子：滿 3 個普通單字<br/>同欄至少一格有句子：滿 5 個普通單字"}}
    column -- 不是 --> k2["整格保留英文<br/>例如 RW、0x0、Reserved"]
    column -- 是 --> part
    sentence -- 有 --> part{{"這一段有 2 個以上普通單字嗎？<br/>同一格的每一段分開看"}}
    part -- 沒有 --> k3["這一段保留英文"]
    part -- 有 --> yes["送去翻譯<br/>譯文只能放在原本的格子裡"]
    class sure,sentence,column,part ask
    class k1,k2,k3 keep
    class yes ok
    classDef ask fill:#dbeafe,stroke:#1766c2,color:#10243a
    classDef keep fill:#e5e7eb,stroke:#6b7280,color:#1e2329
    classDef ok fill:#d3f0dd,stroke:#1f8a4c,color:#0d3a20
```

一句話從一行接到下一行，而其中一行不翻時，整句都保留英文。每一行各有一格，或表格沒有直線時也一樣。各欄靠得很近、整列看起來像一行時，先分成各欄，再看哪一欄的句子接到下一行。只有同一格的最後一個字自成一行時，會跟著一起翻。

程式在 `analyze.py` 的 `open_rows`、`find_descriptions` 和 `markup.py` 的 `is_sentence`。

## 4. 怎麼算翻譯成功

檢查都過，而且放得進原位，才算成功。

```mermaid
flowchart TD
    known{{"以前翻過，現在仍合格嗎？"}} -- 是 --> fit
    known -- 不是 --> code{{"整段都是代號嗎？<br/>例如 GPIO24"}}
    code -- 是 --> k1["保留英文，不問模型"]
    code -- 不是 --> ask["用下一種問法問模型<br/>共 2 到 4 種"]
    ask -- 重試後仍沒有回答 --> f1["退回英文<br/>連續 5 段這樣就停下"]
    ask -- 有回答 --> tidy["整理標點，換掉簡體字和大陸用語，<br/>改正金額的單位"]
    tidy --> check{{"檢查都過嗎？"}}
    check -- 過了 --> terms{{"詞彙表的詞都用到了嗎？"}}
    terms -- 都用到，或沒有指定 --> fit{{"放得進原本的位置嗎？<br/>100%、95%、90%、85%"}}
    terms -- 沒用到，先留作備用 --> more
    check -- 沒過 --> more{{"還有沒用過的問法嗎？"}}
    more -- 有 --> ask
    more -- 沒有了 --> spare{{"有備用的譯文嗎？"}}
    spare -- 有 --> fit
    spare -- 沒有 --> same{{"兩次以上原樣傳回，<br/>而且不像句子嗎？"}}
    same -- 是 --> k2["保留英文<br/>當成名稱或公式"]
    same -- 不是 --> lost{{"漏掉了名稱、數字或金額嗎？"}}
    lost -- 沒有 --> split
    lost -- 有 --> hide["把漏掉的部分換成記號再問，<br/>翻完放回去"]
    hide -- 還是沒過 --> split{{"有兩個以上的句子嗎？"}}
    split -- 沒有 --> f2["退回英文"]
    split -- 有 --> single["一句一句翻，<br/>每句都要通過檢查"]
    single -- 有一句沒過 --> f2
    single -- 都過了 --> fit
    hide -- 過了 --> fit
    fit -- 放得下 --> done["寫上中文<br/>名稱的下標沿用原文的樣子"]
    fit -- 放不下 --> f3["退回英文"]
    class known,code,check,terms,fit,more,spare,same,lost,split ask
    class k1,k2 keep
    class f1,f2,f3 fail
    class done ok
    classDef ask fill:#dbeafe,stroke:#1766c2,color:#10243a
    classDef keep fill:#e5e7eb,stroke:#6b7280,color:#1e2329
    classDef fail fill:#fbdcdc,stroke:#b3261e,color:#4a0f0b
    classDef ok fill:#d3f0dd,stroke:#1f8a4c,color:#0d3a20
```

程式在 `translate.py` 的 `translate` 和 `answers.py` 的 `find_problem`。退回英文時，報告會寫出第一次沒過的原因：

| 報告上的原因 | 意思 |
| --- | --- |
| 模型沒有翻成中文 | 回答裡沒有中文字 |
| 譯文有簡體字 | 能確定的簡體字會先自動換掉，剩下的才算錯 |
| 譯文混入了日文 | 出現日文假名 |
| 譯文混入了給模型的說明 | 把我們問它的話也抄進來 |
| 譯文的格式標記不完整 | 粗體或連結的記號少了或多了 |
| 譯文的格式標記順序錯誤 | 記號都在，但是前後顛倒 |
| 譯文少了 … | 原文的數字、代號、大寫名稱，或數字後面的單位（0 V 的 V）不見了 |
| 譯文多了數字 … | 出現原文沒有的數字 |
| 譯文的金額不對 | 例如 2.5 billion 沒有寫成 2.5 十億，或 NT$ 變成美元 |
| 只翻譯了一部分 | 連續四個以上的英文單字和原文一樣 |
| 譯文長度異常 | 比原文的 3 倍再加 20 個字還長 |
| 譯文混入了下一段的內容 | 短標題會附上同一欄的下一段（目錄附上前後各 3 個標題）給模型參考，結果也翻了 |
| 字型缺少譯文裡的字 | 內建的中文字型沒有這個字 |
| 譯文放不進原本的位置 | 縮到 85% 還是放不下 |
| 模型伺服器沒有成功回答 | 連不上、逾時，或伺服器拒絕 |

程式只檢查看得出來的東西，看不懂句子的意思。例如「打開輸出」翻成「關閉輸出」，檢查全部會過。重要的數值和動作仍要對照原文。

## 規則有改的時候

圖是 [Mermaid](https://mermaid.js.org) 文字，GitHub 會直接畫出來，所以可以和程式一起修改。

`tests/test_flow.py` 會發現判斷規則的程式有變動。這時請看完上面的圖和表，把過時的地方改掉，再把下面這一行換成測試顯示的新值。

<!-- rules: bf6cdf39d8c2738e -->
