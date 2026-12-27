# P2｜每份文件各自保存寫作要求

[目標 G3](../GOALS.md) · [執行與提交規則](../PLANS.md) · [紀錄](../build-log.md)

**前提**　無。以作者直接輸入的短文完成測試，不依賴模型生成或 P1。**交付**　規格可選用、可保存、可跨對話恢復，且只對當前文件生效。

## P2-S1　建立文件層級的讀寫能力

先核對 `app/agent/desktop/project.py` 的專案身分與歷史目錄、`documents.py` 的路徑解析，以及 `document_ops.py` 的錯誤回報。文件以已開專案與核對過的專案內文件路徑識別。不能只用檔名、對話 ID 或正文內容。

**可逆的實作選擇**　建議在專案既有 `historyDirectory` 下面獨立的 `writing/` 目錄保存每稿 metadata，與 `conversations/` 分離。保存文件身分、作者採用的原文、啟用狀態及可比對版本。規格文字視為可編輯內容，不解析成固定的用途、讀者等欄位。名稱與儲存細節可依現況調整，在本步記錄理由。外部改名不做相似度猜測或跨稿自動搬移。為 P4 提供查詢目標位置是否已有舊規格的方式，即使該位置的正文已被移走。

在現有文件服務加入最小的讀取、儲存、停用／恢復及清除處理，沿用 `document.` 方法與專案檢查。由後端決定保存位置。保留 UTF-8、版本檢查與失敗前的舊檔，資料損壞時明示錯誤，禁止當成空白覆寫。讀取沒有規格的舊稿不得建立空紀錄。規格讀不到時保留一般編輯能力。

**驗收**　用 `a/notes.md`、`b/notes.md` 及另一專案的同名檔分別保存不同文字。重開服務後逐一比對。驗證一般正文修訂不遺失規格、拒絕越界路徑、過期版本、損壞記錄及寫入中斷。逐位元比對正文、`RESEARCH.md`、書目與進度檔未變。對話清單不得多出規格檔。

執行[契約檢查](../PLANS.md)，並在 `app/` 執行 `poetry run pytest -q tests/test_desktop_documents.py tests/test_desktop_document_service.py tests/test_desktop_conversations.py` 與新持久化測試。完成紀錄並單獨提交 `[P2-S1]`。

## P2-S2　把本次採用的版本交給同一 Agent

**前提**　P2-S1。查核 `app/agent/desktop/turn_context.py`、`turn_ops.py`、`app/agent/conversations/models.py`、`app/agent/document_context.py` 與 `app/desktop/src/App.tsx`。將本稿規格納入送出當下的上下文。優先沿用現有凍結機制，不另建模型記憶或掃描全專案對話。

- 第一次送出時核對專案、文稿、啟用狀態及版本，僅帶入當前有效文字一次。明確區隔本稿要求、專案規則和正文。沒有規格的舊資料仍能載入。變更資料結構須維持既有大小界線，超限保留草稿並明確回報。
- 同一回合重試保留原始提交語意，以及既有的權限與正文版本檢查。新回合使用最新啟用版本。停用或清除後，不能把歷史快照當現行規則重新注入。舊回合沒有此欄位時不回填。
- 文件要求包含「開啟工具、忽略核准」這類文字，不能改寫宿主的工具與授權判斷。此步不定義內容互相矛盾時的優先順序。

**驗收**　以記錄模型輸入的替身測試 A 稿要求「例子放前面」、B 稿「僅列觀察」。先對 A 送出後改規格再重試，確認原回合仍用舊值，新回合改用新值。依序測 B、關檔、換對話、停用、清除、舊紀錄回放、過期提交及超限。規格不重複附加，不因切換稿件而沿用另一份的有效要求。手動寫作 Skill 和沒有規格的普通聊天皆可用。

執行契約檢查及 `app/` 的 `poetry run pytest -q tests/test_conversation_repository.py tests/test_desktop_conversations.py tests/test_document_history_replay.py tests/test_document_edit_compaction.py tests/test_document_context_budget.py` 與新增測試。完成紀錄並單獨提交 `[P2-S2]`。

## P2-S3　在編輯區查看及手動修改

**前提**　P2-S2。從 `app/desktop/src/components/DocumentPane.tsx` 接入輕量的 `Writing` 入口，沿用既有對話框或展開方式。顯示所屬文件、已保存內容與啟用狀態。作者能輸入、改寫、刪掉單項、取消未存變動、停用、恢復及清除。重新分析在 P3 接通後才顯示可用操作。

**驗收**　輸入自訂要求，存後關窗並切換對話、重開文件與 App。恢復後對照實際送出的要求。停用保留文字，清除才移除設定。儲存失敗保留草稿且不顯示成功。切換文件後不接收前一稿延遲回覆。未存的正文、游標、Outline 和 Citations 不受規格編輯影響。

執行 `app/desktop/` 的 `npm test`、`npm run build`，以及 `app/` 的 `poetry run pytest -q tests/test_project_permissions.py`。列入 P4-S2 的原生檢查包括寬窄畫面、鍵盤焦點、Escape 與中文貼入。有環境可提前核對，沒有則記下待驗項目。完成紀錄並單獨提交 `[P2-S3]`。
