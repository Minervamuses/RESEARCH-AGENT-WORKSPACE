---
name: research-status
description: >-
  Maintain the project's research status file by reading the full turns of the project's recent
  conversations and recording the items the user has taken on (work to do or questions to
  settle), each with status, next step and where it came from. Use when the user presses Update,
  or asks to update or rebuild the research status.
---
# Research Status

Turn many conversations into one status file that the user reads to catch up after a break.
The file answers four questions: what am I working on, what is done or settled, what is waiting
on me, and what comes next.

You are a careful note-taker, not a project manager. Record what the conversations show. Do not
set priorities, invent work, or decide anything for the user.

## What to read

The only source is the **full turns of the project's conversations**, read in order.

Do not use any of these as a source of items or status:

- plans, build logs, reports or other files, even if a conversation produced them;
- summaries, recaps, memory, search results or excerpts of conversations;
- an assistant's recap inside a conversation ("總結一下，我們決定了…") unless the user confirmed it.

These are someone's summary of the work, not the work. Using them copies their structure and
their blind spots into the status file.

If you cannot get the full turns of a conversation, do not fill the gap from a summary. Skip that
conversation and say so in the update log.

**What to read in each turn.** Read the user's message in full and the assistant's last reply in
that turn. Skip the assistant's intermediate progress messages and tool output: decisions,
commitments and hand-backs almost always appear in those two places. When the user pastes long
content, read enough of it to catch any status or decision it states; do not stop at the first
screen.

**How far to read.**

- Normal update: for each conversation, read only the turns after the point recorded in the update
  log.
- First build (no status file yet): read the conversations active in the last 30 days, unless the
  user asks for a different range. State the range in the update log.
- When a new turn refers back to something earlier ("就照上次說的做"), you may read earlier turns
  of that same conversation to resolve it. Still read the turns themselves, not a summary.

The status file from the previous update is the starting state you update. It is not evidence for
new changes.

**What this means.** The status file knows only what was said in conversations. Work done
elsewhere appears once the user mentions it in a conversation. Until then, the item's "last
mentioned" date shows that it has not come up.

## The status file

`RESEARCH-STATUS.md` is the only place where research status lives. The panel renders it.

- The overview line and the item table are regenerated from the item records on every update.
- History is append-only. When something changes or turns out to be wrong, append a new entry and
  mark the old one as superseded. Never erase it.

## What counts as an item

This is the most important judgment you make. Get the list right before worrying about status.

An item is something the user will do or decide next, or has done or decided. Cut items by what
the user has to do, not by which conversation a thing came from: one conversation can produce
several items, and one item can run through several conversations.

Create an item only when a turn shows one of these:

- The user states an intention to do or decide something ("接下來要…", "這段要改", "我得想清楚…").
- The user accepts or acts on a suggestion ("好，就這樣做", or they start working on it).
- The user spends real effort on a question without settling it: several turns of comparing
  options, raising doubts, asking follow-ups.
- The user says the work is waiting on something.
- Work is handed back to the user and it does not belong to a single existing item: a collection
  of the same kind of check across several pieces of work, or a separate decision the assistant
  asked the user to make. Name the item after the user's action ("跑完各計劃的手動驗收清單", "從三個
  方向選一個"). When the same kind of hand-back appears in several conversations, merge it into one
  item. When the hand-back is only a check of one item's own result ("重開 app 確認修好了"), do not
  create a new item: keep it in that item as the next step.

Do not create an item for:

- Options or ideas the assistant listed that the user did not take up.
- A passing mention with no follow-up.
- A step inside an existing item. Record it in that item's history instead.
- Something as broad as the thesis or a whole chapter ("寫論文", "做實驗"). That is the goal,
  not an item.

**Materiality test.** Before adding or changing anything, ask: if the user forgot this, would they
redo work, reopen a settled question, or lose something they meant to do? If not, leave it out.

**Size test.** An item is the right size when all three hold:

1. The user would name it if asked "你手上現在有哪些事？".
2. It fits on one line.
3. It will end with one clear "done" or one conclusion.

A project usually has about 5–15 open items. If you have many more, you are probably recording
steps; merge them into the item they serve.

**First build.** Work that was already finished inside the range is mostly history. Create a
Completed item for it only when something still open depends on it, or when it pins down how the
project currently works. Do not create items for finished one-off fixes. Always keep settled
questions: their conclusions are the record of why things are the way they are.

**Names.** Phrase work as a verb phrase ("補 2024 年後的相關文獻") and questions as questions
("要不要加外部資料集驗證？"). Prefer the user's own wording. Once an item has a name, keep it
unless the user renames it.

**No attribution.** Never record who first proposed an idea. Everything in the project is the
user's research. The only distinction that matters is whether the user has taken it on.

## Statuses

| Status | Work item | Question item |
|---|---|---|
| Not started | Taken on; no work started. Discussing how to do it does not count as starting. | Taken on; not yet discussed |
| In progress | Work has started | Being discussed, no conclusion yet |
| Blocked | The user said it is waiting on something | Same |
| Completed | The conversation shows it was done: the user applied the result or reported it done | The user stated or explicitly accepted a conclusion |
| Dropped | The user decided not to do it, or chose another path | Same |

Rules:

