"""Research status derived exclusively from the opened project's saved turns."""

import asyncio
import hashlib
import json
import logging
import os
import tempfile
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any, Literal

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, ValidationError

from agent.config import AgentConfig
from agent.conversations import ConversationError, ConversationRepository
from agent.conversations.models import author_words
from agent.desktop.errors import DesktopServiceError, EventSink
from agent.desktop.project import ProjectConflictError, ProjectError, project_conversations
from agent.desktop.protocol import ProtocolError, encode_success_result
from agent.desktop.writing_actions import find_passage
from agent.local_work import await_sync_work
from agent.llm import get_chat_model

logger = logging.getLogger(__name__)

# Longest wait for one batch. Ordinary turns have Stop; this update runs unasked.
MODEL_TIMEOUT_SECONDS = 180.0


class Source(BaseModel):
    conversationId: str
    title: str
    turnNumber: int
    turnId: str
    date: str


class Turn(BaseModel):
    source: Source
    # The author's own words, and the only text a quote may come from.
    user: str
    assistant: str
    # The start of each passage the author commented on, so "change this" means something.
    passages: list[str] = []


def _passages(turn) -> list[str]:
    references = (turn.submitted_context or {}).get("references", ())
    return [" ".join(item["text"][:_PASSAGE_CHARS].split()) for item in references]


def _load_turns(repository: ConversationRepository, project_id: str, conversation_id: str):
    document = repository.load(conversation_id).document
    if document.project_id != project_id:
        raise ProjectConflictError("conversation belongs to a different project")
    return document.turns


def new_turns(
    repository: ConversationRepository, project_id: str, positions: dict[str, int],
    gaps: dict[str, list[int]],
) -> tuple[list[Turn], dict[str, int], dict[str, list[int]], list[str]]:
    """Read new turns and revisit gaps that can be completed in place by Retry."""
    pending = []
    through = positions.copy()
    remaining: dict[str, list[int]] = {}
    skipped = []
    for summary in project_conversations(project_id, repository):
        key = summary.conversation_id
        start = positions.get(key, 0)
        revisit = set(gaps.get(key, ()))
        if start == summary.turn_count and not revisit:
            continue
        if start > summary.turn_count:
            raise ProjectConflictError("Recorded research status exceeds the saved conversation.")
        turns = _load_turns(repository, project_id, key)
        title = summary.title or key
        for turn in turns:
            number = turn.turn_number
            if number <= start and number not in revisit:
                continue
            if turn.kind == "conversational" and turn.state != "completed":
                failure = turn.failure
                if turn.state == "pending" or (failure.retryable and failure.code != "cancelled"):
                    remaining.setdefault(key, []).append(number)
                    if failure is not None:
                        skipped.append(f"略過〈{title}〉({key}) 第 {number} 回合缺少最終回覆")
                    continue
                # Stopped or unretryable: no answer will ever come, so do not wait for one.
            through[key] = max(start, number)
            if turn.kind != "conversational" or turn.state != "completed":
                continue
            source = Source(
                conversationId=key, title=title, turnNumber=turn.turn_number,
                turnId=turn.turn_id, date=turn.submitted_at,
            )
            pending.append(Turn(
                source=source, user=author_words(turn), assistant=turn.assistant_output, passages=_passages(turn),
            ))
    pending.sort(key=lambda turn: datetime.fromisoformat(turn.source.date))
    return pending, through, remaining, skipped


Status = Literal["進行中", "受阻", "未開始", "已完成", "已定案", "已放棄"]
_BATCH_CHARS = 48_000
_PASSAGE_CHARS = 300
STATUS_FILENAME = "RESEARCH-STATUS.md"
_PROMPT_PATH = Path(__file__).with_name("research_status_prompt.md")


class Event(BaseModel):
    status: Status
    nextStep: str
    note: str = Field(min_length=1)
    quote: str


class Change(Event):
    source: int = Field(ge=1)
    name: str = Field(min_length=1)
    previousName: str = ""
    supersedes: bool = False


class BatchResult(BaseModel):
    overview: str = Field(min_length=1)
    changes: list[Change]
    warnings: list[str] = []
    lookback: list[int] = []


class Entry(Event):
    source: Source
    superseded: bool = False


