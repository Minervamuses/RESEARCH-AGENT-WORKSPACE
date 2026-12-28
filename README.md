# Research Agent

供個人研究使用的本地桌面工作區：開啟研究文件、與 agent 討論、對文件或對話逐段留言，再由 agent 依要求修改目前文件。對話、知識庫與產出保存在本地；模型及啟用的外部工具仍可能需要網路服務。

**文件編輯器只開啟目前研究專案內的 `.md`、`.markdown`、`.tex`。研究資料放在 WSL 檔案系統。**

## 環境與首次準備

支援的執行環境是 Linux。這套桌面選檔流程使用 Windows 上的 WSL／WSLg：Python、Node、Rust、Git 與後端都在 Linux 執行，Windows 只提供原生資料夾與檔案選擇視窗。WSL 須能呼叫 `powershell.exe` 與 `wslpath`。

本機驗證環境為 Ubuntu 24.04。建置使用的系統套件包括 `build-essential`、`pkg-config`、`libgtk-3-dev`、`libwebkit2gtk-4.1-dev`、`libssl-dev`、`librsvg2-dev`；請先備妥相應的 Linux 桌面建置環境。

在 **WSL terminal、workspace 根目錄**執行首次安裝：

```bash
conda env create -f app/env/env-app.yml
conda activate app
cd app
poetry install
cd desktop
npm ci
cd ../vendor/web-search-mcp
npm ci
npx playwright install chromium
npm run build
cd ../../..
```

已存在 `app` 環境時直接啟用，不必重新建立。Conda 管理 Python、Poetry、Node、Rust 與 Pandoc；Poetry 在這個環境內管理 Python 套件，專案已停用 Poetry 自建虛擬環境。

引用格式的預覽與匯出使用 Pandoc（`app/env/env-app.yml` 已列入）。在加入 Pandoc 之前建立的 `app` 環境，補裝一次即可：

```bash
conda install -n app -c conda-forge "pandoc>=3,<4"
```

網頁搜尋工具來自專案內附的 [Web Search MCP server](app/vendor/web-search-mcp/README.md)，agent 啟動時載入它的 `dist/index.js`。尚未 build 時 agent 仍會啟動，只是沒有網頁搜尋，log 會記錄缺少的路徑。

引用面板的「系上格式 Word」匯出使用專案內附的 [bime_word](app/vendor/bime-word/README.md) 1.1.5（依臺大生機系附件十七把 Markdown 轉成 Word）。它來自作者提供的 `bime_word-1.1.5.zip`（SHA-256 `66052fb91d5f9fbccff4b7eb98c3ea56779ec55192360e1772f8179e26303ab2`），原樣放在 `app/vendor/bime-word/`，不做修改，也不會被當成 agent 技能載入。它需要的 `python-docx` 與 `lxml` 已列在 `app/pyproject.toml`，`poetry install` 會安裝；Pandoc 沿用上面的 Conda 套件。檢查環境：

```bash
python app/vendor/bime-word/scripts/bime_word.py doctor
```

更新版本時，把新的 zip 解壓到空目錄並在其中執行 `sha256sum -c manifest.sha256`，通過後整個取代 `app/vendor/bime-word/`，再到該目錄執行一次 `sha256sum -c manifest.sha256`。

主模型與專案索引的資料夾摘要預設直接呼叫 Gemini API 的 `gemini-4-neon`，使用啟動 shell 繼承的 `GEMINI_API_KEY`，例如：

```bash
export GEMINI_API_KEY='你的金鑰'
python main.py
```

Neon 沒有免費層，金鑰所屬的 Google 專案必須是付費層。程式只讀 `GEMINI_API_KEY`，不會改用 `GOOGLE_API_KEY`。模型名稱以 `gemini:` 開頭時走 Gemini API，其他名稱（例如 `google/gemini-3.8-flash`）走 OpenRouter，需要 `OPENROUTER_API_KEY`。Extended 思考模式的其他角色仍使用 OpenRouter；預設是 Normal，只有手動切換才會啟用 Extended。

