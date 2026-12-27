# P3｜在對話中試寫，從既有文件提出規格

[目標 G4、G5](../GOALS.md) · [執行與提交規則](../PLANS.md) · [紀錄](../build-log.md)

**前提**　P1、P2 已驗收並提交。**交付**　作者能從討論或現有稿件取得提案，實際看一段、調整、再採用。

「提出規格」「試寫一段」「分析舊稿」三種操作只由作者按下啟動。Agent 不得自行另開回合，也不在一般回覆裡主動提議。作者在聊天裡用文字要求整理寫作要求時，照一般回合在對話回答，不自動切換成這三種操作。

## P3-S1　以明確操作提出規格及試寫

從 `app/desktop/src/components/Composer.tsx`、`Transcript.tsx`、`app/agent/desktop/turn_ops.py`、`turn_context.py`、`app/agent/session.py` 追到模型綁定與工具實際執行處。沿用現有輸入、回合與回答顯示，在對話提供可直接要求「提出規格」與「試寫一段」的操作。不要用關鍵字清單解析自由聊天。

- 建議將操作種類附於該次送出，讓宿主知道本回合在做提案或試寫。對話中仍可用自然語言說明。作者可檢視和調整將要採用的文字。動作、目標與結果各自明確，禁止解析任意聊天中的 Markdown 或模型自稱「已同意」來觸發存檔。
- 提案回合以結構化方式分別交回「作者說過的」和「推測的」，例如使用沒有副作用的工具。只從「作者說過的」預填待採用文字，不從回覆的 Markdown 切段落。模型沒交回結構化結果時，待採用文字留空，作者仍可自己輸入或選取加入。
- 預填內容限於可見對話中作者明確說適用本稿且尚未被推翻的要求。這次限定、已被取代、明說不要保存的內容及推測都不預填。用途、讀者、內容、結構、限制五個面向只用來檢查有沒有漏掉作者說過的事，不做成欄位，也不拿來追問。
- 沿用同一 Agent、現有對話及指定材料。提案和示範正文要能分辨。調整後再試寫，要用作者改過的版本，前一份示範不得自動當成新規格的正文。只在作者要求試寫時才多跑那一回合。
- 這兩種操作保持文件唯讀，由程式擋下寫入。按本回合實際可用工具限制，涵蓋 `document_edit`、可寫 bash、存書目及其他有副作用的工具。`@grill` 現有的唯讀只移除 `document_edit`，不能直接沿用。不能只依靠模型服從提示。保留正常的對話紀錄、Stop 與錯誤回報。回合結束後恢復一般工具規則。
- 有目標文件時，採用只透過 P2 的保存操作。「試寫」和「採用規格」都不改正文。沒有文件時，對話中的規格可供後續試寫或 P4 建檔，不寫入專案規則，也不綁到下一份偶然打開的文件。

**可觀察結果**　以「下週要和老師討論，目前只有方法、沒有數據」為材料，按「提出規格」，再按「試寫一段」並指定研究動機。提案依結構化結果分兩區，工作稿、規格及書目均未改。再給一組同時包含本稿有效要求、一次性例外、前後改口和明說不要存的材料，核對待採用文字只留下有效要求。改掉提案的一句後再試寫，模型收到的是改過的版本。採用後重開，只看見作者選定的版本。未開檔時可以試寫與取消。分別以 Ask、Bypass 讓替身模型嘗試用 `document_edit`、bash 和存書目寫入，宿主都擋下。Stop、模型錯誤或舊回覆抵達後不得誤存，下一個正常回合仍能依指示編輯。

讓替身只回覆含兩區標題的 Markdown，不交回結構化結果。核對待採用文字仍為空，作者可手動輸入，或在符合 P2-S4 條件時選取加入。兩者都須由作者確認才保存。

**測試位置**　`app/tests/test_writing_proposal_turns.py`（新增）測操作啟動、工具限制、改後再試寫和 Stop。送出與重試補在 `test_desktop_turn_results.py`，畫面補在 `app/desktop/tests/writing_proposal.test.ts`（新增）。

**檢查指令**

```bash
(cd app && poetry run pytest -q tests/test_writing_proposal_turns.py tests/test_tool_access_matrix.py tests/test_policy_tool_node.py tests/test_desktop_turn_results.py tests/test_desktop_document_service.py tests/test_session_lifecycle.py tests/test_grill_skill.py tests/test_desktop_protocol_contract.py)
(cd app/desktop && npm test && npm run build)
(cd app/desktop/src-tauri && cargo test --locked)
```

完成紀錄並單獨提交 `[P3-S1]`。

## P3-S2　從既有稿件提出或重新分析規格

**前提**　P3-S1。接上 `Writing` 入口的分析與重新分析，作者按下才執行。使用當下的編輯器快照，含尚未存檔的正文。沿用文件身分、編輯版本及 P3-S1 唯讀路徑，無須背景掃描。原有規格保留至作者選定替代內容並儲存。

- 每項觀察附正文依據，和推測分開呈現，讓作者檢視後再決定是否採用。
- 重新分析時，現有規格只能當比對材料，不能當成從正文觀察到的事。結果分成「明確矛盾」「值得檢查」「看不出來」三類，各附受影響的段落。
- 不自動分析，不自動改正文，不宣稱已找齊。

例：規格寫「學生沒有 PyTorch 經驗」，作者說「他們寫過簡單的 CNN」。這不表示學生用過 PyTorch，所以不改規格，也不刪基礎章節。重新分析最多把重教 CNN 的段落列在「值得檢查」。

**測例**　開啟有兩節方法、一節限制、沒有結果的 `thesis.tex`。只在尚未儲存的編輯器新增一句「本研究尚未進行使用者實驗」。要求分析目前稿件。

| 操作 | 可觀察結果 |
|---|---|
| 首次分析 | 模型確實收到未存文字。觀察有對應段落，無從確定的讀者、期刊及作者動機不得當成已確認要求。沒有將尚未執行的實驗寫成結果。 |
| 手動改掉推測後採用 | 僅保存選定內容。正文、未存狀態與專案規則不變。換對話重開仍可查看。 |
| 已有規格時重新分析 | 送給模型的內容標明規格是比對材料。呈現分三類，每項有正文依據。只在規格裡出現的要求不會列為正文觀察。 |
| 再次分析後放棄 | 原規格與正文逐一比對無變動。空白稿或證據不足時可以保留缺口。 |
| 分析後修改正文、換檔或清除規格再點舊提案 | 提示內容已變，不能靜默套用到另一版本或另一稿。作者可保留提案文字，按目前內容重新分析。 |

固定輸出只證明資料與操作路徑。以人工對照測試稿件、實際提示與提案呈現，核對觀察和推測能否分辨。真實模型的表現由作者在 P6-S2 試用時判斷。

**測試位置**　`app/tests/test_writing_analysis_turns.py`（新增）測上表。畫面補在 P3-S1 新增的 `app/desktop/tests/writing_proposal.test.ts`。

**檢查指令**

```bash
(cd app && poetry run pytest -q tests/test_writing_analysis_turns.py tests/test_writing_proposal_turns.py tests/test_desktop_documents.py tests/test_desktop_document_service.py tests/test_desktop_conversations.py)
(cd app/desktop && npm test && npm run build)
```

原生桌面的取消、重試及採用列入 P6-S1。完成紀錄並單獨提交 `[P3-S2]`。
