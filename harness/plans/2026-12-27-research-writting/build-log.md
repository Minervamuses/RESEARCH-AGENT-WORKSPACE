# 執行紀錄

[路線與提交規則](PLANS.md) · [目標與留白](GOALS.md) · [續作入口](PROMPTS.md)

## 目前狀態

撰寫計劃時尚未開始實作，沒有產品測試結果或實作 commit。每階段只在本表維護目前狀態。狀態使用 `Not started`、`In progress`、`Blocked`、`Complete`。

| 階段 | 狀態 | 證據 | 阻塞 | 下一步 |
|---|---|---|---|---|
| P1 | Complete | P1-S1、P1-S2 見下方事件 | — | 已完成 |
| P2 | Complete | P2-S1 至 P2-S4 完成，見下方事件 | — | 已完成 |
| P3 | Complete | P3-S1、P3-S2 完成，見下方事件 | — | 已完成 |
| P4 | Complete | P4-S1、P4-S2 完成，見下方事件 | — | 已完成 |
| P5 | Complete | P5-S1 完成，見下方事件 | — | 已完成 |
| P6 | Not started | — | — | P4、P5 完成後進入 [P6-S1](build/phase-6-validation.md) |

## 規劃查核

2026-12-27　讀取 `GUI@90567eb` 的專案規範、既有計劃、寫作 Skill、工作階段、文件服務、桌面契約與相關測試。現有寫作提示、目錄和測試都引用舊名稱。現有文件存取要求檔案已存在，規劃另行建立新檔路徑。作者指定的決策留白與 F6 排除見 [GOALS.md](GOALS.md)。規劃工作區沒有該 repo 的本機 Git 索引，實作前須依執行契約核對實際工作樹。

規劃驗證　核對六項目標、四階段依賴、九個步驟與提交對應、留白區、驗收引用的測試路徑及本地連結。初次檢查發現索引識別碼以數字開頭，改用 `research-writting-2026-12-27` 後通過嚴格結構檢查。交接走查核對了首次啟動及中斷後續作，並已在 P4 補上正文準備時的唯讀限制和同名新稿遇到舊規格的測例。這些紀錄只涵蓋計劃文件。

2026-12-27 依定稿修訂　作者核准留白項目的定稿後修訂本計劃，起點是 `GUI@201050a`。目標增為 G1 到 G9，階段增為六個，步驟增為十三個。原編號不變，新增 P2-S4、P5-S1、P6-S1、P6-S2。產品完整結案從 P4-S2 移到 P6-S1。只改計劃檔案，沒有實作，也沒有執行產品測試。

- 核對定稿引用的程式位置。兩份舊 Skill 的行號、`resolve_range()` 退回全文、單一引用漏傳 `reference_id`、`SYSTEM_PROMPT` 的 `@writing-genres` 建議句、`submittedContext` 的欄位檢查、BIME 匯出刪除 TODO、對話選取和 Undo 的範圍都與現況相符。
- 依現況補正。`literature-review.md` 和 `reporting-guidelines.md` 寫成 `references/` 下的完整路徑。另外記下四件會影響實作的現況：同一回合存檔後工作範圍會縮小，重播遇到損壞區塊會保留原文，未登記的標頭不會被換成佔位，`@grill` 的唯讀不限制 bash。這些寫在 [PLANS.md](PLANS.md) 的查核基線和對應步驟。
- 查核時補列一項舊行為：`academic-paper-writing` 的修訂模式固定附問題清單和更動說明，和判斷指引第 2 點衝突，排入 P1-S1。
- 計劃檢查。嚴格結構檢查通過。另核對本地連結與錨點、十三步的編號與提交標識、階段表和索引的依賴與目標、每步的可觀察結果、測試位置和檢查指令，以及引用的既有測試檔都存在、預計新增的檔案都有標明。判斷指引附錄和留白區摘要與定稿逐字相同。檢查指令只核對了檔名，沒有執行。
- 仍標 TBD 的有三處：論文實驗主模型、是否列入論文實驗、P6-S2 的數字門檻。

