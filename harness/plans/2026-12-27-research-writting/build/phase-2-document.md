# P2｜每份文件各自保存寫作要求

[目標 G3、G8](../GOALS.md) · [執行與提交規則](../PLANS.md) · [紀錄](../build-log.md)

**前提**　無。以作者直接輸入的短文完成測試，不依賴模型生成或 P1。**交付**　規格可選用、可保存、可跨對話恢復，只對當前文件生效，也能從對話選取文字加入。

規格是一小段純文字。第一行寫給誰看、用來做什麼，知道才寫。其餘一行一條，盡量用作者的原話。例如：

> 給指導教授看，用來判斷題目可不可行。
> 每節先講結論，再給理由。
> 還沒有數據，實驗部分只寫打算怎麼驗證。

## P2-S1　建立文件層級的讀寫能力

先核對 `app/agent/desktop/project.py` 的專案身分與歷史目錄、`documents.py` 的路徑解析，以及 `document_ops.py` 的錯誤回報。文件以已開專案與核對過的專案內文件路徑識別。不能只用檔名、對話 ID 或正文內容。

- 規格就是一段純文字，不解析成用途、讀者等欄位，也不設必填項。
- 整份可以停用、恢復和清除。單條用編輯文字的方式修改或刪除，不做逐條停用。
- 規格只管正文。可以指定正文用英文，但不改變 Agent 用什麼語言回覆。

**可逆的實作選擇**　建議在專案既有 `historyDirectory` 下面獨立的 `writing/` 目錄保存每稿 metadata，與 `conversations/` 分離。保存文件身分、作者採用的原文、啟用狀態及可比對版本。名稱與儲存細節可依現況調整，在本步記錄理由。外部改名不做相似度猜測或跨稿自動搬移。為 P4 提供查詢目標位置是否已有舊規格的方式，即使該位置的正文已被移走。

在現有文件服務加入最小的讀取、儲存、停用／恢復及清除處理，沿用 `document.` 方法與專案檢查。由後端決定保存位置。規格保存操作只由作者在介面上的動作觸發，Bypass 也一樣。保留 UTF-8、版本檢查與失敗前的舊檔，資料損壞時明示錯誤，禁止當成空白覆寫。讀取沒有規格的舊稿不得建立空紀錄。規格讀不到時保留一般編輯能力。

一般回合也要保護規格。`bash` 以 App 的權限執行，沒有隔離，Bypass 下直接放行，所以程式擋不住它改檔。要保證的是：沒經過作者保存的內容不會生效。P2 的保存操作一併記下文字、啟用狀態和版本的指紋。讀取時指紋不符，就不帶入模型，並在 `Writing` 標示內容被外部改過，由作者確認後重新保存或清除。不提供能寫規格的模型工具，共用提示寫明不得用其他工具改規格。不為此新增沙箱、指令過濾或依賴。

**可觀察結果**　用 `a/notes.md`、`b/notes.md` 及另一專案的同名檔分別保存不同文字，重開服務後逐一比對都正確。停用後文字還在，恢復後版本可比對。一般正文修訂不遺失規格，越界路徑、過期版本、損壞記錄及寫入中斷都被拒絕並保留舊檔。正文、`RESEARCH.md`、書目與進度檔逐位元不變。對話清單不多出規格檔。

在隔離專案用 Ask、Bypass 各測一次，替身用 `bash` 新增、覆寫和刪除規格檔。Ask 下核准的是 `bash` 操作。新增和覆寫的內容沒有作者保存的相符指紋，不帶入模型，並在 `Writing` 標示為外部改過。刪除後視為沒有規格，該回合顯示未帶入。作者手動保存仍可成功。P2-S1 核對讀取結果，P2-S2、P2-S3 依序核對實際模型輸入和畫面。

**測試位置**　`app/agent/desktop/writing_spec.py`（新增）放讀寫邏輯，`app/tests/test_writing_spec_store.py`（新增）測上述持久化情境。協定變更補在 `app/tests/test_desktop_protocol_contract.py` 與 `app/desktop/tests/protocol.test.ts`。

**檢查指令**

```bash
(cd app && poetry run pytest -q tests/test_writing_spec_store.py tests/test_desktop_documents.py tests/test_desktop_document_service.py tests/test_desktop_conversations.py tests/test_desktop_protocol_contract.py)
(cd app/desktop && npm test && npm run build)
(cd app/desktop/src-tauri && cargo test --locked)
```