class Report(BaseModel):
    projectId: str
    overview: str = ""
    items: dict[str, list[Entry]] = {}
    positions: dict[str, int] = {}
    # Turns at or below the position that still have to be read.
    gaps: dict[str, list[int]] = {}
    skipped: list[str] = []
    log: list[str] = []
    updatedAt: str | None = None
    # Of the visible text above the data block; tells a hand-edited file from ours.
    bodyHash: str = ""


def _batches(turns: list[Turn]):
    """Keep pairs together unless a single turn exceeds the batch budget."""
    batch = []
    size = 0
    for turn in turns:
        length = len(turn.user) + len(turn.assistant) + sum(map(len, turn.passages))
        if batch and (size + length > _BATCH_CHARS or len(batch) >= 80):
            yield batch
            batch, size = [], 0
        if length > _BATCH_CHARS:
            split = len(turn.user)
            for start in range(0, length, _BATCH_CHARS):
                end = start + _BATCH_CHARS
                yield [Turn(
                    source=turn.source, user=turn.user[start:end],
                    assistant=turn.assistant[max(0, start - split):max(0, end - split)],
                    passages=[] if start else turn.passages,
                )]
        else:
            batch.append(turn)
            size += length
    if batch:
        yield batch


def _earlier(repository, project_id, batch, indices):
    """Only resolve references against earlier originals in the same conversation."""
    earlier = []
    remaining = _BATCH_CHARS
    for index in dict.fromkeys(indices):
        if not 1 <= index <= len(batch):
            continue
        source = batch[index - 1].source
        try:
            turns = _load_turns(repository, project_id, source.conversationId)
        except (ConversationError, ProjectError):
            continue  # The conversation was deleted during the update.
        for turn in reversed(turns[:source.turnNumber - 1]):
            if turn.kind != "conversational" or turn.state != "completed":
                continue
            words = author_words(turn)
            remaining -= len(words) + len(turn.assistant_output)
            if remaining < 0:
                break
            earlier.append(dict(
                forIndex=index, turnNumber=turn.turn_number, date=turn.submitted_at,
                user=words, assistant=turn.assistant_output, passages=_passages(turn),
            ))
    return earlier[::-1]


def _rejection(report: Report, batch: list[Turn], change: Change) -> str | None:
    """Why one change from the model cannot be used, or None."""
    if not 1 <= change.source <= len(batch):
        return "引用了不存在的回合"
    if not change.name.strip():
        return "沒有項目名稱"
    if change.quote.strip():
        if find_passage(change.quote, batch[change.source - 1].user) is None:
            return "引文不在你的訊息裡"
    elif change.status in ("已完成", "已定案", "已放棄"):
        return f"「{change.status}」缺少你的確認"
    if change.previousName and change.previousName not in report.items:
        return f"找不到原項目〈{change.previousName}〉"
    return None


def _date(entry: Entry) -> datetime:
    return datetime.fromisoformat(entry.source.date)


def _apply(report: Report, batch: list[Turn], result: BatchResult) -> list[str]:
    """Apply one batch; a change that fails its check is left out and named in the result."""
    rejected = []
    for change in sorted(result.changes, key=lambda c: c.source):
        reason = _rejection(report, batch, change)
        if reason is not None:
            rejected.append(f"未採用〈{change.name.strip()}〉的一項變更：{reason}")
            continue
        turn = batch[change.source - 1]
        name = change.name.strip()
        quote = find_passage(change.quote, turn.user)
        if change.previousName and change.previousName != name:
            # Renaming onto an existing item means the two are the same item.
            history = report.items.pop(change.previousName) + report.items.pop(name, [])
            report.items[name] = sorted(history, key=_date)
        history = report.items.setdefault(name, [])
        entry = Entry(
            source=turn.source, status=change.status, note=change.note,
            nextStep=change.nextStep.strip() or "未討論", quote=quote[0] if quote else "",
        )
        if history and history[-1] == entry:
            continue
        if history and _date(entry) < _date(history[-1]):
            # An older turn may complete after a newer decision.
            entry.superseded = True
        elif history and change.supersedes:
            history[-1].superseded = True
        history.append(entry)
        if entry.superseded:
            history.sort(key=_date)
    report.overview = result.overview
    return rejected