程式不會自動讀取 `.env`。模型設定在 [AgentConfig](app/agent/config.py)。專案索引另需可連線的 Ollama 與 `bge-m3` 模型，可用 `ollama pull bge-m3` 準備，用法見[專案索引](#專案索引)。

## 日常啟動

每次從 workspace 根目錄啟動：

```bash
conda activate app
python main.py
```

啟動器會使用正式版桌面程式；首次啟動，或桌面原始碼比執行檔新時，會先建置。它不會代替首次的 `poetry install`／`npm ci`。開發時可用 `python main.py --dev` 啟用即時重新載入；`--rebuild` 可強制重建正式版。

桌面開啟後自動啟動本地後端並顯示準備狀態，正常使用不需要再按 Start。Backend ready 表示本地連線就緒，尚未送出研究或模型請求。若啟動或環境檢查失敗，依畫面的錯誤與 `Retry start`、`Retry runtime check` 或 `Restart backend` 重試。

側欄的 Restart 用於重新載入已設定的 MCP servers、需要重啟的擴充管理流程，以及任何操作卡住的時候：只要後端存在就能按。有回合正在進行時會先詢問，確認後該回合存成中斷，之後可以重送。平常要停止回合請用 Stop。

### 中文輸入（WSLg，目前不支援）

桌面程式是 WSLg 顯示的 Linux 視窗，Windows 的輸入法（微軟注音、廠商輸入法等）不會送進這個視窗，所以目前只能輸入英數。曾嘗試讓啟動器自動接上 WSL 內的 IBus，但實機上整個視窗的鍵盤都沒有反應，已撤回；IBus 本身可正常組字，問題出在 IBus 與桌面視窗之間，尚待排查。

## 開啟專案、文件與對話

1. 按 **Choose project folder…**，在 Windows 原生視窗選取 WSL 資料夾，例如 `\\wsl.localhost\Ubuntu-24.04\home\你的帳號\research`。
2. 檢查畫面顯示的 Linux 專案路徑與 history directory。已有設定時按 **Open project**；首次設定時確認歷史位置，再按 **Initialize and open project**。專案的 `RESEARCH.md` 保存研究規則及對話歷史位置。**每次啟動程式後，首次成功開啟各專案會在背景自動更新[研究進度](#研究進度)，有新對話內容時可能產生模型費用。**
3. 在文件區右上方選單選 **Open file**，選取目前專案內的 `.md`、`.markdown` 或 `.tex`。編輯後以 **Ctrl+S** 保存。Windows 選取路徑會對應到原本的 Linux 文件，開啟與保存使用同一份實體檔案。編輯器字體預設 16px；游標在編輯器中時，**Ctrl+=** 放大、**Ctrl+-**（減號）縮小（每次 1px，範圍 10–28px），**Ctrl+0** 恢復 16px。縮放後的大小會記住，重開程式仍沿用。
4. 從側欄手動選取既有對話，或按 **New conversation** 建立新對話。

每次重新開啟程式都要手動選專案、文件與對話；既有歷史仍保留，但不自動回到上次位置。取消原生選檔視窗會保留目前文件與未送出的草稿。選檔視窗會開在程式前面並取得焦點；萬一 Windows 不讓它到前面，工作列會有「Research Agent: choose project folder」或「Research Agent: open document」按鈕，點它即可回到選檔視窗。

### 研究進度

開啟專案後，即可在最左側選 **Research Status** 查看專案根目錄的 `RESEARCH-STATUS.md`。不必先選對話。展開事項可查看對話標題、日期、回合、決議原話與被取代的決議。已放棄的事項收在清單末端。切換檢視、收合與展開都不會重新整理。

每次啟動程式後第一次開啟專案，有新回合時會在背景自動更新，側欄收合時也一樣。更新期間可以照常送訊息、改文件、切換對話，圖示右上角的綠點表示正在更新，紅點表示上次更新失敗。同一次啟動期間，切回已開過的專案、重啟後端或切換對話都不會再自動更新；面板會寫出還有幾個回合沒整理，按 **Refresh** 即可納入。

每整理完一批就存檔。按 **Cancel**、切換專案、關閉程式或中途失敗時，已完成的批次會保留，下次從還沒整理的回合繼續；進行中的那一批會作廢，但仍可能計費。單一批次最多等 3 分鐘。模型回傳的事項若引文不在你的訊息裡，只略過那一項，並在面板與更新紀錄註明。失敗但還能重試的回合先略過，重試成功後下次補讀；你自己停止的回合不會再等。

自動更新與 **Refresh** 都會使用設定的主模型。首次整理涵蓋該專案的所有既有對話，後續只處理各對話新完成的回合。長對話會分批送出，每批都可能產生費用。送出的資料包括使用者輸入、助理最終回覆、對話與回合識別資訊、標題、日期和已有的進度事項，以及你引用或留言的段落開頭（每段最多約 300 字）。必要時會回看同一對話的較早回合。工具輸出、中途訊息、摘要和其他專案文件不會另行送出。沒有新回合時不呼叫模型。請保留檔尾的資料區塊，它才是正式紀錄，上方的文字只是呈現。手動改過上方文字時不會自動更新；按 **Refresh** 會先把你改過的檔案備份成 `RESEARCH-STATUS.edited-<時間>.md`，再重新產生。

### 專案索引

輸入 `/index`，讓 agent 能依意思搜尋整個專案資料夾，不必你逐一指出檔名。

- 指令先比對檔案，列出新增、改過和已刪除的檔案，以及需要寫摘要的資料夾，**核准一次後才開始**。沒有變動時會直接說明，不寫入也不收費。
- 每個需要摘要的資料夾會送一個請求給主模型（**付費**），內容是最多 20 個檔名和其中 10 個檔案的第一行。只改檔案內容、沒有增減檔案時，不會重寫摘要。內文的索引用本機的 Ollama 計算，不外送。
- 收錄純文字檔，包含 `.md`、`.tex`、`.bib`、`.txt`、`.csv` 和程式碼，單檔上限 1 MB。**不支援 PDF 和 Word**。隱藏資料夾、可能含金鑰的檔案和對話資料夾不會收錄。
- 索引不會自動更新，檔案改過後再執行一次 `/index`。中途停止或失敗時，已完成的部分會保留，再執行一次就會接著做。
- 每個專案各有一份，放在 `<historyDirectory>/index`，刪掉後可以重建。沒有索引的專案，agent 不會看到搜尋工具。

### 側欄、可拖曳欄寬與編輯器輔助

- **最左側的圖示列** 可切換 **Conversations**（對話管理）、**Outline**（目前文件的大綱）與 **Research Status**（研究進度）。三種檢視都保留上方的品牌區與下方的後端狀態及 **Start／Restart／Shut down**。啟動時顯示展開的對話管理；成功開啟文件後自動切到該文件大綱，改開另一份文件時立即換成新文件大綱，切換專案清空文件時回到對話管理。點目前已選中的圖示會收合側欄（僅保留圖示列，主區佔滿寬度，收合期間品牌與後端控制會一併隱藏），再點任一圖示即展開。
- **大綱解析、跳轉與目前章節**：大綱從編輯器目前的原始碼即時算出（不寫回檔案、不進入 Agent context、不耗用 LLM token）：
  - **Markdown**（`.md`、`.markdown`）：辨識 ATX（`#`–`######`）與 Setext（`===`、`---`）標題並去除行內格式符號；排除 fenced／縮排程式碼區塊、HTML 註解、YAML front matter、引用區塊與清單項內的標題。
  - **LaTeX**（`.tex`）：辨識 `\part`、`\chapter`、`\section`、`\subsection`、`\subsubsection`、`\paragraph`、`\subparagraph`（含星號版與 `[短標題]{完整標題}`，顯示完整標題）；排除 `%` 註解、`verbatim`/`verbatim*`/`lstlisting`/`minted`/`comment` 環境、`\verb`/`\verb*` 與 `\newcommand`/`\renewcommand`/`\providecommand`/`\def` 巨集定義。
  - 點選標題會把編輯器游標移至該標題行並捲近頂端、聚焦編輯器，不改動文件、不破壞 Undo 歷史，也不建立文字選取。移動游標或捲動時會自動標出最內層的目前章節；若父節點已收合，則標示最近的可見祖先。
- **大綱鍵盤操作**：以 **Tab** 進入大綱樹後，可用 **↑／↓** 移動、**Home／End** 跳至首尾、**→** 展開或移至第一個子節點、**←** 收合或移至父節點、**Enter** 跳轉至該章節。按鍵僅在大綱取得焦點時生效，不影響編輯器、對話輸入框與中文輸入法組字。
- **可拖曳欄寬**：**側欄｜主區**與**文件｜對話**兩條直立邊界皆可用滑鼠左右拖曳或聚焦後以 **←／→／Home／End** 調整，**雙擊**邊界可恢復預設寬度。調整後的寬度會記住並在重開程式後沿用，窄視窗時自動依視窗夾限並隱藏對應邊界；不提供上下方向拖曳。
- **LaTeX 語法高亮與引用補全清單**：`.tex` 文件以本地打包的 LaTeX 語法規則上色（指令、章節、環境、註解、數學、引用、交叉引用與括號）。在文件編輯器輸入 Markdown 的 `[@`、`; @` 或 LaTeX 的 `\cite{`、`\citep{`、`\citet{`、`\textcite{`（含逗號後）會顯示書目 key 補全清單（Markdown 須以 `[` 或 `;` 開頭，單獨輸入 `@` 不會叫出清單）；按 **Esc** 關閉後繼續輸入或按 **Ctrl+Space** 皆可再次叫出，且一般論文內文不跳出字詞建議。
- **限制**：一次只開啟一份文件，大綱僅解析目前開啟的單一檔案；不遞迴展開 `\input{}`／`\include{}` 或自訂巨集，也不提供 LaTeX 編譯或 PDF 預覽。

### 單一工作流程（產品限制）

這是**單人本地學術寫作工具**。一次只操作**一個已開啟的研究專案、一個選取中的對話，以及一個進行中的研究工作回合**。可以保存許多專案和對話並依序切換，但**不支援同時開啟兩個專案、在不同對話中平行執行 agent，或用多個桌面實例同時操作同一份工作區資料**。這不是通用多使用者或多工作流程 Agent。

請先讓目前回合完成，或使用 **Stop** 確認停止後，再切換專案、切換對話或送出下一項工作。核准視窗正在等待時，先批准或拒絕，不要另起回合。同一回合內的 Ask 核准、Stop、以及由該回合要求的文件套用，屬於**同一工作的正常步驟**，不是兩個平行研究任務。

這項限制不要求軟體提供跨專案並行管理、通用讀寫鎖或多實例協調；但遵守上述順序時，存檔結果、停止與重試、核准、後端中斷恢復仍應正確，不得把正常使用中的失敗當成使用者責任。

## 逐段留言與整批送出

在目前文件或一則對話訊息內選取文字，按 **Add comment** 或 **Comment on selection**。agent 回覆也可以作為引文來源。每段都有對應留言框與數字入口。

- 在段落留言框按 **Enter** 只會確認並收合這則留言；**Shift+Enter** 換行，輸入法組字中的 Enter 不會送出。
- 可以繼續標註其他段落，或點數字入口重開修改、移除留言。
- 最後按主輸入區的 **Send**，將主訊息、本批全部留言及引文一起送成一個回合。主訊息可以空白；在主輸入框按 Enter 也會送出，Shift+Enter 換行。
- 主訊息可以是 `/citation` 或 Skill 指令，留言會一併交給它；其他 `/` 指令用不到留言，會直接拒絕並保留草稿。留言裡的 `/` 指令只是文字。

引文是來源資料，留言與主訊息才是使用者要求。批次留言不等於批次授權；Ask／Bypass 仍由使用者決定。對話引文可以用來討論，但不會回寫原對話訊息。

後端確認本回合已保存並接受後，清除本批草稿與數字標記；尚未接受的送出失敗會保留草稿。已接受後若回合失敗，依畫面的保存狀態與重試入口處理。不要用反覆 Send 判斷是否送達。

未送出的草稿與標註只存在本次程式記憶體中，不跨程式重啟恢復，也沒有獨立標註歷史。已送出的訊息原樣保存，每則留言存在它所指的引文上，兩者與必要 context 仍按一般對話保存，並依正常 context window 規則使用或移出；載入舊訊息不會重新建立留言標記或額外注入標註歷史。

## 修改文件與權限

agent 可在同一回合依留言依序修改目前文件的多個段落，後續修改保留本回合先前已保存的成果。

修改的範圍由你決定：

- 選取文字、加段落留言，或在訊息中寫明行號（例如「第 3–5 行」）時，那個範圍就是可以替換的範圍，選取全文也一樣。
- 沒有指定範圍時，agent 必須附上要替換的原文，而且這段原文在文件中只出現一次，程式才會替換那一段。找不到或出現多次就不寫檔，改在對話中給你修好的文字。
- 沒有指定範圍又要改整份文件（或文件唯一的一段）時，agent 還必須標明這是全文修改，否則程式會拒絕。

**Ask** 會在需要核准的文件寫入或工具操作前顯示確認；核對目標與內容後才批准。**Bypass** 依目前權限策略略過這些確認，檔案範圍與版本檢查仍適用。多段留言不會自動把 Ask 改成 Bypass。

正常操作順序是：選取原文 → 留言並確認收合 → 整批送出 → 等待回合完成或確實停止 → 再手動編輯原文。標註後又手動改原文、或 agent 執行中同時手動改原文，屬於目前不支援的操作；介面不另提供鎖定、標記重定位或合併機制。

## 本稿的寫作要求

開啟文件後，標題列的 **Writing** 會展開這份文件的寫作要求，例如「每節先講結論」。每行一項，由你自己寫，沒有必填的欄位。

- **保存**：修改先留在草稿，按 **Save** 才存。**Remove** 刪掉單項，同樣要按 **Save**。**Cancel** 放棄未存的修改。關掉面板會保留草稿，換到別的文件或專案前會先問你。
- **從對話加入**：在對話訊息中選一段文字，按 **Add to Writing**，文字會進入這份文件的草稿，你可以先改再存。它不會新增留言，也不會送出訊息。沒有開啟文件、agent 執行中或要求讀不到時，不會出現這個按鈕。
- **說「以後都這樣」時**：開著文件，在訊息裡說出往後都適用的要求（例如「以後例子都放附錄」），agent 可以在回覆下方放一張小卡，寫出那一句和目標文件。按 **Add to requirements** 才會存成最後一行，Ask 與 Bypass 都要按。和現有要求矛盾時改為 **Open Writing**，由你自己改。不理它就不會存，下次送出、換文件或換對話時消失，同一句在這個對話不會再問。要不要放小卡由模型判斷，可能漏掉，用 **Add to Writing** 或 **Edit** 都能自己加。
- **送出**：存好而且使用中的要求，會隨之後的每則新訊息送給 agent，只限這份文件。**Pause** 保留文字但不送出，**Resume** 恢復，**Clear** 刪除。文件內容不受影響。
- **每則訊息都標示** `Writing requirements: sent` 或 `not sent`，展開可看到當時送出的文字。重試沿用當時送出的版本。本機的斜線指令不送給模型，所以標為 `not sent`。
- **互相矛盾時**，這次訊息優先，其次是這份文件的要求，再來是 `RESEARCH.md`，最後才是 skill 的寫作預設。要求只管文字怎麼寫，不能開放工具、略過核准或擴大修改範圍。
- **在別處被改過**：要求若不是由你在這裡保存的，面板會標示而且不送出，直到你按 **Save this version** 或 **Clear**。編輯期間別處存了新版本時，你的草稿會保留，由你比較後決定。

要求存在專案的對話資料夾內（`<historyDirectory>/writing/`），跟著文件的路徑走。文件改名或搬移後要重新設定。

### 提出規格、試寫、分析稿件與建立新稿

輸入框下方有三個按鈕，**Writing** 面板另有分析稿件的按鈕，都只在你按下時執行一個回合。可以先在輸入框寫補充說明，例如要試寫哪一段。用文字請 agent 整理要求時，它照一般回合在對話中回答，不會啟動這些操作。

- **Propose requirements**：從這段對話整理寫作要求，回覆下方出現 **Proposed requirements**，分成你說過的（You said）和推測的（Guesses）。下方可編輯的文字只預填你說過的，推測要按 **Use** 才加入。模型沒有按格式交回結果時，文字留空，你可以自己寫。
- **Try a passage**：依目前的要求寫一段示範，回覆標示為 `Sample passage`。畫面上有這份文件的提案時，送出的是你改過的文字，並在你的訊息下方列出。
- **Analyze document**（在 **Writing** 面板）：分析編輯器裡目前的文字，含尚未存檔的部分。每項觀察附上原文與行號，程式會核對那段文字確實在稿件裡；從文字看不出來的列為推測。兩者都不預填，按 **Use** 才加入。輸入框裡的文字會當成補充說明一起送出。
- **Analyze again**：已有使用中的要求時，會把它們當成比對材料，結果分成明確矛盾、值得檢查、看不出來三類，各附受影響的段落。清單可能有遺漏。不會改動你存好的要求或稿件，停用中的要求不參與比對。
- **分析後又改了內容**：稿件、存好的要求或開啟的文件變了，舊的分析就不能再加入或用於試寫，畫面會說明原因。你寫的文字會保留，重新分析後可以接著用。
- **採用**：按提案上的 **Add to Writing** 會把文字放進這份文件的草稿，到 **Writing** 按 **Save** 才算存好。提案只在這次開啟 App 期間保留，按 **Discard** 可關掉。
- **只讀**：這些回合由程式限制，只能讀檔、查專案索引和書目，Ask 與 Bypass 都一樣。不能改文件、跑指令、存書目或呼叫 MCP 工具，所以也不會上網查。固定使用 Normal，也不能和斜線指令合用。
- **沒有開啟文件時**也能提出規格和試寫，提案留在對話中，不會寫進 `RESEARCH.md`，也不會套到之後開啟的文件。它可以用在新稿。

**Draft new document：從對話建立一份新稿。** 這個按鈕先請 agent 準備正文，還不會建立檔案。回覆下方的 **New document** 卡片列出三項，都可以直接改：要採用的要求、檔名、實際會寫入的正文。

- 第一次準備時，會同時整理你在對話中說過、適用整份稿的要求，推測另外列出，不預填。已有提案時用你改過的版本。要求可以留空。
- 目前開啟的文件和它的要求不會送出，也不會帶進新稿。要改寫現有稿件，請開啟它再編輯。
- 按 **Create document and use the requirements above** 才建檔，沒有要求時按鈕寫 **Create document without requirements**。Ask 會再問一次，Bypass 直接建立。完成後自動開啟，要求存成這份新文件的寫作要求，之後到 **Writing** 修改、停用或清除。
- 檔名是專案內的路徑，資料夾要先存在，副檔名限 `.md`、`.markdown`、`.tex`。已有同名檔案、正文引用了書目裡沒有的 key，或那個路徑還留著舊的寫作要求時，都不會建立，原有內容不變。
- 目前文件或 **Writing** 有未存的內容時會先問你，取消就不建檔。等待核准時你又打了字，新稿照樣建立，但不會換掉畫面上的文件，按 **Open document** 再開。
- 文件建好但要求沒存成功時，文件保留，按 **Save confirmed requirements again** 會補存你按下建立時的那個版本，不是之後改過的文字。
- 正文只存在這個視窗，建檔前關掉 App 就沒了。建檔不在 **Undo** 的範圍內，**Stop** 也不會刪除已建立的檔案；不要的檔案請自行刪除。

## 詰問與寫作 skill

**@grill：檢查一段論證。** 圈選一段後輸入 `@grill`（可加一句說明），agent 會先寫出 **還原**：這段要讀者相信什麼、各句的角色與支持關係。接著在你實際主張的範圍內試著推翻，只在找到具體問題或影響判斷的資料缺口時提出 **發現**，每條附逐字引用、理由和要你回應的事；最後給出 **判斷**。回應質疑時再打一次 `@grill`，skill 只在打了 `@grill` 的那一回合生效。

- 詰問回合只讀不改：模型看得到整份文件，但 `document_edit` 不可用，不會出現編輯核准，缺的內容只在回覆中以 `[TODO: …]`、`[CITE: …]`、`[FIGURE: …]` 建議。改寫是通過後另外一步。
- 段落留言裡的 `@grill` 作用於整個回合：主請求與所有引用都變唯讀。要改寫的請求請另外送出。
- 「通過」只表示在目前材料與檢查範圍內沒找到具體問題，不保證正確。這套方法是第一版，**還沒有用真實模型和真實段落驗證效果**。評估方法與 `scripts/grill_eval.py` 的用法見 [app/skills/grill/README.md](app/skills/grill/README.md)；`--live` 會呼叫設定的主模型並產生費用。

**@research-writting：研究與學習寫作。** 寫論文、文獻回顧、計劃書、Abstract、教材、筆記、Poster、投影片、投稿信或審查意見回覆時，可以輸入 `@research-writting`（或 `/research-writting`）。它說明每種文件要讓讀者得到什麼、主張怎麼對上證據，以及交付前要核對的事。文獻綜整、質性研究、報告準則和投稿誠信各有一份補充資料，需要時才讀。

- 它只指導文字，不會因此取得建檔、編輯或匯出的權限。缺內容用上述佔位符標出，不會編造。
- 原稿預設用編輯器能開的 `.md`。Word 由 Citations 面板的 **Export** 轉出，投影片可用 Pandoc 轉成 `.pptx`。轉出的檔案不能在編輯器圈選修改。
- 不必輸入 skill 名稱也能直接要求寫作或改文。每回合都帶著這個 skill 的共用指引：何時直接寫、何時先問一題、主張怎麼對上證據、教材的示範怎麼接到練習，以及缺口怎麼標。手動輸入 skill 時才另外加上完整內容。產出非 `.md`／`.markdown`／`.tex` 的檔案前會先告知，詰問與改寫仍是兩件事。
- 先前的 `@academic-paper-writing` 與 `@writing-genres` 已整合成這一個。舊對話照原樣顯示。重試當時指定舊 skill 的回合會提示該 skill 已移除，請用新名稱另送一則。

## 文件在對話 context 中怎麼帶

模型自動看到最近 10 個已完成回合。帶文件的回合在對話檔中照樣保存完整快照，但重播給模型時會縮減：

- 本回合帶文件時，較早回合的文件快照與段落引用全文都換成佔位。佔位保留路徑、版本（`editorRevision`）、指紋、選取範圍與行號，以及較短的選取文字。
- 本回合沒帶文件時（例如關閉文件後），只保留最近一次**提交時**的文件快照全文，並標明它是提交時的內容。若那一回合之後 agent 又存檔改了文件，模型看到的仍是改之前的版本，不會自動讀取最新存檔。
- 同一回合連續編輯時，只有最新一次存檔結果帶全文，較早的結果只留改動的範圍。
- 舊版本仍在對話封存中。要比較或還原時可以請 agent 從封存取回；Normal 模式下它會用 bash 搜尋（Ask 需要核准，Bypass 不詢問），Extended 模式做不到。沒有進入任何回合快照的中間存檔版本不在封存中。

## 引用與參考文獻

每個研究專案有一份 CSL-JSON 書目庫，預設是專案根目錄的 `references.json`；可在 `RESEARCH.md` 的 metadata 加上 `"bibliography": "相對路徑.json"` 改到專案內其他位置。正文只寫引用 key，格式在預覽或匯出時才套用，切換格式不會改動正文任何文字。

- **Agent 存檔**：在專案中用 `/citation` 儲存的文獻（驗證過的 DOI 或 arXiv ID；沒有 DOI 的 NeurIPS 論文則在官方論文集網站 proceedings.neurips.cc 依該年的論文列表與論文頁查證），只會併入書目庫並取得 key（例如 `jumper2021highly`），不再寫 `cite/` 的 bundle。已存在相同 DOI、arXiv ID 或 NeurIPS 論文（以官方網址中的年份與論文 hash 判斷，`papers.nips.cc` 與 `proceedings.neurips.cc` 視為同一篇）的條目會被重用，內容與 key 都不改；檔案原本的 JSON 排版保持不變。摘要不寫入。書目庫寫入失敗的文獻會明確標示沒有存檔，這次也不能引用，可以重試；本批之前已在書目庫的文獻照常重用、可以引用。CLI 沒有專案，不寫入任何檔案：驗證過的文獻只在當次對話可以引用。
- **正文寫法**：Markdown 用 Pandoc 語法 `[@key]`、`[@a; @b]`、`[see @key, p. 3]`；LaTeX 用 `\cite{key}` 一族。Agent 修改文件時不能引入書目中沒有的 key；它可用唯讀工具 `bibliography_lookup` 查詢既有 key。
- **引用面板**：開啟文件後，編輯器下方的 **Citations** 面板預設收合成一列摘要：引用數與問題數（例如 `3 cited · 1 problem`）、**Style**、**Preview**（只限 Markdown）、**Export ▾**、**Refresh** 與 **Expand／Collapse**。有問題時摘要列標紅。開啟文件時已有問題、存檔或 Refresh 後問題從無到有，或按下 **Preview** 時，面板會自動展開；其他時候維持你的選擇，收合狀態不保存。通知、書目錯誤、處理進度與匯出結果在收合時也顯示在摘要列下方。展開後列出本文引用（依首次出現順序，附引用次數；數字制樣式另顯示編號）、問題（書目中找不到的 key、重複 DOI、書目無法讀取）與未引用的條目。面板不標示條目是否查證過：查證發生在 `/citation` 存入新文獻時，手寫的條目由你自己負責。點 **Line** 會在編輯器選取那個引用。**Verify and add** 以 DOI 或 arXiv ID 驗證後加入書目（Ask 模式會先請你批准，與 `/citation` 的存檔相同）。**Remove** 只出現在 **Not cited in this document** 區，按下後一律先確認：它會從書目檔刪除那個 key，而書目檔由專案中的所有文件共用，其他文件不檢查。面板沒有插入引用的按鈕；在 `[@`、`; @` 或 `\cite{` 之後輸入會出現 key 補全。
- **格式與匯出**：**Style** 選單的選擇存在 `RESEARCH.md` 的 `citationStyle`。內建 APA 7、MLA 9、IEEE、Chicago author-date，以及依附件十七撰寫的 `bime-appendix17`。**Preview** 顯示目前文字的逐筆引用與參考文獻。Markdown 文件的 **Export ▾** 有三個選項，檔案都寫在原始文件旁（同名檔案會被覆蓋），原始文件不變：
  - **Word (.docx)**：`<檔名>.<樣式>.docx`，引用依 Style 排版。
  - **Word – BIME Appendix 17 (bime_word)**：以內附的 bime_word 寫出 `<檔名>.bime.docx`，另有三份報告 `<檔名>.bime.audit.json`、`<檔名>.bime.audit.md`、`<檔名>.bime.bime.json`。它轉換的是已存檔的檔案，所以有未存檔的修改時會拒絕，請先按 Ctrl+S；引用格式固定為附件十七，不使用 Style。原始文件旁有 `bime-<檔名>-profile.json` 時會當作 bime_word 的設定檔（例如 `proposal.md` 對應 `bime-proposal-profile.json`）；書目一律使用專案書目庫；轉換範圍是 `fragment`。文件有目錄（`{{TOC}}`）時，轉換後會把目錄獨立成一節，以小寫羅馬數字 i、ii… 編頁，本文從 1 起算（附件十七 二.4；bime_word 的 `fragment` 範圍原本把目錄也從 1 編起），再對最終檔案重跑一次 bime_word 稽核，三份報告都對應實際寫出的檔案。完成後面板顯示稽核的錯誤、警告與需人工確認的項目數，以及 `.audit.md` 的路徑；稽核有錯誤時仍會寫出檔案。bime_word 不驗證版面，請在 Word 中更新所有欄位並逐頁檢查。正文用了書目中沒有的 key、或設定檔有誤時，不會寫出檔案，面板顯示 bime_word 的錯誤訊息。
  - **Markdown (.md)**：`<檔名>.<樣式>.md`，引用已排版。

  `.tex` 文件沒有匯出，只提供檢查、面板與補全，格式由 LaTeX 自己的書目系統決定。
- **附件十七的細節**：渲染前會在書目的暫存副本套用與 bime_word 相同的規則：直撇號 `'` 不會被換成 `’`；`Wen-tau` 這類名字縮寫成 `W.-t.`；去掉名字中的 `(暱稱)`；資料中以 `{"literal": "et al."}` 結尾的作者清單輸出為 `…, A. Vaughan, et al.`。與 bime_word 產出的 `proposal.docx` 相比，引用與參考文獻全部一致。仍有的限制：標準 CSL 無法表達中日文依姓氏筆畫排序、全中文引用群組內的全形「；」，`等人` 前會多一個空白。中文或日文條目依 `language` 欄位（`zh…`、`ja…`）判斷，沒有這個欄位時依標題與作者姓名中的漢字、假名判斷；`"language": "en"` 等其他語言維持英文格式。這個判斷只用在渲染時的暫存副本，書目檔不會被改寫。比對紀錄保存在 git 歷史中：`git show 05df764:harness/plans/2026-11-05-citation-management/evidence/C5-S2/compare.md`。系所送審的 Word 檔仍由 bime_word 產生，可在 **Export ▾** 選 **Word – BIME Appendix 17 (bime_word)**。

## 停止回合

送出後 **Send** 變成 **Stop**。按下後顯示 **Stopping…**，等待模型呼叫、核准等待、工具及本回合可控制的本地工作真正收束，才恢復送出下一回合的操作。本地子程序會終止並回收；已進入的短同步操作會等返回，不會提前顯示停止完成。

已接受回合的使用者訊息會保留，中斷狀態顯示為 **interrupted／Turn stopped**。Stop 不會重啟整個後端；停止完成後可直接繼續對話。若停止失敗，畫面保留實際錯誤與 **Retry Stop**，尚未收束時不能再送新回合。

Stop 保留已完成的文件寫入及工具效果，不是復原操作，也不保證撤銷外部服務已接受的請求。若回合已經完成，就保留實際完成結果。

## 重新命名與刪除對話

在側欄對話上按右鍵，選 **Rename** 或 **Delete**。這個區域使用對話專用選單。

Rename 適用於已保存的對話；新名稱會持續保存，重新開程式後仍可見，不修改原訊息。尚未送出第一則訊息的暫時對話可以刪除，但不能重新命名。

Delete 會先確認範圍：**只刪這則對話紀錄，不刪研究專案或產出文件**。取消不改資料。刪除正在執行的對話時，會先 Stop 並等回合收束；停止失敗不會繼續刪除。成功後該對話及其清單項消失。若刪除目前選中的對話，會清除選中狀態，可手動選其他對話或新建；刪除其他對話則保留目前內容。

## 記錄了哪些資訊

所有紀錄都只存在本機。下表是目前實際寫入的位置與內容：

| 紀錄 | 位置 | 內容 | 不包含 |
| --- | --- | --- | --- |
| 診斷 log | `$AGENT_LOG_DIR`；未設定時為 `$XDG_STATE_HOME/research-agent/logs`，預設 `~/.local/state/research-agent/logs`。CLI 寫 `cli.log`，桌面後端寫 `desktop-backend.log`，各自在 5 MiB 時輪替並保留 3 份 | agent、skills、rag 的 INFO 以上訊息，以及第三方套件的 WARNING 以上訊息；錯誤的 traceback 與 incident ID（畫面上的錯誤代碼可在這裡找到）；每回合的 `turn_trace`（見下節） | 訊息內容、工具參數、原始查詢。金鑰形式的字串在寫入前會換成 `[redacted]` |
| 桌面後端 stderr | 同一目錄的 `desktop-backend.stderr.log`，5 MiB 時輪替一次 | 後端程序的 stderr，以及每次啟動的 generation 標頭 | — |
| 對話 | 桌面：專案的 `historyDirectory`（寫在專案的 `RESEARCH.md`，預設 `~/.local/state/research-agent/projects/<專案 ID>/conversations/`，根目錄可用 `RESEARCH_AGENT_STATE_DIR` 改）。CLI：`~/.local/state/research-agent/conversations/` | 每回合的輸入、送出時的專案規則與引用、思考模式、回答全文、狀態與失敗原因、時間，以及工具活動（呼叫 ID、工具名稱、成功或失敗） | 工具參數與工具回傳的內容 |
| 研究進度 | 專案根目錄的 `RESEARCH-STATUS.md` | 概覽、事項、歷程、來源、決議引文、更新紀錄和各對話讀取位置 | 完整對話副本與工具輸出 |
| MCP server log | `$XDG_CACHE_HOME/agent-mcp/<server>.stderr.log`，預設 `~/.cache/agent-mcp/`，5 MiB 時輪替並保留 3 份 | MCP server 的 stderr：每次載入一行標頭；web_search 每次搜尋解析到的結果數、`handleWebSearch` 的 limit 與 includeContent，以及錯誤訊息（可能含網址） | 查詢文字與頁面內容。server 的 stdout 只轉送 JSON-RPC，其餘印出的文字都被丟棄 |
| 已儲存的文獻 | 只寫入專案書目庫（下一列）；CLI 沒有專案，不寫入任何檔案 | 只有在 Citation 中明確儲存（或在引用面板以 DOI／arXiv ID 加入）的來源 | 搜尋過但沒有儲存的候選。舊版留下的 `cite/` bundle 不再讀寫，可自行刪除 |
| 專案書目庫 | 桌面專案的 `references.json`，或 `RESEARCH.md` metadata 的 `bibliography` 指定的檔案 | 已儲存文獻的 CSL-JSON 書目欄位（作者、年份、標題、期刊、卷期頁、DOI、URL 等）與 key；使用者手寫的條目原樣保留 | 摘要、參考文獻清單、授權、ORCID、機構等欄位 |
| 引用匯出 | 文件旁的 `<檔名>.<樣式>.docx`、`<檔名>.<樣式>.md`，以及系上格式的 `<檔名>.bime.docx` 與報告 `<檔名>.bime.audit.json`、`<檔名>.bime.audit.md`、`<檔名>.bime.bime.json`；只在從 Export 選單選擇時寫出 | 套用所選格式（或附件十七）的正文與參考文獻；bime_word 的稽核結果與轉換紀錄 | — |

模型每次收到的完整 prompt、中間回覆，以及工具回傳的全文，都只存在記憶體裡，回合結束後不保存。所以事後只能從下面的長度、次數與時間判斷工具結果有沒有交給模型，不能還原內容。

### turn_trace 欄位

每個回合嘗試寫一組 `turn_trace` 行。`turn_id` 對應對話檔的 `turnId`，`attempt` 用來區分重試：

- `turn_start`；`turn_end`：`state`、`duration_ms`、`model_calls`、`tool_calls`、`unfinished`。
- `model_start`／`model_end`：`model_seq`、`at_ms`（距離嘗試開始的毫秒數）、`duration_ms`、`status`（ok、error、unfinished）、`tool_calls`、`input_tokens`、`output_tokens`（供應商回報的值）。
  - `model_end` 另記文件佔比，只有字元數：`prompt_chars`（全部訊息字元數）、`document_chars_current`（本回合快照與段落引用全文）、`document_chars_history`（歷史回合仍帶的快照全文）、`document_chars_tool_results`（`document_edit` 結果中的全文或範圍文字）、`document_full_copies`（全文份數）、`document_parse_issue`（無法辨識的文件區塊，正常為 `None`），以及 `document_tokens_estimate`：`input_tokens` 乘以文件字元占比的**估計值**，不是供應商回報的數字。
- `tool_start`／`tool_end`：
  - `tool`、`tool_call_id`、`model_seq`（由哪一次模型呼叫發出）；
  - `query_hash`（工具有 `query` 參數時）：查詢的 SHA-256 前 16 碼，只能比對兩次查詢是否相同，無法還原查詢；
  - Citation 的 `action`；`status`（ok、error、unfinished，失敗時另有 `error_type`）、`duration_ms`；
  - `output_chars`：工具成功回傳時，交給模型的文字字元數；
  - Citation 搜尋與儲存的計數，例如 `save_saved`、`save_failed`、`candidate_count`、`abstract_count`、`new_candidate_count`、`provider_count`、`failed_provider_count`。

模型回覆異常（空回覆、格式錯誤的工具呼叫）時，另有 `model_response` 警告行。

查一個回合的所有事件：

```bash
grep -h turn_trace ~/.local/state/research-agent/logs/desktop-backend.log* | grep turn_id=<turnId>
```

## 其他入口與開發檢查

對話輸入 `/` 可查看目前後端提供的命令；可用命令與 skills 取決於該次 session。CLI 可用 `/help` 查看命令。

以下命令在 `app/`、Conda `app` 環境內執行：

```bash
python -m agent.cli.chat --no-mcp
poetry run pytest
poetry build
```

桌面前端檢查位於 `app/desktop/`：`npm test`（含測試的型別檢查）、`npm run build`；Rust 檢查位於 `app/desktop/src-tauri/`：`cargo test --locked`。

程式結構與開發入口見 [app/README.md](app/README.md)，專案索引的程式見 [rag](app/rag/README.md)。本次桌面改版的分段實機驗收、檢查結果與限制記在該計劃的 build log；計劃完成後已從工作樹移除，可用 `git show b4d56f1^:harness/plans/2026-10-18-desktop-interaction/build-log.md` 取回。