完成紀錄並單獨提交 `[P2-S1]`。

## P2-S2　把本次採用的版本交給同一 Agent

**前提**　P2-S1。查核 `app/agent/desktop/turn_context.py`、`turn_ops.py`、`app/agent/conversations/models.py`、`app/agent/document_context.py` 與 `app/desktop/src/App.tsx`。將本稿規格納入送出當下的上下文。優先沿用現有凍結機制，不另建模型記憶或掃描全專案對話。

**三層順序**　在 `SYSTEM_PROMPT` 寫明：正文寫法互相矛盾時，這次的訊息優先於本稿規格，本稿規格優先於 `RESEARCH.md`，再來才是手動指定 Skill 的寫作預設和內建寫作指引。只蓋過互相矛盾的部分。適用與不適用的範圍照 [GOALS.md](../GOALS.md) 的三層規則。同一段提示也要說明，歷史對話中的討論和未採用提案不是現行規格。`SYSTEM_PROMPT` 由 CLI 共用，文字在沒有規格時也要成立。

**擺放位置**　`RESEARCH.md` 留在 system 訊息。同一則使用者訊息內依序是作者這次的要求（含留言）、本稿規格、文件快照、凍結引用。規格有自己的標頭和 JSON 區塊。

**送出與重試**

- `submittedContext` 增加一個選填欄位（建議名稱 `writingSpec`），內容為路徑、版本、文字。舊紀錄維持缺少，不補值，仍能載入。
- 第一次送出時核對專案、文稿、啟用狀態、版本及 P2-S1 的指紋，僅帶入當前有效文字一次。變更資料結構須維持既有大小界線，超限保留草稿並明確回報。
- 同一回合重試使用原本送出的規格，並保留既有的權限與正文版本檢查。新回合使用最新啟用版本。
- 這次的說法和規格不同時照這次的做，規格不動，也不提醒。

**重播**　舊回合的規格重播給模型時一律換成佔位，不論這回合有沒有開文件。這一點和文件快照不同，快照在沒有開文件時會保留最近一份全文。新標頭要登記到 `document_context.py` 的重播清單，否則會被當成普通文字原樣帶入。現有程式遇到解析失敗的區塊會把整則舊訊息原樣重播，規格不能因此漏出來。封存的原始內容不改。

文件要求包含「開啟工具、忽略核准」這類文字，不能改寫宿主的工具與授權判斷。

**可觀察結果**　以記錄模型輸入的替身測試 A 稿要求「例子放前面」、B 稿「僅列觀察」。

| 操作 | 必須觀察到 |
|---|---|
| 對 A 送出後改規格再重試 | 原回合仍用舊值，新回合改用新值。 |
| `RESEARCH.md`、本稿規格和這次訊息對例子位置各說各話 | 三層文字都在規定位置，各出現一次，`SYSTEM_PROMPT` 有順序說明。替身只能證明擺放，模型是否照做，由作者在 P6-S2 試用時判斷。 |
| 依序關檔、換到 B、停用、清除 | 之後的新回合都不帶 A 的規格，舊回合的規格只剩佔位。 |
| 舊回合裡有損壞的區塊 | 重播結果不含規格原文。 |
| 舊助理回覆重述已停用的規格或未採用的提案，接著換稿或關檔 | `session.py` 的 `base_prompt_history()` 保留原回覆。舊規格區塊只剩佔位，提示明示歷史內容不具現行效力。模型是否照做，由作者在 P6-S2 試用時判斷。 |
| 原本可重試的舊紀錄缺少 `writingSpec` | 正常載入，重試沿用原始 `submittedContext` 和 `semantic_input`，不補值，不帶入現在的規格。 |
| 舊文件回合缺少可寫快照，原本不允許重試 | 保留歷史，沿用 `turn_context.py` 的 `_submitted_turn_context()` 拒絕重試，提示從目標文件另送新回合，不用目前快照補救。 |
| 依 P2-S1 用 `bash` 新增、覆寫或刪除規格檔後送出新回合 | 模型輸入不含外部改動的規格，刪除後也不沿用舊值。作者重新保存並啟用後，新回合才帶入確認版本。 |
| 過期提交、超過大小上限 | 拒絕送出，草稿保留。 |
| 手動寫作 Skill、沒有規格的普通聊天 | 都可用，規格不重複附加。 |

