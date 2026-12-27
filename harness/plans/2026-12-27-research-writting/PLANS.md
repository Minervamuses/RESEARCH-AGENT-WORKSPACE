# research-writting｜文件寫作功能實作計劃

[目標與留白](GOALS.md) · [啟動與續作](PROMPTS.md) · [執行紀錄](build-log.md) · [決定的來由](context/decisions.md) · [依賴索引](plan-index.json)

**範圍**　依作者核准的定稿修訂。工作分為六階段、十三個執行步驟。開始實作須另有啟動指示。每一個步驟完成檢查及獨立 commit 後，才可進入下一步。P6-S2 會產生費用，另有兩個前提，見[P6](build/phase-6-validation.md)。

**計劃位置**　`harness/plans/2026-12-27-research-writting/`。以此目錄中的檔案為準。`GOALS.md` 管目標，本文管順序及執行契約，`build/` 管各步交付與驗收，`build-log.md` 是唯一進度與問題紀錄。`context/decisions.md` 說明各項決定的來由，不是執行指示。索引只存固定的依賴關係。

## 執行路線

```text
P1 ─┐
    ├→ P3 ─┬→ P4 ─┐
P2 ─┘      └→ P5 ─┴→ P6
```

| 階段 | 依賴 | 步驟 | 交付結果 | 目標 |
|---|---|---|---|---|
| [P1 寫作與局部修訂](build/phase-1-writing.md) | 無 | P1-S1、P1-S2 | 兩份舊技能整合為單一入口，一般寫作使用精簡指引和判斷指引，局部修改不越界 | G1、G2、G7 |
| [P2 本稿規格](build/phase-2-document.md) | 無 | P2-S1、P2-S2、P2-S3、P2-S4 | 文件各自保存要求，能手動管理，送出時使用本稿已啟用版本，能從對話選取文字加入 | G3、G8 |
| [P3 提案與舊稿分析](build/phase-3-proposal.md) | P1、P2 | P3-S1、P3-S2 | 同一 Agent 可在對話提出規格、試寫、分析舊稿與供作者採用 | G4、G5 |
| [P4 建立與開啟新稿](build/phase-4-create.md) | P3 | P4-S1、P4-S2 | 採用當次新稿內容，安全建檔，開啟後能跨對話續寫 | G6 |
| [P5 規格小卡](build/phase-5-suggestion.md) | P3 | P5-S1 | 作者說出長期要求時，回覆下方出現一張可忽略的小卡 | G8 |
| [P6 產品驗證](build/phase-6-validation.md) | P4、P5 | P6-S1、P6-S2 | 離線題目、執行工具和評分表，產品部分結案，再以開源權重模型驗證 | G9 |

正常順序 P1 → P2 → P3 → P4 → P5 → P6，同一階段按 S 編號先後執行。P2 可以在 P1 確有阻塞時先做，使用作者自行輸入的規格驗收。進入 P3 前兩者都須完成當步驗收。P5 只依賴 P3，P4 確有阻塞時可以先做。所有階段共用同一工作樹，依序處理。未通過前置驗收時，仍可繼續不依賴該項的步驟。

P4 完成前，作者明確要求建檔時，仍可使用現有工具。

## 查核基線

