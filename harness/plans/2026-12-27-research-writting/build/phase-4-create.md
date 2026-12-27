# P4｜從當次新稿提案建立並開啟文件

[目標 G6](../GOALS.md) · [執行與提交規則](../PLANS.md) · [紀錄](../build-log.md)

**前提**　P3 已驗收並提交。**交付**　作者從尚未落檔的新稿提案建立原稿，在現有編輯器接續撰寫，文件規格獨立保存。不提供從現有稿轉成另一份作品的操作。

## P4-S1　讓桌面服務安全建立新稿

先核對 `app/agent/desktop/documents.py` 既有開檔需檔案存在的條件，及 `document_ops.py`、`approvals.py`、`service.py` 的版本、引用鍵與核准流程。在文件服務增加專用建立路徑，建議名稱 `document.create`。傳入的目標與正文必須對應作者確認的當次新稿，規格走 P2。不得讓任意模型回覆提供一段 shell 指令來落檔。

- 沿用已開專案、可編輯副檔名 `.md`、`.markdown`、`.tex`、UTF-8 及既有文字大小限制。檢查解析後父目錄仍在專案內，拒絕越界、同名及符號連結覆寫。不得為了建立新檔放寬舊開檔路徑。若該位置已無正文但殘留舊規格，建檔前回報衝突並保留原資料，不能默默繼承或覆寫。
- 建立前以空白原稿為基準核對所有新增的引用鍵，沿用現有書目邏輯。沿用 Ask／Bypass 的操作邊界。讓使用者知道要建立哪個檔案。即使略過核准，路徑、引用和禁止覆寫檢查依舊有效。
- 建檔時綁定作者當下採用的規格版本。規格是空的就只建立文件，不建立空的規格紀錄。
- 採不覆寫的建立方式，處理檢查後才出現的同名檔。成功後傳回可由現有開檔流程使用的快照。若檔案已建立但規格沒存成功，用綁定的同一版本重試，不改用後來編輯過的提案。若開啟失敗，只重試開啟。分別回報結果，保留成功建立的內容，不得刪稿、覆寫或自動產生第二份。

**可觀察結果**　各測一份 Markdown 與 LaTeX 新稿，正文、規格和版本都和作者確認的一致。拒絕核准、無效位置、超限、未知引用鍵及同名檔均不建立新稿或新規格，原有內容不變。作者把舊稿移走、保留原規格，再從 App 嘗試建立同名新稿時，舊規格位元組不變，原路徑沒有錯配的新稿。模擬規格保存失敗後把提案改掉再重試，存進去的仍是綁定的版本。寫入失敗、重複要求、建立後失去回覆時，重試前先核對實際檔案和所屬操作。無法確認是本次產物時保留檔案，回報衝突。

**測試位置**　`app/tests/test_document_create.py`（新增）測上述情境。中斷恢復補在 `test_desktop_crash_recovery.py`，協定補在 `test_desktop_protocol_contract.py` 與 `app/desktop/tests/protocol.test.ts`。

**檢查指令**

```bash
(cd app && poetry run pytest -q tests/test_document_create.py tests/test_writing_spec_store.py tests/test_desktop_documents.py tests/test_desktop_document_service.py tests/test_desktop_citation_keys.py tests/test_project_permissions.py tests/test_desktop_crash_recovery.py tests/test_desktop_protocol_contract.py)
(cd app/desktop && npm test && npm run build)
(cd app/desktop/src-tauri && cargo test --locked)
```

完成紀錄並單獨提交 `[P4-S1]`。

## P4-S2　接通建立、開啟與隔日續寫

**前提**　P4-S1。在 P3 新稿提案旁接上建立按鈕，文字寫明會一起採用規格，例如「建立文件並採用以上規格」。這一步只處理這次的新稿。

- 作者能看見目標、實際會寫入的正文與要沿用的規格。規格整理自看得到的對話中，作者明確說適用這份稿、還沒被推翻的要求。沿用 P3-S1 的結構化結果與篩選條件，推測的另外列出，不預先放入。未收到結構化結果時不自動預填。作者可直接編輯待採用文字。規格可以是空的。
- 不為了找齊舊要求而掃描所有對話。
- 只有提案、還沒有正文時，由同一 Agent 沿用 P3-S1 的唯讀限制準備正文，不能把規格說明或整串對話直接當原稿。作者確定這份內容和目的路徑後才走 P4-S1。

沿用 `app/desktop/src/App.tsx` 的未存變動保護、作業歸屬、快照基準、Outline 與 Citations 刷新。先處理切換文件可能導致的未存稿遺失，再建立及開啟。停用中的規格不因檔案切換自動恢復。README 更新新入口、規格保存與清除、支援格式、局部失敗的恢復方式，以及 Undo 和 Stop 能做到哪裡。現行維護文件若描述到變更點，同步更新。

### 可觀察結果

| 起點 | 實際操作 | 通過條件 |
|---|---|---|
| 空白專案 | 說明「實驗室 PyTorch 教材，學生會 Python」。按提出規格、試寫、修改一句要求，建立 `lecture.md`。 | 預覽階段沒有檔案。按鈕寫明會採用規格。建立後開啟唯一一份新稿，正文及規格各自正確，舊試寫內容不會誤存，推測的條目沒有混進規格。 |
| 新稿討論中有本次例外、已被取代的舊要求和明說不要保存的要求 | 同時提供一條仍適用本稿的要求。檢查預覽，手動改寫有效要求後按建立。 | 三種排除內容均未預填，重開後只有作者最後確認的文字。 |
| 沒有任何適用要求 | 直接從正文提案建立文件，規格留空。 | 文件建立成功，沒有空的規格紀錄，也沒有要求補填的提示。 |
| 隔天續寫 | 關閉並重開，選同一專案、另一對話，開啟 `lecture.md`。指定一段修改，再停用規格。 | 送出內容帶對應版本，局部變更不碰相鄰文字。停用後下個新回合不再帶該規格。 |
| 半篇論文 | 對現有 `thesis.tex` 重新分析後取消，再用選取留言改一句。 | 沒有改規格、沒有產生另一份作品，只改已指定文字。 |
| 只有提案、沒有正文 | 在 Ask 與 Bypass 下各從新稿提案準備正文，讓模型嘗試寫檔，分別測 Stop 與預覽後取消。 | 確定建檔前沒有新檔、規格或書目變更，取消後可回到提案。 |
| 取消與恢復 | 測未存稿取消切換、Ask 拒絕、Bypass 同名衝突、建檔後開啟失敗再恢復。 | 不丟失未存正文、不覆寫其他稿件、不重複建檔，介面顯示與硬碟結果相符。 |

**測試位置**　`app/tests/test_writing_create_flow.py`（新增）以桌面服務和替身模型走完上表。畫面補在 `app/desktop/tests/writing_proposal.test.ts` 與 `documents.test.ts`。

**檢查指令**

```bash
(cd app && poetry run pytest -q tests/test_writing_create_flow.py tests/test_document_create.py tests/test_writing_proposal_turns.py tests/test_writing_spec_turns.py tests/test_desktop_document_service.py tests/test_project_permissions.py)
(cd app/desktop && npm test && npm run build)
```

使用隔離的測試專案與本機替身走原生桌面操作，保留可重現的操作與觀察。若環境只支援離線服務或元件測試，分列已驗證與未驗證部分，未驗證的列入 P6-S1。完整檢查和產品結案在 P6-S1 進行。將實測結果與限制寫入紀錄，單獨提交 `[P4-S2]`。
