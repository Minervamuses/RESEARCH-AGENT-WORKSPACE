"""Research status derived exclusively from the opened project's saved turns."""

from datetime import datetime

from pydantic import BaseModel

from agent.conversations import ConversationRepository
from agent.desktop.project import ProjectConflictError, project_conversations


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