async def _ask(model, report: Report, batch: list[Turn], repository: ConversationRepository) -> BatchResult:
    """One batch's structured answer, with earlier turns supplied once if it asks for them."""
    system = SystemMessage(content=_PROMPT_PATH.read_text(encoding="utf-8"))
    payload = {
        "overview": report.overview,
        "items": {name: entries[-1].model_dump() for name, entries in report.items.items()},
        "turns": [dict(index=i, **t.model_dump()) for i, t in enumerate(batch, 1)],
    }
    while True:
        message = HumanMessage(content=json.dumps(payload, ensure_ascii=False))
        try:
            async with asyncio.timeout(MODEL_TIMEOUT_SECONDS):
                result = await model.ainvoke([system, message])
        except TimeoutError as exc:
            raise DesktopServiceError(
                "PROVIDER_REQUEST_FAILED",
                "The model provider did not finish the research status update in time.",
                retryable=True,
            ) from exc
        except (OutputParserException, ValidationError) as exc:
            raise DesktopServiceError(
                "PROVIDER_REQUEST_FAILED",
                "The model returned a research status update that could not be read.",
                retryable=True,
            ) from exc
        if not result.lookback or "earlier" in payload:
            return result
        payload["earlier"] = await asyncio.to_thread(
            _earlier, repository, report.projectId, batch, result.lookback,
        )


_ORDER = {"進行中": 0, "受阻": 1, "未開始": 2, "已完成": 3, "已定案": 3, "已放棄": 4}
_MARKER = "<!-- research-status\n"


def _ordered(report: Report):
    return sorted(report.items.items(), key=lambda item: (
        _ORDER[item[1][-1].status], -datetime.fromisoformat(item[1][-1].source.date).timestamp(),
    ))


def panel_data(report: Report, *, pending: int = 0, edited: bool = False) -> dict[str, Any]:
    """Return the ordered sidebar records without the private update log and cursors."""
    return {
        "projectId": report.projectId, "overview": report.overview,
        "updatedAt": report.updatedAt, "skipped": report.skipped,
        "pendingTurns": pending, "edited": edited,
        "items": [
            {"name": name, "history": [entry.model_dump() for entry in history]}
            for name, history in _ordered(report)
        ],
    }


def _text(value: str) -> str:
    return escape(" ".join(value.splitlines()), quote=False).replace("|", "&#124;")


def _body(report: Report) -> str:
    lines = [
        "# 研究進度", "", _text(report.overview), "", "## 項目", "",
        "| 項目 | 狀態 | 下一步／結論 | 最後提及 |", "|---|---|---|---|",
    ]
    ordered = _ordered(report)
    for name, history in ordered:
        last = history[-1]
        if last.status != "已放棄":
            lines.append(
                f"| {_text(name)} | {last.status} | {_text(last.nextStep)} | {last.source.date[:10]} |"
            )
    lines.extend(["", "## 項目紀錄"])
    for name, history in ordered:
        lines.extend(["", "### " + _text(name)])
        for entry in history:
            source = entry.source
            line = (
                f"{source.date[:10]}〈{_text(source.title)}〉第 {source.turnNumber} 回合"
                f"（{entry.status}）{_text(entry.note)}　{_text(entry.nextStep)}"
            )
            if entry.quote:
                line += f"「{_text(entry.quote)}」"
            if entry.superseded:
                line = f"~~{line}~~ 已被取代"
            lines.append("- " + line)
    lines.extend(["", "## 更新紀錄", ""])
    lines.extend("- " + _text(entry) for entry in report.log)
    return "\n".join(lines) + "\n\n"


def _hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _markdown(report: Report) -> str:
    # Keep exact turn IDs and cursors in this file, outside the rendered Markdown.
    body = _body(report)
    data = report.model_copy(update={"bodyHash": _hash(body)}).model_dump_json()
    return body + _MARKER + data.replace("<", r"\u003c").replace(">", r"\u003e") + "\n-->\n"


def _read(path: Path) -> str | None:
    if path.is_symlink():
        raise ProjectConflictError(f"{STATUS_FILENAME} cannot be a symbolic link.")
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def read_report(root: Path, project_id: str) -> tuple[Report, str | None, bool]:
    """The saved report, the file's exact text, and whether its visible part was edited by hand.

    The data block is the record; the text above it is only a rendering. A file
    without a readable block, or of another project, is not ours to replace.
    """
    text = _read(root / STATUS_FILENAME)
    if text is None:
        return Report(projectId=project_id), None, False
    body, marker, data = text.rpartition(_MARKER)
    try:
        report = Report.model_validate_json(data.strip().removesuffix("-->"))
    except ValueError:
        report = None
    if not marker or report is None or report.projectId != project_id:
        raise ProjectConflictError(f"{STATUS_FILENAME} is unrecognized or belongs to another project.")
    return report, text, _hash(body) != (report.bodyHash or _hash(_body(report)))


