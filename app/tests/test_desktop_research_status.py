"""Research status with real project history and offline model responses."""

import asyncio
from uuid import uuid4

import pytest

from agent.conversations import ToolActivitySummary
from agent.desktop import research_status as status
from agent.desktop.project import ProjectConflictError, ProjectUnavailableError
from desktop_support import _open_test_project, _service


def _project(tmp_path):
    service = _service(tmp_path)
    project = asyncio.run(_open_test_project(service, tmp_path / "paper"))
    return service, project, service._conversation_repository


def _turn(repo, project, date, user, answer, conversation=None):
    values = dict(
        turn_id=uuid4().hex, kind="conversational", display_input=user,
        semantic_input="private prompt", context_eligible=True,
        thinking_mode="normal", submitted_at=f"{date}T10:00:00Z",
    )
    if conversation:
        snapshot = repo.append_pending(repo.load(conversation), **values)
    else:
        conversation = uuid4().hex
        snapshot = repo.create(conversation_id=conversation, project_id=project["projectId"], **values)
    if answer:
        repo.complete_turn(
            snapshot, turn_id=values["turn_id"], assistant_output=answer,
            finished_at=values["submitted_at"],
            tool_activities=(ToolActivitySummary(None, "search", "ok", "private tool"),),
        )
    return conversation


def test_project_turns_use_full_history_and_preserve_ownership_errors(tmp_path):
    _, project, repo = _project(tmp_path)
    key = project["projectId"]
    first = _turn(repo, project, "2025-01-01", "舊問題", "舊答案")
    _turn(repo, project, "2026-12-12", "更正", "已改", first)
    other = _turn(repo, project, "2026-12-11", "第二則", "待確認")
    pending = _turn(repo, project, "2026-12-12", "未完成", None)
    turns, through, skipped = status.new_turns(repo, key, {})
    assert [(t.user, t.assistant) for t in turns] == [
        ("舊問題", "舊答案"), ("第二則", "待確認"), ("更正", "已改"),
    ]
    assert through == {first: 2, other: 1}
    assert len(skipped) == 1 and pending in skipped[0]
    assert not status.new_turns(repo, key, through)[0]
    foreign = _turn(repo, {"projectId": "foreign"}, "2026-12-12", "其他", "答案")
    with pytest.raises(ProjectConflictError, match="ownership"):
        status.new_turns(repo, key, through)
    repo.path_for(foreign).write_text("{")
    with pytest.raises(ProjectUnavailableError, match="incomplete"):
        status.new_turns(repo, key, through)