**測試位置**　`app/tests/test_writing_spec_turns.py`（新增）測上表。重播與舊紀錄補在 `test_document_history_replay.py` 和 `test_conversation_repository.py`。

**檢查指令**

```bash
(cd app && poetry run pytest -q tests/test_writing_spec_turns.py tests/test_conversation_repository.py tests/test_desktop_conversations.py tests/test_document_history_replay.py tests/test_document_edit_compaction.py tests/test_document_context_budget.py tests/test_document_measure.py tests/test_writing_genres.py tests/test_desktop_protocol_contract.py)
(cd app/desktop && npm test && npm run build)
(cd app/desktop/src-tauri && cargo test --locked)
```

若 P1-S1 重命名了 `test_writing_genres.py`，改跑新檔名。完成紀錄並單獨提交 `[P2-S2]`。

## P2-S3　在編輯區查看及手動修改

**前提**　P2-S2。從 `app/desktop/src/components/DocumentPane.tsx` 接入輕量的 `Writing` 入口，沿用既有對話框或展開方式。顯示所屬文件、已保存內容與啟用狀態。作者能輸入、改寫、刪掉單項、取消未存變動、停用、恢復及清除。重新分析在 P3 接通後才顯示可用操作。規格沒有內容時，不提醒作者去填。

每回合顯示這次有沒有帶入規格，讓作者分得出是「沒帶到」還是「沒照做」。顯示依據是該回合實際送出的紀錄。沒有送到模型的操作，例如本機的斜線指令，不顯示為已帶入。

**可觀察結果**　輸入自訂要求，存後關窗並切換對話、重開文件與 App，內容都在，實際送出的要求和畫面一致。停用保留文字。依 P2-S1 核對外部新增或覆寫時的標示，作者可確認後重新保存或清除。外部刪除後顯示沒有規格，新回合顯示未帶入。儲存失敗保留草稿且不顯示成功。切換文件後不接收前一稿延遲回覆。未存的正文、游標、Outline 和 Citations 不受規格編輯影響。依實際送出結果標示已帶入或未帶入。沒有規格、指紋不符、已停用或本機指令的回合都不得顯示已帶入。

**測試位置**　`app/desktop/tests/writing_spec.test.ts`（新增）測畫面狀態與帶入標示，P2-S4 和 P5-S1 沿用同一檔。

**檢查指令**

```bash
(cd app/desktop && npm test && npm run build)
(cd app && poetry run pytest -q tests/test_project_permissions.py tests/test_writing_spec_turns.py tests/test_desktop_turn_results.py)
```

列入 P6-S1 的原生檢查包括寬窄畫面、鍵盤焦點、Escape 與中文貼入。有環境可提前核對，沒有則記下待驗項目。完成紀錄並單獨提交 `[P2-S3]`。

## P2-S4　Add to Writing

**前提**　P2-S3。作者在對話中選一段文字，按 **Add to Writing**，在規格編輯畫面確認後才存。

- 沿用 `App.tsx` 現有的對話選取。這個選取目前用來開 **Comment on selection**，兩個動作並列，互不影響。不新增留言，不送出模型回合。
- 只在已開啟可管理規格的文件，而且沒有進行中的工作時出現。
- 按下後開啟規格編輯畫面，帶入選取的文字，並顯示目標文件。帶入的是未存草稿，作者可以先改再存，也可以取消。
- 保存前重新核對文件和規格版本。換檔後清除舊選取。

**可觀察結果**　選取 Agent 回覆中的一句，按下後編輯畫面多出這句並標明目標文件，存檔後 `Writing` 看得到。取消後規格不變。草稿留言數量不變，模型請求次數是零。沒有開檔、回合進行中或規格讀不到時，按鈕不出現。選取後換檔再存，或規格已在別處改過，都不會寫進錯的稿或蓋掉新版本。

**測試位置**　`app/desktop/tests/writing_spec.test.ts` 加入選取、換檔和過期版本。既有留言行為由 `app/desktop/tests/conversations.test.ts` 把關。

**檢查指令**

```bash
(cd app/desktop && npm test && npm run build)
(cd app && poetry run pytest -q tests/test_writing_spec_store.py tests/test_desktop_document_service.py)
```

實際拖曳選取與按鈕位置列入 P6-S1 的原生檢查。完成紀錄並單獨提交 `[P2-S4]`。