def _save(root: Path, report: Report, previous: str | None) -> str:
    # Never advance cursors if the new panel cannot cross the desktop wire.
    try:
        encode_success_result("00000000-0000-4000-8000-000000000000", "research.status", panel_data(report))
    except ProtocolError as exc:
        raise ProjectError(f"Cannot display the updated research status: {exc}") from exc
    path = root / STATUS_FILENAME
    text = _markdown(report)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", prefix=".RESEARCH-STATUS.", dir=root, delete=False,
    ) as temporary:
        staging = Path(temporary.name)
        try:
            temporary.write(text)
            temporary.flush()
            os.fsync(temporary.fileno())
            if _read(path) != previous:
                raise ProjectConflictError(f"{STATUS_FILENAME} changed during the update.")
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)
    return text


def read_status(project: dict[str, Any], repository: ConversationRepository) -> dict[str, Any]:
    """The saved report and how many turns it does not cover yet; never calls a model."""
    report, _text, edited = read_report(Path(project["rootPath"]), project["projectId"])
    turns, *_ = new_turns(repository, report.projectId, report.positions, report.gaps)
    return panel_data(report, pending=len(turns), edited=edited)


async def update_status(
    project: dict[str, Any], repository: ConversationRepository, config: AgentConfig,
    progress: EventSink | None = None,
) -> dict[str, Any]:
    """Read the new turns batch by batch, saving after each, without touching any chat."""
    root = Path(project["rootPath"])
    report, previous, edited = await asyncio.to_thread(read_report, root, project["projectId"])
    turns, through, gaps, skipped = await asyncio.to_thread(
        new_turns, repository, report.projectId, report.positions, report.gaps,
    )
    if not turns and not edited and (through, gaps) == (report.positions, report.gaps):
        return panel_data(report)
    started = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    notes = ["首次涵蓋全部歷史" if previous is None else "增量更新"]
    if edited:
        backup = f"RESEARCH-STATUS.edited-{started.replace(':', '')}.md"
        await await_sync_work((root / backup).write_text, previous, encoding="utf-8")
        notes.append(f"手動修改過的內容已備份到 {backup}")
    history, old_positions = report.log, report.positions
    before = {name: len(entries) for name, entries in report.items.items()}
    model = get_chat_model(config).with_structured_output(BatchResult, method="json_schema") if turns else None
    batches = list(_batches(turns)) or [[]]
    warnings: list[str] = []
    rejected: list[str] = []
    for number, batch in enumerate(batches):
        if batch:
            if progress:
                progress("stage.changed", {"stage": "research", "completed": number, "total": len(batches)})
            result = await _ask(model, report, batch, repository)
            rejected.extend(_apply(report, batch, result))
            warnings.extend(result.warnings)
        # Batches follow dates, not turn numbers, so what is left is listed, not skipped past.
        unread: dict[str, set[int]] = {key: set(numbers) for key, numbers in gaps.items()}
        for turn in (turn for later in batches[number + 1:] for turn in later):
            unread.setdefault(turn.source.conversationId, set()).add(turn.source.turnNumber)
        log = [*notes]
        log.extend(f"{key} 讀至第 {n} 回合" for key, n in through.items() if n != old_positions.get(key))
        log.extend(
            f"{turn.source.conversationId} 補讀第 {turn.source.turnNumber} 回合" for turn in turns
            if turn.source.turnNumber <= old_positions.get(turn.source.conversationId, 0)
        )
        if number + 1 < len(batches):
            log.append(f"完成第 {number + 1} / {len(batches)} 批，其餘待續")
        log.extend([*skipped, *rejected, *warnings])
        log.extend(
            f"{'更新' if name in before else '新增'}〈{name}〉{entries[-1].status}"
            for name, entries in report.items.items() if len(entries) != before.get(name, 0)
        )
        report.positions = through
        report.gaps = {key: sorted(numbers) for key, numbers in unread.items()}
        report.skipped = [*skipped, *rejected]
        report.updatedAt = started
        report.log = [*history, started + "　" + "。".join(log)]
        # Cancelling waits for this write, so the file is never replaced afterwards.
        previous = await await_sync_work(_save, root, report, previous)
    if rejected:
        logger.warning("Research status left out %d change(s) that failed their check", len(rejected))
    return panel_data(report)