2026-12-27　依十項審核意見修訂計劃。P1、P2 補全文範圍、提示、規格寫入與舊紀錄驗收，P3 到 P5 補要求篩選和小卡失敗情境。P6 補必測行為、實際寫入比對、模型模式核對及結案後的失敗處理。六階段十三步與三處待定欄位不變。未啟動實作或產品驗證。

2026-12-27　依作者五項修訂指示更新規劃。P1 區分作者已指定範圍與無明確範圍的全文修改。P2 核對保存指紋，分開判斷外部改檔與規格生效。P3、P4 以結構化提案預填，缺少結果時留空。P6 要求正式題涵蓋全部必測情境，依實際題數估算對話數與費用，分開程式判定與作者勾選，並同步修訂撤回結案判定的條件。只修訂計劃，未執行任何步驟。

2026-12-27　依作者指示改寫 P6。使用者體驗以真人試用為準，移除題庫、評測工具、評分表、對照組、費用授權和數字門檻。P6-S1 改為完整檢查與實作結案，P6-S2 改為作者試用並認可。「產品完成」改稱「實作完成」。M1 的主模型只供日後論文實驗使用，不再是 P6 的前提。六階段十三步不變，TBD 剩兩處：論文實驗主模型、是否另做論文實驗。只修訂計劃，未執行任何步驟。

## 步驟事件與問題

每次執行後追加一筆，保留之前的失敗與修復紀錄。以步驟 ID 對應同一筆 commit 的主旨。發生問題就地記錄，修復後補結果，無須另開 GitHub issue。