規劃時讀取 GitHub `GUI` 的 [90567eb](https://github.com/Minervamuses/RESEARCH-AGENT-WORKSPACE/commit/90567ebfff7f4b3a21a48b549d5fbf9374ca45e4)。修訂時在 `201050a` 重新核對，兩者的 `app/` 相同。下列為當時可觀察的行為，實作開始前以目前工作樹再次核對。路徑均相對於 repo 根目錄，行號會隨修改移動，以函式名稱為準。

| 位置 | 既有行為與落差 |
|---|---|
| `app/agent/session.py`、`app/agent/skills/runtime.py` | 每回合有短寫作規則。手動 `/` 或 `@` 選取的 Skill 只作用於該回合，亦參與工具權限解析。不能直接把整份操作指令改成常駐。 |
| `app/skills/writing-genres/`、`app/skills/academic-paper-writing/` | 前者混合七類文體、檔案與匯出指令。後者有正文、manifest 及五份專題資料，其中章節指引會固定載入。現行提示和測試仍有舊名稱依賴。 |
| `app/agent/desktop/project.py`、`project_ops.py`（同目錄） | `RESEARCH.md` 的 metadata 有固定欄位。專案規則會提供給模型。文件規格需有獨立保存位置。 |
| `app/desktop/src/App.tsx`、`app/desktop/src/lib/documents.ts`、`app/agent/desktop/documents.py` | 背景快照會移除選取範圍。缺少明確範圍時，後端可解析為全文。作者用引用、選取或行號指定的範圍即為授權。無明確範圍時依 P1-S2 處理。 |
| `app/agent/desktop/turn_context.py`、`turn_ops.py`、`app/agent/conversations/models.py` | 送出內容有固定結構及重試檢查。有目前文件快照時預設指定 Normal。只有文件引用時不一定指定，切換手動 Skill 時也可能恢復安裝器先前的模式。新規格需支援舊紀錄，避免重試偷換版本。 |
| `app/agent/desktop/documents.py` 的 `resolve_range()`、`document_ops.py`（同目錄）的 `_run_desktop_document_edit()` | 沒有選取、引用或行號時，範圍會退回全文，而且回傳值看不出是作者指定還是退回的。只有一個文件引用卻漏傳 `reference_id` 時不會被拒絕，也用全文範圍。模型若只交回一段修文，整份稿會被那一段取代。 |
| `document_ops.py` 的 `_advance_document_working_context()` | 同一回合存檔後，工作範圍會改成剛才那次修改的範圍。第二次修改不能再從這個範圍判斷作者有沒有指定位置。 |
| `app/agent/document_context.py` 的 `_REPLAY_HEADERS`、`_replay_one()` | 舊文件快照重播時換成佔位，但這回合沒有開文件時會保留最近一份全文。任何一個區塊解析失敗，整則舊訊息會原樣重播。沒有登記的標頭會被當成普通文字保留。 |
| `app/agent/session.py` 的 `read_only_document_turn` | `@grill` 的唯讀只移除 `document_edit`。`bash` 仍然可用，Ask 下要核准，Bypass 下只靠提示要求模型別改稿。提案和試寫不能只沿用這個機制。 |
| `app/desktop/src/App.tsx` 的 `lastDocumentAction`、`chatSelection` | Undo 只記最近一次操作，重新開檔就清掉。對話選取限於單一訊息，現有用途是 **Comment on selection**。 |
| `app/desktop/protocol/v1/contract.json`、`app/agent/desktop/document_ops.py` | 現有文件方法為 `document.open`、`document.save`、`document.apply`。開啟要求檔案已存在。新檔不能只呼叫現有開檔方法。 |

## 執行契約

### 啟動與第一個動作

讀 [PROMPTS.md](PROMPTS.md) 的順序及 repo 規範。在 repo 根目錄依序做唯讀檢查，並在每步開始與提交前確認分支及變更歸屬。

```bash
git rev-parse --show-toplevel
git branch --show-current
git status --short --branch
git diff --name-status
git diff --cached --name-status
git log -1 --oneline
```

- **只允許目前已在 `GUI` 的工作樹。** 不建立、切換、改名或重設分支，不用其他 worktree 或 detached HEAD 規避。發現位置錯誤時，不在錯誤分支寫檔或提交。在工作樹外保留問題紀錄，只做可行的唯讀查核。回到符合條件的環境後再補入本計劃紀錄。
- 保存既有未提交與已暫存工作。不要清空 index、stash、覆蓋使用者修改或重寫歷史。若與本步同檔，能精確隔離才提交，否則記錄受影響步驟。不要將其他計劃、歷史資料、機密或產出目錄帶入。
- 可改範圍限本計劃、新舊內建寫作 Skill、必要的 agent／desktop／protocol 接點、同範圍測試和操作說明。沿用現有依賴。未另有授權時不新增依賴、不付費試跑、不推送、不發 PR、不部署。啟動實作不等於授權 P6-S2 的費用。測試使用臨時專案與替身模型，避免開啟有既存對話的真實專案觸發進度模型費用。

### 一步一個 commit

1. 每個 `Pn-Sn` 是一個交付單位，包括相應程式、測試、必要說明與該步實際紀錄。各步標「新增」的檔名是建議，可依現況調整，實際名稱寫進當步紀錄。子項是該步的驗收條件。禁止累積多步後一次提交，禁止 squash。若需再拆出可獨立交付的工作，先在當步紀錄給它獨立後綴，再逐一提交。
2. 完成該步檢查，更新 [build-log.md](build-log.md) 的狀態與事件。只挑本步變更。首次執行時如本計劃尚未追蹤，確認來源後將本包隨首個步驟納入。用 限定本步路徑的 `git diff --cached --check` 及實際 staged diff 確認範圍。若 index 有他人檔案，採精確檔案範圍提交且保留原本暫存狀態，勿將混有他人變更的整個檔案提交。
3. 提交主旨含唯一識別，例如 `refactor(skills): unify research-writting [P1-S1]`。核對 `git show --stat --oneline HEAD`、`git diff --check HEAD^ HEAD` 與 `git status --short --branch`。查詢步驟用 `git log --oneline --fixed-strings --grep='[P1-S1]'`。紀錄用步驟 ID 關聯當步，避免為填入自己的 SHA 再做一次提交。
4. 提交失敗先排除原因。不得跳過 hooks、變更 Git 身分、初始化 repo 或假裝已提交。沒有成功 commit 不得開始下一個實作步驟。仍可持續診斷、保留本步成果、記錄及做其他唯讀核對。

### 遇到問題直接紀錄並繼續

- 先重現、縮小原因、嘗試範圍內的修復及複驗。能修就修。記下具體現象、證據、影響、已試方法與可恢復條件，**不因問題或階段結束停下來詢問使用者**。
- 確實受阻時，狀態標 `Blocked`。可隔離且安全的成果連同問題紀錄，以 `[P1-S1-blocked-1]` 這類後綴獨立提交。若成果無法安全納入，只提交問題紀錄，保全未完成修改，不把它們混進其他步驟。這項提交不算通過該步。
- 有可執行的獨立工作就繼續。恢復時補做原步、驗收並獨立提交，保留先前紀錄。若連問題紀錄都無法提交，遵守上節第 4 點，報告尚未提交的確切範圍。所有可行工作用盡時，列出剩餘阻塞與恢復條件，不代填標 TBD 的欄位。
- 若現況與基線不同，可依同一目標調整路徑、測試或實作方式，於當步保存差異及理由。不得擴張範圍、降低驗收、改動 [GOALS.md](GOALS.md) 的決定、代填 TBD 或以另一個模型補救。

### 驗證環境與完成條件

依根目錄 `AGENTS.md` 及 `for_agents/verification.md`，在 Linux／WSL 使用既有 Conda `app` 環境。各步先跑對應測試，新增的測試必須包含在本步檢查內。原生視窗操作可提早驗證，統一在 P6-S1 結案前核對。缺少視窗時照常執行與提交可離線完成的步驟，記下待補項目，勿以離線測試冒充原生驗收。下面是基線已有的指令，從 repo 根目錄執行。啟動前核對可用性。各步的檢查指令同樣從 repo 根目錄執行，並假設已啟用 `app` 環境。

```bash
conda activate app
(cd app && poetry run pytest -q -p no:cacheprovider)
(cd app/desktop && npm test)
(cd app/desktop && npm run build)
(cd app/desktop/src-tauri && cargo test --locked)
```

凡變更方法、事件或 DTO，當步同步 `contract.json` 與適用的 `fixtures.json`、Python 驗證及分派、TypeScript 型別與 API、Rust 契約檢查。執行 `app/` 下的 `poetry run pytest -q tests/test_desktop_protocol_contract.py`、`app/desktop/` 下的 `npm test`，以及受影響的建置和 Rust 測試。不得放鬆通用驗證器來通過新欄位。

P6-S1 收尾時跑上列四組完整檢查，並核對 P2 至 P5 的原生桌面情境。任何必要檢查無法執行都保留缺口。替身模型只驗證路徑、範圍與權限，不能推論真實模型的寫作品質或判斷能力。

**產品完成**　G1 到 G8 有實證，P1-S1 到 P6-S1 共十二步各有獨立提交，必要檢查通過，無越界功能。P6-S2 還沒執行時也可以宣告產品完成，但 G9 必須標為「未驗證」，並寫明缺的是模型、費用授權還是兩者。

**結案後發現問題**　依 [P6-S2](build/phase-6-validation.md) 處理。移除小卡後，G8 以保留的手動管理與 Add to Writing 複驗結果為準，明列小卡已撤除，不再宣稱提供小卡。模型改動規格檔但未採用的內容沒有生效，記為模型行為失誤，不撤回產品完成判定。未採用的規格內容實際生效或正文越界修改時，立即撤回產品完成判定。修復並複驗通過前，產品與計劃都不得結案。續作時先查 [執行紀錄](build-log.md) 的未解決項目，不能只看過去的完成紀錄。

**計劃完成**　產品完成，加上 P6-S2 依兩個前提執行、評分並獨立提交，十三步全部有紀錄。標 TBD 的欄位不計入成果，也不得為了結案而補上。
