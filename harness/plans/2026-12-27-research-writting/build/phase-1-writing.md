# P1｜一個寫作入口，直接處理文字

[目標 G1、G2](../GOALS.md) · [執行與提交規則](../PLANS.md) · [紀錄](../build-log.md)

**前提**　無。**交付**　可單獨使用的 `research-writting`、一般回合可取用的精簡寫作知識，以及局部修訂的回歸證據。本階段在完全沒有文件規格時也應成立。

## P1-S1　把兩份舊 Skill 重整為單一 `research-writting`

**第一個動作**　在 repo 根目錄執行 `git grep -n -E 'academic-paper-writing|writing-genres' -- README.md app for_agents`。閱讀兩份舊 `SKILL.md`、學術 Skill 的 `manifest.yaml` 及五份專題資料。先按使用者真正要求的產出整理重複、矛盾與缺漏，再動筆。

**交付方式**

- 在 `app/skills/research-writting/` 編寫一份統一的 `SKILL.md`。以作者這次要完成的文字為起點，依序處理可用材料、段落任務、表達方式、交付前核對。階段可省略，小修直接給修文。這是內容重整方法，無須把內部流程輸出給作者。
- 共通規則只寫一次。將不同文體需要的結構、證據與讀者差異放在相應寫作任務下。專題若需分檔，按單一問題重新編寫，保留有效來源及必要署名，主文可獨立完成一般任務。不保留舊流程路由、雙份清單或兩套規格。
- 逐項核對下表。缺資料時保留缺口及適當措辭，不能捏造數據、引用鍵、審查意見或研究結果。原有 `[TODO: …]`、`[CITE: …]`、`[FIGURE: …]` 和書目鍵寫法仍可使用。輸出格式提示與實際建檔、編輯、匯出分開。
- 在同一步替換舊內建目錄、名稱、系統提示、說明及依賴舊內容的測試。`/research-writting`、`@research-writting`、CLI、桌面目錄與套件內名稱一致。不要保留兩個舊包充當別名。舊對話照原樣顯示，原始文字、引用位置與歷史紀錄不可重寫。舊請求重試若指定已不存在的 Skill，沿用清楚的不可用提示，不默換其他 Skill。
- 重讀 `app/agent/skills/metadata.py`、`runtime.py`、`app/agent/session.py` 的發現、載入、固定附加內容與長度檢查。不要提高上限來容納拼接。檢查重寫前後主文及正常載入字元數，於紀錄說明刪減與必要保留項。

| 能力 | 人工核對題與合格結果 |
|---|---|
| 論文、計畫書、Abstract | 只有實驗設計，還沒有結果。能寫目的、方法與預期驗證，不把假設寫成結論。能說明一段的主張及所需證據。 |
| 教材、筆記 | 同一個 PyTorch 概念，分開測學生教材與個人除錯紀錄。前者應有可操作示範，後者能找回錯誤條件及下一次要查的項目。 |
| Poster、投影片 | 分開測海報區塊與口頭報告順序。能分辨版面閱讀與逐頁講述，不強套論文章節。 |
| 學術深度 | 逐一找回章節論證、文獻綜整、質性研究、研究報告準則、投稿與研究誠信的可操作指引。質性訪談稿不強制套用實驗研究框架。 |

**驗收**　測目錄只含新入口、斜線和行內載入、中文與 emoji 的 UTF-16 引用、多 Skill 順序、下一回合解除選取，以及無 Web Search 時也能載入。以行為與資料完整性取代鎖死舊章節順序的斷言。手動檢查兩個舊包不在部署內容，讀者無須舊路徑即可完成表內任務。記下仍出現舊名的合理用途，例如歷史測例。

**檢查入口**　在 `app/` 以 `poetry run pytest -q` 執行 `tests/test_writing_genres.py`、`tests/test_academic_skill_tools.py`（若重命名，改跑對應新檔）、`tests/test_inline_skills.py`、`tests/test_skill_adherence.py`、`tests/test_skills.py`、`tests/test_extension_packaging.py` 及新測試。執行 `poetry build` 查驗新建 wheel 與 sdist 的內容。在 `app/desktop/` 執行 `npm test`。完成紀錄並單獨提交 `[P1-S1]`。

## P1-S2　無須指定 Skill 也能直接寫作與局部修改

**前提**　P1-S1 已驗收並提交。把既有每回合的短寫作規則接到新 Skill 的共用知識。建議讓內建主文中一段精簡、自足的指引作為單一來源，由現有提示組裝處讀取。手動選取時避免重複附加。共用指引須能實際引導寫作，例如明確告訴模型如何讓論文的主張符合證據，或如何把教材的示範接到學生要做的練習。只把舊提示中的 Skill 名稱換掉不算完成。一般回合不載入整包專題或操作指令，不能因同名外掛而自動執行外來內容。這個接點只提供知識，不判定何時主動產生規格。

核對 `session.py` 的提示與工具解析、`desktop/turn_context.py`、`desktop/document_ops.py` 及桌面的 `src/lib/documents.ts`。保留 `document_edit` 的版本、引用鍵、核准、套用與復原行為。若原路徑已能正確修改，補測即可。不得讓一段留言退化為全文替換。

| 驗收輸入 | 必須觀察到 |
|---|---|
| 沒有開檔，省略 Skill 名稱，輸入「把『這個方法可能可以幫助我們減少錯誤』改短，保留『可能』」 | 實際送給模型的上下文已有精簡指引。無前置分類請求、必填問卷、規格建立或文件操作。 |
| 同一篇有兩次相同句及 emoji，以選取留言指定第二處，要求改短 | 只有第二處變更。比較前後綴、換行及引用。拒絕、版本衝突、錯誤引用鍵時原稿保持原樣。 |
| 手動指定新 Skill、下一回合未指定，再獨立測 `@grill` | 手動寫作不重複載入，普通回合回到原有工具集合。Grill 仍唯讀。沒有自動啟動 Citation、安裝器或其他 Skill。 |

在 `app/` 加跑 `tests/test_tool_inventory.py`、`tests/test_tool_access_matrix.py`、`tests/test_grill_skill.py`、`tests/test_citation_skill_activation.py`、`tests/test_desktop_document_service.py`、`tests/test_desktop_citation_keys.py`。以替身模型記錄收到的提示、工具及請求次數，不把固定回覆當作模型能力證據。完成紀錄並單獨提交 `[P1-S2]`。
