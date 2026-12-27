# P5｜說出長期要求時的規格小卡

[目標 G8](../GOALS.md) · [執行與提交規則](../PLANS.md) · [紀錄](../build-log.md)

**前提**　P3 已驗收並提交。**交付**　作者說出往後都適用的要求時，回覆下方出現一張小卡，按一下才加入本稿規格。小卡自成一塊，拿掉它不影響 P2 的手動編輯和 Add to Writing。

## P5-S1　規格小卡

先核對 `document_edit` 在 `app/agent/desktop/service.py` 的註冊、`app/agent/session.py` 的本回合工具組合，以及 `session.turn` 結果從 `turn_ops.py` 到 `contract.json` 和畫面的路徑。

**做法**

- 新增一個沒有副作用的工具（建議名稱 `suggest_writing_requirement`），模型只提交一句候選要求。後端核對工具確實執行成功、所屬回合與目標文件仍相符，才隨成功的回合結果交給介面。不能只憑工具呼叫參數出卡。不解析回覆文字，不跳核准視窗，工具本身不寫任何檔案。
- 每回合最多一張。同一回合第二次提交時不再產生新卡。
- 按下後加到規格最後一行，走 P2 的保存與版本檢查。Bypass 也要按。
- 和現有條目矛盾時，改為開啟 `Writing`，讓作者自己改，不自動取代舊條目。建議由模型在提交時附上它認為牴觸的現有條目，後端核對那一行確實存在。
- 下次送出、換稿、換對話時消失。重播同一次提交時不再出現。忽略後不追問，也不因同一要求反覆出卡。不承諾跨對話永久不重複，也不另存作者忽略過什麼。
- 沒有開啟可管理規格的文件時不出卡，和 Add to Writing 條件相同。那時說的要求留在對話裡，P4 建稿時再整理。
- 不從修改次數推斷偏好，也不從一次修改推成往後的規則。

### 「這次」和「以後」分開

| 作者說 | 正文 | 規格 |
|---|---|---|
| 「這次刪掉例子」 | 改這次 | 不變，不出卡 |
| 「以後例子都放附錄」 | 不動 | 出卡 |
| 「把這節例子移到附錄，以後也一樣」 | 改這節 | 出卡 |
| 「後面都這樣寫，但不要存」 | 照做 | 不變，不出卡 |

作者按下加入之前，長期要求不算規格。這張表是判斷指引第 7 點的產品行為。模型會不會在對的時候提交，由作者在 P6-S2 試用時判斷。

### 可觀察結果

| 操作 | 必須觀察到 |
|---|---|
| 替身在一回合提交一句要求 | 回覆下方出現一張卡，寫出完整句子和目標文件。規格檔還沒變。 |
| 工具被拒或失敗、回合 Stop，或換稿後才收到舊結果 | 即使有呼叫參數也不出卡，規格不變。 |
| Ask 與 Bypass 各按一次加入 | 規格最後一行多出這句，版本前進，正文逐位元不變。 |
| 不理它，再送下一則訊息，或換稿、換對話 | 卡片消失，規格不變，沒有留下忽略紀錄。 |
| 同一回合提交兩次，或重播同一次提交 | 只有一張卡，重播時不出現。 |
| 候選要求和現有條目矛盾 | 開啟 `Writing`，舊條目原封不動。 |
| 規格在別處改過後才按 | 回報版本已變，不覆寫。 |
| 沒有開檔，或替身只在回覆文字裡寫「建議加入規格」 | 不出卡。 |
| 移除這個工具與卡片元件後重跑 P2 測試 | P2 全部照常通過。 |

**測試位置**　`app/tests/test_writing_suggestion.py`（新增）測工具、每回合上限、重播與版本。畫面補在 P2-S3 新增的 `app/desktop/tests/writing_spec.test.ts`。協定補在 `test_desktop_protocol_contract.py` 與 `app/desktop/tests/protocol.test.ts`。

**檢查指令**

```bash
(cd app && poetry run pytest -q tests/test_writing_suggestion.py tests/test_writing_spec_store.py tests/test_writing_spec_turns.py tests/test_tool_inventory.py tests/test_tool_access_matrix.py tests/test_desktop_turn_results.py tests/test_desktop_protocol_contract.py)
(cd app/desktop && npm test && npm run build)
(cd app/desktop/src-tauri && cargo test --locked)
```

README 補上小卡的出現條件和不理它會怎樣。原生視窗的卡片位置與鍵盤操作列入 P6-S1。完成紀錄並單獨提交 `[P5-S1]`。
