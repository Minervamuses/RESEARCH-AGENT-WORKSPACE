"""Research status derived exclusively from the opened project's saved turns."""

import asyncio
import json
from datetime import datetime
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from agent.config import AgentConfig
from agent.conversations import ConversationRepository
from agent.desktop.errors import EventSink
from agent.desktop.project import ProjectConflictError, ProjectError, project_conversations
from agent.llm import get_chat_model
from agent.skills import load_skill_runtime


class Source(BaseModel):
    conversationId: str
    title: str
    turnNumber: int
    turnId: str
    date: str


class Turn(BaseModel):
    source: Source
    user: str
    assistant: str


def _load_turns(repository: ConversationRepository, project_id: str, conversation_id: str):
    document = repository.load(conversation_id).document
    if document.project_id != project_id:
        raise ProjectConflictError("conversation belongs to a different project")
    return document.turns


def new_turns(
    repository: ConversationRepository, project_id: str, positions: dict[str, int],
) -> tuple[list[Turn], dict[str, int], list[str]]:
    """Stage cursors separately so an incomplete conversation stays retryable."""
    pending = []
    through = positions.copy()
    skipped = []
    for summary in project_conversations(project_id, repository):
        key = summary.conversation_id
        start = positions.get(key, 0)
        if start == summary.turn_count:
            continue
        if start > summary.turn_count:
            raise ProjectConflictError("Recorded research status exceeds the saved conversation.")
        turns = _load_turns(repository, project_id, key)
        title = summary.title or key
        fresh = [t for t in turns[start:] if t.kind == "conversational"]
        incomplete = next((t for t in fresh if t.state != "completed"), None)
        if incomplete:
            skipped.append(f"略過〈{title}〉({key}) 第 {incomplete.turn_number} 回合缺少最終回覆")
            continue
        for turn in fresh:
            source = Source(
                conversationId=key, title=title, turnNumber=turn.turn_number,
                turnId=turn.turn_id, date=turn.submitted_at,
            )
            pending.append(Turn(source=source, user=turn.display_input, assistant=turn.assistant_output))
        through[key] = len(turns)
    pending.sort(key=lambda turn: datetime.fromisoformat(turn.source.date))
    return pending, through, skipped


Status = Literal["進行中", "受阻", "未開始", "已完成", "已定案", "已放棄"]
_BATCH_CHARS = 48_000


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
    skipped: list[str] = []
    log: list[str] = []
    updatedAt: str | None = None


def _batches(turns: list[Turn]):
    """Keep pairs together unless a single turn exceeds the batch budget."""
    batch = []
    size = 0
    for turn in turns:
        length = len(turn.user) + len(turn.assistant)
        if batch and size + length > _BATCH_CHARS:
            yield batch
            batch, size = [], 0
        if length > _BATCH_CHARS:
            split = len(turn.user)
            for start in range(0, length, _BATCH_CHARS):
                end = start + _BATCH_CHARS
                yield [Turn(
                    source=turn.source, user=turn.user[start:end],
                    assistant=turn.assistant[max(0, start - split):max(0, end - split)],
                )]
        else:
            batch.append(turn)
            size += length
    if batch:
        yield batch


def _source(batch: list[Turn], index: int) -> Turn:
    if not 1 <= index <= len(batch):
        raise ProjectError("Research status cited an unknown turn.")
    return batch[index - 1]


def _earlier(repository, project_id, batch, indices):
    """Only resolve references against earlier originals in the same conversation."""
    earlier = []
    remaining = _BATCH_CHARS
    for index in dict.fromkeys(indices):
        source = _source(batch, index).source
        turns = _load_turns(repository, project_id, source.conversationId)
        for turn in reversed(turns[:source.turnNumber - 1]):
            if turn.kind != "conversational" or turn.state != "completed":
                continue
            remaining -= len(turn.display_input) + len(turn.assistant_output)
            if remaining < 0:
                break
            earlier.append(dict(
                forIndex=index, turnNumber=turn.turn_number, date=turn.submitted_at,
                user=turn.display_input, assistant=turn.assistant_output,
            ))
    return earlier[::-1]


def _apply(report: Report, batch: list[Turn], result: BatchResult) -> None:
    for change in sorted(result.changes, key=lambda c: c.source):
        turn = _source(batch, change.source)
        if change.status in ("已完成", "已定案", "已放棄") and not change.quote.strip():
            raise ProjectError("Research status is missing the user's confirmation.")
        if change.quote not in turn.user:
            raise ProjectError("Research status cited a quote outside the user's message.")
        name = change.name.strip()
        if not name:
            raise ProjectError("Research status returned a blank item.")
        if change.previousName and change.previousName != name:
            if name in report.items or change.previousName not in report.items:
                raise ProjectError("Research status returned an ambiguous rename.")
            report.items[name] = report.items.pop(change.previousName)
        history = report.items.setdefault(name, [])
        entry = Entry(
            source=turn.source, status=change.status, note=change.note,
            nextStep=change.nextStep.strip() or "未討論", quote=change.quote,
        )
        if history and history[-1] == entry:
            continue
        if history and change.supersedes:
            history[-1].superseded = True
        history.append(entry)
    report.overview = result.overview


async def summarize(
    report: Report, turns: list[Turn], repository: ConversationRepository,
    config: AgentConfig, progress: EventSink | None = None,
) -> list[str]:
    """Apply sequential, source-checked changes in memory, outside ChatSession."""
    if not turns:
        return []
    skill = load_skill_runtime("research-status", config=config, all_tools=[])
    system = SystemMessage(content=skill.instructions)
    model = get_chat_model(config).with_structured_output(BatchResult, method="json_schema")
    batches = list(_batches(turns))
    warnings = []
    for number, batch in enumerate(batches):
        if progress:
            progress("stage.changed", {"stage": "research", "completed": number, "total": len(batches)})
        payload = {
            "overview": report.overview,
            "items": {name: entries[-1].model_dump() for name, entries in report.items.items()},
            "turns": [dict(index=i, **t.model_dump()) for i, t in enumerate(batch, 1)],
        }
        while True:
            message = HumanMessage(content=json.dumps(payload, ensure_ascii=False))
            result = await model.ainvoke([system, message])
            if not result.lookback:
                break
            if "earlier" in payload:
                raise ProjectError("Research status could not resolve a reference.")
            payload["earlier"] = await asyncio.to_thread(
                _earlier, repository, report.projectId, batch, result.lookback,
            )
        _apply(report, batch, result)
        warnings.extend(result.warnings)
    return warnings
