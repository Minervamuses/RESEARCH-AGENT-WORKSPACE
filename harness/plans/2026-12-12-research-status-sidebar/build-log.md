# 實作進度

| 階段 | 狀態 | 驗證範圍 |
|---|---|---|
| P1 | 已完成 | 全歷史、增量整理、來源及失敗復原，離線驗證通過 |
| P2 | 已完成 | 第三個檢視、首次開啟、自動與手動更新，離線整合驗證通過 |

## 2026-12-12 · P1

- 沿用已開啟專案的完整歷史與歸屬檢查。整理 skill 依時間分批取得對話標題、日期、使用者原文及助理最終回覆，可按需回看同一對話。每批最多 80 回合或 48,000 個對話文字字元，過長回合分段。
- 進度、歷程、更新紀錄與各對話讀取位置保存在同一份 `RESEARCH-STATUS.md`。全部成功才原子替換。缺回覆的對話記錄略過，稍後補回的舊回合不覆蓋較新決議。
- 在 `app/` 執行 `poetry run pytest tests/test_desktop_research_status.py tests/test_desktop_conversations.py tests/test_skills.py -q`，54 項通過。使用暫存專案和真實歷史格式，模擬模型回覆。2025 年提出修改，2026 年另一對話回報待確認，只列一項。確認後已完成，三筆來源保留。無新增時未呼叫模型，檔案不變。另驗證缺回覆、錯誤引文、跨專案、損壞歷史、模型失敗及寫入失敗。
- 未呼叫付費模型。實際供應商的結構化輸出、合併語意及長上下文效果尚未驗證。

## 2026-12-12 · P2 初版（協定擴充前）

- 第三個圖示可切換、收合與展開 Research Status。支援依狀態與最近提及時間排序、展開歷程和原話、在頁底查看已放棄事項。更新控制與進度條隨面板顯隱。開專案及 Refresh 沿用 `document.open` 讀取現成的進度檔，受該方法的 1 MiB 限制。未選對話也可閱讀。
- 在 `app/desktop/` 執行 `node --test --experimental-strip-types tests/outline_view.test.ts`，8 項通過。`npm test` 299 項通過。`npm run build` 成功，Vite 提示部分輸出大於 500 kB。
- 以無頭 Chrome 開啟建置結果，模擬 Tauri 連線和選檔。載入 P1 暫存專案的兩版進度檔，確認未選對話時顯示一項待確認事項，Refresh 讀取新版後顯示已完成、三筆歷程和原話。更新時仍可見舊內容，收合再展開不多讀檔，160px 窄欄無水平溢出，開啟 Markdown 文件切換到 Outline，切換空專案清除舊進度。未跑原生 Tauri 視窗。
- 在 `app/` 移除測試程序的 OpenRouter 和 OpenAlex 金鑰後執行 `poetry run pytest -q`，1,830 項通過，1 項失敗。`tests/test_citation_doi_first_save.py::test_two_turn_selection_saves_the_chosen_record_by_doi_only` 報告 `finishedAt must not precede submittedAt`，只重跑該項通過，原因未確認。未修改引用流程。

## 2026-12-12 · P2 協定核准後完成 G3

- `98c594a` 新增 `research.status` 與對應契約、型別、測試。只接受已開啟專案的 ID，明確區分讀取和更新。沿用專案的單一操作限制，允許同時載入對話清單。回傳排序後的事項與來源，寫入前檢查結果能否通過桌面協定的 2 MiB 訊息上限。
- `af53536` 在 App 內記錄已開啟的專案。首次成功開啟或初始化時先顯示原紀錄，再呼叫 P1。Refresh 共用此更新流程，依請求 ID 接收 `stage.changed` 批次進度。移除前端直接以 `document.open` 讀取與解析進度檔的做法。README 已更新啟動行為、送出資料、可能費用與儲存位置。
- 整合驗證使用建置後的前端、無頭 Chrome、Python 桌面伺服器、實際 ChatSession 與暫存專案。模擬原生 Tauri 連線、選檔、聊天圖和整理模型。初次使用的舊測試替身不接受 `skill_references`，改用實際 ChatSession 後完成以下檢查。
  - 未選對話時自動整理 2025 年及 2026 年兩段對話，只顯示一項待確認的修改。保留目前檢視，整理中收合及展開按鈕和進度條，不重複更新。
  - 選取第二則對話並送出確認後，清單重載未觸發整理。按 Refresh 只送出新回合。刻意回傳錯誤引文時保留舊畫面與檔案，重試成功後同一事項已完成，三筆來源及「順序正確」可查。無新回合再更新，模型呼叫次數與檔案內容不變。
  - 160px 窄欄無水平溢出，開 Markdown 文件切到 Outline。初始化第二個空專案後沒有殘留事項。切回原專案及重啟後端只讀已存結果。重新載入前端並開專案才再次自動檢查。
- 本次在 `app/` 執行 `poetry run pytest -q tests/test_desktop_{research_status,protocol_contract,service,server,conversations,crash_recovery}.py --tb=short`，426 項通過。新測試最初用 10 字的上限切開了 11 字的回合，模擬引文對錯批次。將測試上限改為 12 後通過，未放寬引文檢查。
- 在 `app/desktop/` 執行 `node --test --experimental-strip-types tests/{api,backend,conversations,conversation_turns,outline_view,protocol,protocol_types}.test.ts`，186 項通過。`npm run build` 成功，Vite 仍提示部分輸出大於 500 kB。在 `app/desktop/src-tauri/` 執行 `cargo test --locked --offline --lib protocol::tests`，5 項通過。
- 另以實際 OpenRouter SDK 和 HTTP 模擬傳輸確認請求帶有 `json_schema`，能解析回覆並寫入進度。未連線付費供應商，未驗證實際模型的語意判斷、長上下文與原生 Tauri 視窗。依專案規範未重跑已在初版執行的全套測試。
