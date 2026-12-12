# 實作進度

| 階段 | 狀態 | 下一步 |
|---|---|---|
| P1 | 已完成離線驗證 | 供 P2 呼叫整理功能 |
| P2 | 已接上檔案閱讀，G3 尚未完成 | 待核准桌面協定擴充後接通模型更新 |

## 2026-12-12 · P1

- 沿用已開啟專案的完整歷史與歸屬檢查。整理 skill 依時間分批取得對話標題、日期、使用者原文及助理最終回覆，可按需回看同一對話。每批最多 80 回合或 48,000 個對話文字字元，過長回合分段。
- 進度、歷程、更新紀錄與各對話讀取位置保存在同一份 `RESEARCH-STATUS.md`。全部成功才原子替換。缺回覆的對話記錄略過，稍後補回的舊回合不覆蓋較新決議。
- 在 `app/` 執行 `poetry run pytest tests/test_desktop_research_status.py tests/test_desktop_conversations.py tests/test_skills.py -q`，54 項通過。使用暫存專案和真實歷史格式，模擬模型回覆。2025 年提出修改，2026 年另一對話回報待確認，只列一項。確認後已完成，三筆來源保留。無新增時未呼叫模型，檔案不變。另驗證缺回覆、錯誤引文、跨專案、損壞歷史、模型失敗及寫入失敗。
- 未呼叫付費模型。實際供應商的結構化輸出、合併語意及長上下文效果尚未驗證。

## 2026-12-12 · P2

- 第三個圖示可切換、收合與展開 Research Status。支援依狀態與最近提及時間排序、展開歷程和原話、在頁底查看已放棄事項。更新控制與進度條隨面板顯隱。開專案及 Refresh 沿用 `document.open` 讀取現成的進度檔，受該方法的 1 MiB 限制。未選對話也可閱讀。
- 在 `app/desktop/` 執行 `node --test --experimental-strip-types tests/outline_view.test.ts`，8 項通過。`npm test` 299 項通過。`npm run build` 成功，Vite 提示部分輸出大於 500 kB。
- 以無頭 Chrome 開啟建置結果，模擬 Tauri 連線和選檔。載入 P1 暫存專案的兩版進度檔，確認未選對話時顯示一項待確認事項，Refresh 讀取新版後顯示已完成、三筆歷程和原話。更新時仍可見舊內容，收合再展開不多讀檔，160px 窄欄無水平溢出，開啟 Markdown 文件切換到 Outline，切換空專案清除舊進度。未跑原生 Tauri 視窗。
- 在 `app/` 移除測試程序的 OpenRouter 和 OpenAlex 金鑰後執行 `poetry run pytest -q`，1,830 項通過，1 項失敗。`tests/test_citation_doi_first_save.py::test_two_turn_selection_saves_the_chosen_record_by_doi_only` 報告 `finishedAt must not precede submittedAt`，只重跑該項通過，原因未確認。未修改引用流程。
- 續作起點為 G3。依使用者 AGENTS.md，變更桌面協定需明確核准。現有桌面動作不會呼叫 P1 模型整理，進度條僅反映檔案讀取。核准後新增 `research.status`、同步契約和型別，讓 App 每次啟動後各專案首次成功開啟時及 Refresh 共用 P1，並以既有 `stage.changed` 顯示實際批次。需驗證單次觸發、失敗重試、重開及無新回合的行為，再同步 README。
