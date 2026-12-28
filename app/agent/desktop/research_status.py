"""Research status derived exclusively from the opened project's saved turns."""

import asyncio
import json
import os
import tempfile
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from agent.config import AgentConfig
from agent.conversations import ConversationRepository
from agent.desktop.errors import DesktopServiceError, EventSink
from agent.desktop.project import ProjectConflictError, ProjectError, project_conversations
from agent.desktop.protocol import ProtocolError, encode_success_result
from agent.llm import get_chat_model
from agent.skills import load_skill_runtime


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
    user: str
    assistant: str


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
                remaining.setdefault(key, []).append(number)
                skipped.append(f"略過〈{title}〉({key}) 第 {number} 回合缺少最終回覆")
                continue
            through[key] = max(start, number)
            if turn.kind != "conversational":
                continue
            source = Source(
                conversationId=key, title=title, turnNumber=turn.turn_number,
                turnId=turn.turn_id, date=turn.submitted_at,
            )
            pending.append(Turn(source=source, user=turn.display_input, assistant=turn.assistant_output))
    pending.sort(key=lambda turn: datetime.fromisoformat(turn.source.date))
    return pending, through, remaining, skipped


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
    # Omit empty gaps so older reports still match the exact Markdown check.
    gaps: dict[str, list[int]] = Field(default_factory=dict, exclude_if=lambda gaps: not gaps)
    skipped: list[str] = []
    log: list[str] = []
    updatedAt: str | None = None


def _batches(turns: list[Turn]):
    """Keep pairs together unless a single turn exceeds the batch budget."""
    batch = []
    size = 0
    for turn in turns:
        length = len(turn.user) + len(turn.assistant)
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
        if history and datetime.fromisoformat(entry.source.date) < datetime.fromisoformat(history[-1].source.date):
            # An older turn may complete after a newer decision.
            entry.superseded = True
        elif history and change.supersedes:
            history[-1].superseded = True
        history.append(entry)
        if entry.superseded:
            history.sort(key=lambda event: datetime.fromisoformat(event.source.date))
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
            try:
                async with asyncio.timeout(MODEL_TIMEOUT_SECONDS):
                    result = await model.ainvoke([system, message])
            except TimeoutError as exc:
                raise DesktopServiceError(
                    "PROVIDER_REQUEST_FAILED",
                    "The model provider did not finish the research status update in time.",
                    retryable=True,
                ) from exc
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


_ORDER = {"進行中": 0, "受阻": 1, "未開始": 2, "已完成": 3, "已定案": 3, "已放棄": 4}
_MARKER = "<!-- research-status\n"


def _ordered(report: Report):
    return sorted(report.items.items(), key=lambda item: (
        _ORDER[item[1][-1].status], -datetime.fromisoformat(item[1][-1].source.date).timestamp(),
    ))


def panel_data(report: Report) -> dict[str, Any]:
    """Return the ordered sidebar records without the private update log and cursors."""
    return {
        "projectId": report.projectId, "overview": report.overview,
        "updatedAt": report.updatedAt, "skipped": report.skipped,
        "items": [
            {"name": name, "history": [entry.model_dump() for entry in history]}
            for name, history in _ordered(report)
        ],
    }


def _text(value: str) -> str:
    return escape(" ".join(value.splitlines()), quote=False).replace("|", "&#124;")


def _markdown(report: Report) -> str:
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
    # Keep exact turn IDs and cursors in this file, outside the rendered Markdown.
    data = report.model_dump_json().replace("<", r"\u003c").replace(">", r"\u003e")
    return "\n".join(lines) + "\n\n" + _MARKER + data + "\n-->\n"


def _read(path: Path) -> str | None:
    if path.is_symlink():
        raise ProjectConflictError("RESEARCH-STATUS.md cannot be a symbolic link.")
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def read_report(root: Path, project_id: str) -> Report:
    """Refuse to overwrite unknown, manually changed or foreign status files."""
    text = _read(root / "RESEARCH-STATUS.md")
    if text is None:
        return Report(projectId=project_id)
    try:
        data = text.rpartition(_MARKER)[2].removesuffix("\n-->\n")
        report = Report.model_validate_json(data)
        if report.projectId == project_id and _markdown(report) == text:
            return report
    except (ValueError, IndexError):
        pass
    raise ProjectConflictError("RESEARCH-STATUS.md is unrecognized, modified or belongs to another project.")


def _save(root: Path, report: Report, previous: str | None) -> None:
    # Never advance cursors if the new panel cannot cross the desktop wire.
    try:
        encode_success_result("00000000-0000-4000-8000-000000000000", "research.status", panel_data(report))
    except ProtocolError as exc:
        raise ProjectError(f"Cannot display the updated research status: {exc}") from exc
    path = root / "RESEARCH-STATUS.md"
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", prefix=".RESEARCH-STATUS.", dir=root, delete=False,
    ) as temporary:
        staging = Path(temporary.name)
        try:
            temporary.write(_markdown(report))
            temporary.flush()
            os.fsync(temporary.fileno())
            if _read(path) != previous:
                raise ProjectConflictError("RESEARCH-STATUS.md changed during the update.")
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)


async def research_status(
    project: dict[str, Any], repository: ConversationRepository, config: AgentConfig,
    *, refresh: bool, progress: EventSink | None = None,
) -> Report:
    """Read or update a single opened project without selecting or creating a chat."""
    root = Path(project["rootPath"])
    report = await asyncio.to_thread(read_report, root, project["projectId"])
    if not refresh:
        return report
    turns, through, gaps, skipped = await asyncio.to_thread(
        new_turns, repository, report.projectId, report.positions, report.gaps,
    )
    if through == report.positions and gaps == report.gaps and skipped == report.skipped:
        return report
    previous = _markdown(report) if report.updatedAt else None
    before = {name: len(history) for name, history in report.items.items()}
    warnings = await summarize(report, turns, repository, config, progress)
    log = ["首次涵蓋全部歷史" if previous is None else "增量更新"]
    log.extend(f"{key} 讀至第 {n} 回合" for key, n in through.items() if n != report.positions.get(key))
    for turn in turns:
        source = turn.source
        if source.turnNumber <= report.positions.get(source.conversationId, 0):
            log.append(f"{source.conversationId} 補讀第 {source.turnNumber} 回合")
    log.extend(skipped)
    log.extend(warnings)
    for name, history in report.items.items():
        if len(history) != before.get(name, 0):
            log.append(f"{'更新' if name in before else '新增'}〈{name}〉{history[-1].status}")
    report.positions = through
    report.gaps = gaps
    report.skipped = skipped
    report.updatedAt = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    report.log.append(report.updatedAt + "　" + "。".join(log))
    await asyncio.to_thread(_save, root, report, previous)
    return report