| 日期及步驟 ID | 變更與實際檢查命令或操作 | 結果及證據位置 | 問題、影響、嘗試與限制 | 恢復條件及下一步 |
|---|---|---|---|---|
| 2026-12-27 P1-S1 | 新增 `app/skills/research-writting/`（`SKILL.md` 與四份專題：`literature-synthesis.md`、`qualitative-studies.md`、`reporting-standards.md`、`submission-and-integrity.md`），移除兩個舊包及 `manifest.yaml`。刪除 `SYSTEM_PROMPT` 建議 `@writing-genres` 的句子。測試改名為 `test_research_writting.py`、`test_writing_skill_tools.py`，更新協定 fixture 的 UTF-16 位置、README 與 `for_agents/system-map.md`。檢查：本步指令所列各檔（用新檔名）、`poetry build`、`npm test`、完整 pytest | 本步指令全過，`npm test` 301 過，完整 pytest 1849 過、1 失敗（見右欄）。wheel 與 sdist 只含新入口的五個檔案。字元數（Python `len`）：主文 13,564，全部 27,382。舊版一般載入時，學術 Skill 含固定附加為 12,247，兩包同用為 19,389，全部為 42,491。刪去重複的流程路由、雙份檢查表、建檔與轉檔指令、固定問題清單，必要保留的是各文體結構、誠信規則與來源連結。專題不再固定附加。能力表逐列人工核對：只有設計沒有結果時的論文、計畫書、摘要寫法，教材與除錯筆記的差別，海報與投影片的差別，章節論證、文獻綜整、質性研究、報告準則、投稿誠信，都找得到可操作的指引，質性研究明寫不套實驗框架 | 完整測試中 `test_session_persistence.py::test_prompt_is_durable_before_the_graph_starts` 失敗一次，訊息為 `finishedAt must not precede submittedAt`。兩個時間都來自 `_now_timestamp()` 的系統時鐘，表示執行當下 WSL 時鐘往回校正。單獨重跑三次都通過，屬既有行為，不在本計劃範圍。仍出現舊名的地方：README 的整合說明、`test_research_writting.py` 的舊對話與舊指令測例，以及歷史計劃與筆記。人工核對只看指引內容，沒有實際模型輸出 | 進入 [P1-S2](build/phase-1-writing.md) |
| 2026-12-27 P1-S2 | 新增 `app/agent/skills/writing_guidance.py`，`SYSTEM_PROMPT` 每回合帶入內建 `research-writting/SKILL.md` 標記的共用指引。手動選取時不重複附加。`turn_context.py` 分成有範圍、無範圍兩種說明，取消建議 `/citation`，改為保留 `[CITE: …]`。`document_edit` 新增 `original_text`、`whole_document` 兩個選填參數，由 `DocumentWorkspace.bind_edit` 定出實際範圍。送出時以 `_TurnWork.author_range` 記下作者是否給了範圍。有文件引用時必須指明 `reference_id`。核准視窗改列實際會變更的行。同步 README 與 `for_agents/flows.md`。檢查：本步指令所列各檔（新檔名）、完整 pytest、`npm test` | 本步各檔全過。完整 pytest 1883 項，最後一次 1882 過、1 失敗（見右欄），該檔重跑 3 次全過。`npm test` 301 過。測試在 `test_writing_guidance.py`、`test_desktop_documents.py`、`test_desktop_document_service.py` | 原有 11 個測試在沒有範圍時直接取代全文，已改為全選或標示全文修改，斷言不變。完整 pytest 每輪偶有一項不同的測試以 `finishedAt must not precede submittedAt` 失敗。實測本機 WSL 時鐘在 25 秒內倒退約 0.8 秒，與本步無關，不在本計劃範圍，留待另行處理。模型是否真的遵守指引無法用替身證明，由 P6-S2 試用判斷 | P1 完成。下一步 P2-S1 |
| 2026-12-27 P2-S1 | 新增 `app/agent/desktop/writing_spec.py`，每份稿一個 JSON 檔，放在 `<historyDirectory>/writing/`。檔名由專案身分加專案內路徑雜湊而來，內容為路徑、原文、啟用狀態、遞增版次與保存指紋。新增 `document.get_writing`、`document.save_writing`、`document.clear_writing`，同步 `contract.json`、`fixtures.json`、分派、TS 型別與 API。`DocumentWorkspace.locate` 可查已不存在的目標位置，供 P4 使用。共用提示寫明不得用 `bash` 或其他工具改規格。檢查：本步 pytest 指令、完整 pytest、`npm test`、`npm run build`、`cargo test --locked` | 本步 pytest 365 過，`npm test` 309 過，建置成功，cargo 35 過。完整 pytest 1911 項，唯一失敗是新測試漏傳核准欄位，修正後該檔與本步指令全過。同名檔、重開、停用恢復、越界、過期版本、六種損壞、寫入中斷，以及 Ask／Bypass 下以 `bash` 新增、覆寫、刪除，都在 `test_writing_spec_store.py` | 做法的理由：停用、恢復沿用同一個保存方法，少一個方法也不會有兩套版本檢查。送往介面的版本是檔案位元組的雜湊，外部改動也會讓舊畫面失效。損壞的紀錄拒絕覆寫，作者須先清除。限制：指紋是一般雜湊，能擋一般的外部寫入，擋不住讀過程式碼後刻意照算的寫入。計劃明定不加沙箱，故不另加金鑰。規格上限 32 KiB | P2-S2 把啟用的規格放進送出的內容 |
| 2026-12-27 P2-S2 | `submittedContext` 增加選填的 `writingSpec`（路徑、版本、文字），只能屬於送出的那份文件。第一次送出時核對保存指紋、啟用狀態、版本與文字，不符就拒絕並保留草稿。規格放在作者要求之後、文件快照之前，有自己的標頭與 JSON。`SYSTEM_PROMPT` 寫明三層順序、不適用的範圍，以及歷史內容不具現行效力。重播一律換成佔位，在判讀其他區塊之前先移除，損壞的區塊也不會漏出。前端送出前重讀規格，讀不到時照常送出但不帶規格。檢查：完整 pytest、`npm test`、`npm run build`、`cargo test --locked` | 完整 pytest 1929 過，`npm test` 314 過，建置成功，cargo 35 過。驗收表各列在 `test_writing_spec_turns.py`，重播與損壞區塊在 `test_document_history_replay.py`，舊紀錄在 `test_conversation_repository.py` 與 `test_a_retryable_turn_saved_without_the_field_stays_as_it_was` | 測試發現規格文字若引用快照標頭，會讓該回合被誤判為沒有快照。已改為先移除規格再判讀。舊文件回合缺少可寫快照時拒絕重試沿用既有測試。模型是否照三層順序寫，由 P6-S2 判斷 | P2-S3 在編輯區加入 `Writing` |
| 2026-12-27 P2-S3 | 編輯區標題列加入 `Writing`，展開後可看、改、刪單項、取消、停用、恢復、清除本稿要求。狀態集中在 `writingStore.ts`，一次一個請求，只收目前文件的回覆。版本衝突時並列已存內容與草稿，由作者決定。每回合依送出紀錄標示 `Writing requirements: sent` 或 `not sent`，展開可看送出的文字。換檔與換專案前會先問未存的草稿。README、`for_agents/` 已更新。檢查：`npm test`、`npm run build`、步驟指定的 pytest，另以無頭 Chromium 跑真前端、真後端、替身模型 | `npm test` 324 過，建置成功，pytest 55 過。瀏覽器操作 21 項全過，含 Escape 與焦點、中文與 emoji、未存正文、停用、本機指令、外部改寫與刪除、版本衝突、換檔、窄畫面、關閉後重開 | 首版在版本衝突時訊息重複，已收成一則。瀏覽器用的是 Chromium，不是桌面的 WebKitGTK，原生視窗的寬窄畫面、焦點、Escape、中文輸入法貼入仍列入 P6-S1 | P2-S4 加入 Add to Writing |
| 2026-12-27 P2-S4 | 對話選取旁加入 `Add to Writing`，與 `Comment on selection` 並列。按下後開啟 `Writing`，文字附加到這份文件的草稿並取得焦點，由作者先改再存。沒有開檔、有工作進行中、規格讀不到或損壞時不出現。開啟其他文件會清掉舊選取。保存沿用 P2-S3 的路徑與版本核對。檢查：`npm test`、`npm run build`、步驟指定的 pytest，另以無頭 Chromium 實際拖曳選取 | `npm test` 326 過，建置成功，pytest 54 過。瀏覽器操作 18 項全過，含模型請求零次、沒有新增留言、原留言功能不變、回合進行中與讀不到時隱藏、換檔前詢問、窄畫面不出界 | 無。桌面 WebKitGTK 的實際拖曳與按鈕位置列入 P6-S1 | P3-S1 提出規格與試寫 |
| 2026-12-27 P3-S1 | 輸入框下方加入 `Propose requirements` 與 `Try a passage`。操作種類放在 `submittedContext.writingAction`，隨回合保存，重試沿用。宿主以 `TurnOptions.read_only` 把該回合的工具換成允許清單：讀檔、知識庫、書目查詢，加上無副作用的 `propose_requirements`。操作說明是只給該回合的 system message，不存入對話。提案隨回合結果的 `writingProposal` 送到畫面，只有「作者說過的」預填，推測另按才加入。試寫帶作者改過的文字，用自己的標頭，歷史重播時移除。採用走 `Writing` 草稿與 P2 的保存。README、`app/agent/README.md`、`for_agents/` 已更新。檢查：完整 pytest、`npm test`、`npm run build`、`cargo test --locked`，另以無頭 Chromium 跑真前端、真後端、替身模型 | 完整 pytest 1956 過，加上之後補的一項重送測試，步驟指定的 pytest 全過，`npm test` 337 過，建置成功，cargo 35 過。替身在 Ask 與 Bypass、兩種操作、有無 skill 共 12 種組合嘗試 `document_edit`、bash、`citation_workflow` 存檔、`skill_install`，全被擋下，沒有檔案變動。瀏覽器操作全過：兩區分開、只預填說過的、改後試寫送出新版本、未開檔可用、不套到之後開啟的文件、Markdown 不預填、Stop 與模型錯誤不改動現有文字、700 px 寬不溢出、頁面無錯誤 | 測試抓到重開對話後少了「範例」標示，已補。測試共用的替身模型原本在工具綁定快取時記錯工具，已修正並移到 `tests/writing_support.py`。測試日誌偶發的時鐘倒退錯誤另有一種樣貌（`updatedAt must not precede createdAt`），重跑通過，屬既有問題。唯讀回合不含 bash 與 MCP，因此不能上網查證，也不能搜尋十回合以前的對話，README 與提示已寫明。原先 P2 狀態列的連結寫錯，已更正。替身只證明資料與限制的路徑，模型挑選「說過的」是否準確由作者在 P6-S2 判斷。WebKitGTK 原生視窗未測，列入 P6-S1 | [P3-S2](build/phase-3-proposal.md) |
| 2026-12-27 P3-S2 | `Writing` 面板加入 `Analyze document`，已有使用中的規格時顯示 `Analyze again`。沿用 P3-S1 的唯讀路徑，操作種類為 `analyze`，必須有開啟的文件，送出編輯器目前的文字，含未存檔部分。結果由無副作用的 `report_document_analysis` 交回，觀察與推測分開。後端核對每段引文確實在送出的稿件裡，並附行號，找不到就退回。已有規格時改用「比對材料」標頭送出，結果分為明確矛盾、值得檢查、看不出來三類，歷史重播時一併移除。前端記住分析當時的正文與規格版本，任一改變、換檔或清除後不能加入或試寫，作者文字保留，重新分析後接著用。觀察與推測都不預填。README、`app/agent/README.md`、`for_agents/` 已更新。檢查：完整 pytest、步驟指定的 pytest、`npm test`、`npm run build`、`cargo test --locked`，另以無頭 Chromium 跑真前端、真後端、替身模型 | pytest 1972 過，`npm test` 340 過，建置成功，cargo 35 過。瀏覽器操作 21 項全過：未存文字有送到模型而硬碟不變、只存下選定的內容、放棄後規格與正文逐位元不變、三類分開並附行號、五種過期情況都擋下並保留文字、700 px 寬不溢出、頁面無錯誤 | 人工對照測試稿件、提示與畫面：只在規格裡出現的句子和稿中沒有的結果都因找不到引文而退回。程式只能保證引文存在，不能保證模型的解讀正確，也不能擋下「引文正確但解讀錯誤」的觀察，由作者在 P6-S2 判斷。三類都要求附段落，稿中完全沒有對應文字的規格只會出現在回覆文字。採用後規格版本改變，同一份分析需重新執行才能再加入。原生視窗的取消、重試與採用列入 P6-S1 | [P4-S1](build/phase-4-create.md) |
| 2026-12-27 P4-S1 | 新增 `document.create`，只在沒有執行中回合時可用。順序是先檢查、依 Ask／Bypass 核准、再檢查一次、以獨占方式建檔、最後保存規格。檢查包含專案範圍、副檔名、大小、同名檔與連結、該路徑殘留的舊規格，並以空白稿為基準核對全部引用鍵。正文與規格分別回報。同一操作識別碼只補存還沒存成功的規格，內容不同就拒絕。舊開檔路徑沒有放寬。協定三端型別與範例、核准視窗文字、`for_agents/` 已更新。檢查：完整 pytest、步驟指定的 pytest、`npm test`、`npm run build`、`cargo test --locked` | pytest 1995 過，`npm test` 344 過，建置成功，cargo 35 過。Markdown 與 LaTeX 新稿的正文、規格逐位元一致。拒絕核准、越界、同名、符號連結、懸空連結、超限、未知引用鍵、殘留舊規格都不留下新檔且原有內容逐位元不變。以真的後端程序在核准前與建檔後各強制結束一次，重啟後重試不覆寫 | 自測抓到一項並修好：Ask 模式下正文超限會先跳出核准才被擋，改成詢問前就檢查完。規格保存失敗後的綁定重試只在同一個後端程序內有效，重啟後已存在的檔案一律回報衝突並保留。建檔後但寫入中途當機可能留下不完整的檔案，重試時同樣只會回報衝突。檔案系統沒有另外同步資料夾項目，斷電時新檔可能消失 | [P4-S2](build/phase-4-create.md) |
| 2026-12-27 P4-S2 | 輸入框旁新增 `Draft new document`，操作種類為 `draft`，沿用唯讀路徑。送出時不帶目前開啟的文件和它的規格，帶了會被拒絕。正文由無副作用的 `propose_new_document` 交回，第一次同時用 P3-S1 的規則整理要求，已有提案就用作者改過的版本。提案卡列出要求、檔名和實際正文，都能改，按 `Create document and use the requirements above` 才走 P4-S1。成功後開啟新稿並關閉卡片。規格沒存成功時保留文件，並可補存按下建立時的版本。開檔前的未存內容詢問抽成共用。README、`app/agent/README.md`、`for_agents/` 已更新。檢查：完整 pytest、步驟指定的 pytest、`npm test`、`npm run build`、`cargo test --locked`，另以無頭 Chromium 跑真前端、真後端、替身模型，並重跑 P3 的兩支操作流程 | pytest 2012 過，`npm test` 350 過，建置成功，cargo 35 過。瀏覽器 19 項全過：空白專案到一份新稿、Ask 拒絕、Bypass 同名衝突、取消切換不建檔且未存文字還在、規格為空不留紀錄、規格存失敗後改掉提案再補存仍是原版本、核准期間打的字沒有遺失、700 px 寬不溢出。P3 流程 30 項與 21 項全過，頁面無錯誤。隔日另一對話續寫、停用規格與 Stop 由 pytest 走服務層驗證 | `documents.test.ts` 沒有新增測試，因為文件結果的純函式沒有改動，未存內容保護改由瀏覽器操作驗證。原生 Tauri 視窗沒有操作，列入 P6-S1 的待補項目。準備好的正文只存在視窗記憶體，建檔前關閉 App 會消失，README 已寫明。真實模型是否會把規格說明誤當正文，只能由作者在 P6-S2 看出 | [P5-S1](build/phase-5-suggestion.md) |
| 2026-12-27 P5-S1 | 新增無副作用的工具 `suggest_writing_requirement`，只在開著文件的一般回合提供，`@grill` 與寫作按鈕的回合沒有。後端每回合只收第一句，已存在的句子不出卡，附上的矛盾條目要能在當次送出的規格裡找到，結果只隨成功的回合交回。回覆下方出現小卡，按 `Add to requirements` 才走 P2 的保存與版本檢查，加成最後一行。矛盾時改為開啟 `Writing`，已有草稿或規格在外面被改過時改放進草稿。下次送出、換稿、換對話就消失，同一句在同一對話不重複出現。README、`app/agent/README.md`、`for_agents/` 已更新。檢查：完整 pytest、步驟指定的 pytest、`npm test`、`npm run build`、`cargo test --locked`，另以無頭 Chromium 跑真前端、真後端、替身模型，並在暫存副本移除工具與卡片後重跑 P2 測試 | pytest 2023 過，`npm test` 354 過，建置成功，cargo 35 過。瀏覽器 15 項全過：句子與目標文件都寫出、Ask 用鍵盤與 Bypass 用滑鼠各加入一次而正文逐位元不變、忽略後不留紀錄、矛盾時舊條目不變、別處改過時回報而不覆寫、沒開檔或只在回覆文字裡建議都不出卡、700 px 寬不溢出。移除後 P2 的 pytest 27 項與前端 13 項照常通過 | `test_writing_spec_store.py` 原本以名稱斷言沒有含 `writing` 的模型工具，改成只允許這一個，不落檔另由 `test_writing_suggestion.py` 驗證。同一句只比對文字，模型換句話說仍可能再出卡。忽略過的句子只記在記憶體，重開 App 後會重新計算。模型是否在對的時候提交，由作者在 P6-S2 判斷。原生視窗的卡片位置與鍵盤操作列入 P6-S1 | [P6-S1](build/phase-6-validation.md) |

沒有執行事件時表格保持空白。實際事件不得預填「通過」，亦不得貼入使用者正文、完整對話、金鑰或真實專案內容。遇到無法提交的情況，記明保留位置，續作先核對再提交。