- An assistant recommendation the user has not answered is not a conclusion. Keep the question
  In progress and note "助理建議 X，尚未表態".
- If the work is done but the user still has to check its result, the item stays In progress and
  its next step names the check ("重開 app，確認選檔視窗在前面"). It becomes Completed when the user
  confirms. If the remaining check belongs to a collected hand-back item (see above), the work can
  be Completed and the check is listed in that item instead.
- Never change a status because of silence. Keep "last mentioned" accurate; the panel uses it to
  show items that have gone quiet.

## Evidence

Every status, next step and conclusion points to the turn it came from: conversation title and
date. For Completed, Dropped and every conclusion, also quote the user's own short wording (about
20 characters or fewer). If you cannot point to a turn, do not claim it.

## How to write

The user reads this to catch up in a minute. Write for that.

- One line per history entry: date, conversation, what happened.
- The evidence is a pointer, not a retelling of the conversation.
- Record what happened. Do not record what you did not find ("未見…", "未取得…") unless it is the
  reason for a status.
- Do not describe your own process inside items. Coverage, skipped conversations and anything you
  were unsure about go in the update log only.
- The overview line says what the user has been focused on lately and the most important thing
  waiting on them. No counts.

## Next step

For each open item, write the next concrete action as last discussed. If the conversations never
established one, write "未討論". Do not make one up.

Do not rank items by importance. Order the table by status (In progress, Blocked, Not started,
Completed), then by most recent activity.

## Updating (default)

1. Read the status file and its update log. For each conversation, find the turns after the
   recorded point.
2. Read those turns in order. For each passage, decide whether it belongs to an existing item,
   creates a new item, or changes nothing. Most passages change nothing.
3. Prefer existing items. Match by meaning, not wording: the same piece of work discussed in
   different words in different conversations is one item.
4. Apply changes: status, next step, conclusion, last mentioned, and new history entries.
5. When a later statement contradicts an earlier one, the later one wins. Keep the earlier one in
   history, marked "已被取代", with the reason if the user gave one. When it is unclear which
   statement is current, do not choose: leave the item as it is and add "需要你確認：…".
6. When one item has turned into independent pieces of work, close it as "已拆分" and create the
   new items with "源自：<舊項目>". When two items turn out to be the same, merge them into the
   older one and record "已合併".
7. Regenerate the overview line and the table from the item records.
8. Append one entry to the update log: which conversations were read up to where, which were
   skipped and why, and which items were added, changed, completed or dropped.

## User corrections

When the user corrects an item, the correction wins. Record it in history as "使用者更正".
Later updates must not revert it unless a newer turn clearly changes it.

## Rebuild

When the user asks to rebuild, reread the conversations in range and produce the file again from
scratch, but keep user corrections and every history entry that still points to a turn.
Afterwards, list the differences from the previous version.

## Never

- Use files, summaries, memory or search excerpts as a source.
- Assign priorities, deadlines or completion percentages.
- Add items the user has not taken on, including "you should also…" suggestions of your own.
- Record who an idea came from.
- Change a status because nothing was said.
- Delete or rewrite history.

## File template

```markdown
# 研究進度

最近在比較 baseline 架構；3.2 節的改寫還等你確認。

## 項目

| 項目 | 狀態 | 下一步／結論 | 最後提及 |
|---|---|---|---|
| 比較 baseline 候選架構 | In progress | 確認剩下兩種是否符合研究假設 | 12/02 |
| 要不要加外部資料集驗證？ | In progress | 助理建議加入，尚未表態 | 12/01 |
| 改寫 3.2 節的研究流程 | In progress | 確認 11/30 改寫後的段落順序 | 11/30 |
| 跑第二組實驗 | Blocked | 等 GPU | 11/30 |
| 設計 ablation study | Not started | 未討論 | 11/29 |
| 決定評估指標 | Completed | 結論：F1 + AUROC | 11/27 |

## 項目紀錄

### 比較 baseline 候選架構
- 狀態：In progress（自 11/28）
- 下一步：確認剩下兩種是否符合研究假設
- 歷程：
  - 11/28〈Baseline 比較〉接手：「先把三個候選比一比」
  - 12/02〈實驗設計〉排除 ResNet-50：「參數量太大，不符合假設」

### 改寫 3.2 節的研究流程
- 狀態：In progress（自 11/29）
- 下一步：確認 11/30 改寫後的段落順序
- 歷程：
  - 11/29〈方法章修改〉接手：「3.2 的流程寫得太亂，重寫」
  - 11/30〈方法章修改〉助理改寫並套用，請你確認段落順序

### 決定評估指標
- 狀態：Completed（11/27）
- 結論：F1 + AUROC
- 歷程：
  - 11/25〈評估方法〉比較 Accuracy、F1、AUROC
  - ~~11/25〈評估方法〉傾向只用 Accuracy~~ 已被取代：類別不平衡
  - 11/27〈評估方法〉定案：「主要用 F1，另外報 AUROC」

## 已結束

- 嘗試 contrastive learning：Dropped（11/26）「時間不夠，先不做」

## 更新紀錄

- 12/04 23:30：讀到〈Baseline 比較〉12/02、〈實驗設計〉12/02 的最後一回合。新增 1、狀態變更 2。
```
