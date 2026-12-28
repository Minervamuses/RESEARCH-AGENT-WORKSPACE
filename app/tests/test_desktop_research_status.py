"""Research status with real project history and offline model responses."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from agent.conversations import FailureInfo, ToolActivitySummary
from agent.desktop import research_status as status
from agent.desktop.errors import DesktopServiceError
from agent.desktop.protocol import encode_success_result, request_event
from agent.desktop.project import ProjectConflictError, ProjectError, ProjectUnavailableError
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
    turns, through, gaps, skipped = status.new_turns(repo, key, {}, {})
    assert [(t.user, t.assistant) for t in turns] == [
        ("舊問題", "舊答案"), ("第二則", "待確認"), ("更正", "已改"),
    ]
    assert through == {first: 2, other: 1}
    assert len(skipped) == 1 and pending in skipped[0]
    assert not status.new_turns(repo, key, through, gaps)[0]
    foreign = _turn(repo, {"projectId": "foreign"}, "2026-12-12", "其他", "答案")
    with pytest.raises(ProjectConflictError, match="ownership"):
        status.new_turns(repo, key, through, gaps)
    repo.path_for(foreign).write_text("{")
    with pytest.raises(ProjectUnavailableError, match="incomplete"):
        status.new_turns(repo, key, through, gaps)


def _model(monkeypatch, *responses):
    model = Mock()
    model.ainvoke = AsyncMock(side_effect=responses)
    factory = Mock()
    factory.return_value.with_structured_output.return_value = model
    monkeypatch.setattr(status, "get_chat_model", factory)
    return model


def _change(state, note, *, source=1, quote="", next_step="", supersedes=False):
    return status.Change(
        name="修改方法章", source=source, status=state, quote=quote,
        note=note, nextStep=next_step, supersedes=supersedes,
    )


def test_sequential_batches_and_requested_lookback(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    first = _turn(repo, project, "2025-01-01", "修改方法章", "好的")
    _turn(repo, project, "2026-11-01", "照上次說的做", "已改", first)
    report = status.Report(projectId=project["projectId"])
    turns, _, _, _ = status.new_turns(repo, report.projectId, {}, {})
    monkeypatch.setattr(status, "_BATCH_CHARS", 8)
    model = _model(
        monkeypatch,
        status.BatchResult(overview="修改方法章", changes=[_change("未開始", "準備改寫")]),
        status.BatchResult(overview="修改方法章", changes=[], lookback=[1]),
        status.BatchResult(overview="等確認", changes=[_change("進行中", "待確認")]),
    )
    asyncio.run(status.summarize(report, turns, repo, service.config))
    calls = [json.loads(call.args[0][1].content) for call in model.ainvoke.call_args_list]
    assert len(calls) == 3
    assert "private" not in str(calls)
    assert calls[1]["items"]["修改方法章"]["nextStep"] == "未討論"
    assert "earlier" not in calls[1]
    assert calls[2]["earlier"][0]["user"] == "修改方法章"
    assert [e.status for e in report.items["修改方法章"]] == ["未開始", "進行中"]
    long = turns[0].model_copy(update={"user": "啊" * 20, "assistant": "答" * 17})
    parts = [t for batch in status._batches([long]) for t in batch]
    assert "".join(t.user for t in parts) == long.user
    assert "".join(t.assistant for t in parts) == long.assistant
    with pytest.raises(ProjectError, match="quote"):
        status._apply(report, turns, status.BatchResult(
            overview="完成", changes=[_change("已完成", "完成", quote="已改", source=2)],
        ))


def test_project_first_build_confirmation_and_noop(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    first = _turn(repo, project, "2025-01-01", "要修改方法章", "我先比對")
    second = _turn(repo, project, "2026-12-11", "請改方法章", "已改好，請確認段落順序")
    model = _model(
        monkeypatch,
        status.BatchResult(overview="方法章等你確認段落順序。", changes=[
            _change("未開始", "準備改寫"),
            _change("進行中", "已改好", source=2, next_step="確認段落順序"),
        ]),
        status.BatchResult(overview="方法章已確認。", changes=[
            _change("已完成", "確認順序", quote="順序正確"),
        ]),
    )

    def run(refresh=True):
        return asyncio.run(status.research_status(project, repo, service.config, refresh=refresh))

    file = tmp_path / "paper" / "RESEARCH-STATUS.md"
    assert run(False).updatedAt is None and not file.exists()
    initial = run()
    assert list(initial.items) == ["修改方法章"]
    assert initial.items["修改方法章"][-1].status == "進行中"
    assert initial.positions == {first: 1, second: 1}
    assert "確認段落順序" in file.read_text()
    _turn(repo, project, "2026-12-12", "我確認順序正確", "收到", second)
    done = run()
    history = done.items["修改方法章"]
    assert [e.source.conversationId for e in history] == [first, second, second]
    assert history[-1].status == "已完成" and history[-1].quote == "順序正確"
    assert len(json.loads(model.ainvoke.call_args.args[0][1].content)["turns"]) == 1
    saved = file.read_bytes()
    assert run() == run(False) == done
    assert file.read_bytes() == saved and model.ainvoke.await_count == 2
    assert len(repo.scan().summaries) == 2 and service.session is None


def test_skips_retry_and_failed_update_leave_file_and_cursors_intact(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    key = project["projectId"]
    first = _turn(repo, project, "2026-01-01", "確認完成", "收到")
    missing = _turn(repo, project, "2026-12-11", "更正，還要改", None)
    done = status.BatchResult(overview="已完成", changes=[
        _change("已完成", "確認順序", quote="確認完成"),
    ])
    corrected = status.BatchResult(overview="還要改", changes=[
        _change("進行中", "使用者更正", supersedes=True),
    ])
    model = _model(monkeypatch, done, RuntimeError("offline"), corrected, corrected)

    def refresh():
        return asyncio.run(status.research_status(project, repo, service.config, refresh=True))

    file = tmp_path / "paper" / "RESEARCH-STATUS.md"
    previous = refresh()
    assert previous.positions == {first: 1} and missing in previous.log[-1]
    assert refresh() == previous and model.ainvoke.await_count == 1
    snapshot = repo.load(missing)
    turn = snapshot.document.turns[0]
    repo.complete_turn(snapshot, turn_id=turn.turn_id, assistant_output="收到", finished_at=turn.submitted_at)
    saved = file.read_bytes()
    with pytest.raises(RuntimeError, match="offline"):
        refresh()
    assert file.read_bytes() == saved
    with monkeypatch.context() as patch:
        patch.setattr(status.os, "replace", Mock(side_effect=OSError("full")))
        with pytest.raises(OSError, match="full"):
            refresh()
    assert file.read_bytes() == saved and status.read_report(file.parent, key) == previous
    assert not list(file.parent.glob(".RESEARCH-STATUS.*"))
    result = refresh()
    assert not result.skipped and result.positions[missing] == 1
    assert result.items["修改方法章"][0].superseded
    assert "已被取代" in file.read_text() and "使用者更正" in file.read_text()
    file.write_text("# Existing notes")
    with pytest.raises(ProjectConflictError, match="unrecognized"):
        refresh()
    assert file.read_text() == "# Existing notes"


def test_refresh_reads_past_stop_and_failure_then_only_retries_the_gap(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    cid = _turn(repo, project, "2026-12-01", "改方法章", "好")
    for day, state, code in [("02", "interrupted", "cancelled"), ("03", "failed", "execution_failed")]:
        _turn(repo, project, f"2026-12-{day}", "討論順序", None, cid)
        snapshot = repo.load(cid)
        turn = snapshot.document.turns[-1]
        repo.fail_turn(
            snapshot, turn_id=turn.turn_id, state=state,
            failure=FailureInfo(code, "未完成", True), finished_at=turn.submitted_at,
        )
    _turn(repo, project, "2026-12-04", "順序已確認", "收到", cid)
    done = status.BatchResult(overview="已確認", changes=[])
    model = _model(monkeypatch, done, done)

    def refresh():
        return asyncio.run(status.research_status(project, repo, service.config, refresh=True))

    first = refresh()
    assert len(first.skipped) == 2
    assert refresh() == first and model.ainvoke.await_count == 1

    failed = repo.load(cid).document.turns[2]
    pending = repo.retry_turn(
        repo.load(cid), turn_id=failed.turn_id, kind=failed.kind, display_input=failed.display_input,
        semantic_input=failed.semantic_input, context_eligible=True, thinking_mode=failed.thinking_mode,
        retry_at="2026-12-05T10:00:00Z",
    )
    repo.complete_turn(
        pending, turn_id=failed.turn_id, assistant_output="補回", finished_at="2026-12-05T10:01:00Z",
    )
    recovered = refresh()
    assert len(recovered.skipped) == 1 and "第 2 回合" in recovered.skipped[0]
    assert refresh() == recovered
    batches = [json.loads(call.args[0][1].content)["turns"] for call in model.ainvoke.call_args_list]
    assert [[t["source"]["turnNumber"] for t in batch] for batch in batches] == [[1, 4], [3]]


def test_recovered_older_turn_cannot_replace_newer_decision(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    old = _turn(repo, project, "2025-01-01", "改方法章", None)
    _turn(repo, project, "2026-12-12", "已確認", "好")
    _model(
        monkeypatch,
        status.BatchResult(overview="已確認", changes=[_change("已完成", "確認", quote="已確認")]),
        status.BatchResult(overview="已確認", changes=[_change("進行中", "改寫")]),
    )
    asyncio.run(status.research_status(project, repo, service.config, refresh=True))
    snapshot = repo.load(old)
    turn = snapshot.document.turns[0]
    repo.complete_turn(snapshot, turn_id=turn.turn_id, assistant_output="好", finished_at=turn.submitted_at)
    report = asyncio.run(status.research_status(project, repo, service.config, refresh=True))
    history = report.items["修改方法章"]
    assert history[0].superseded and history[-1].status == "已完成"


def test_status_request_without_selected_chat_handles_progress_and_retry(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    params = {"projectId": project["projectId"], "refresh": True}
    method = "research.status"
    request_id = str(uuid4())
    events = []

    def emit(event, data):
        events.append(request_event(request_id, len(events) + 1, event, data))

    async def exercise():
        with pytest.raises(DesktopServiceError, match="not the opened"):
            await service.dispatch(method, {**params, "projectId": "another"})
        _turn(repo, project, "2025-01-01", "修改方法章", "我來改")
        later = _turn(repo, project, "2026-12-11", "改好了嗎", "已改好，待確認")
        monkeypatch.setattr(status, "_BATCH_CHARS", 12)
        model = _model(
            monkeypatch,
            status.BatchResult(overview="修改方法章", changes=[_change("未開始", "準備修改")]),
            status.BatchResult(overview="等確認", changes=[_change("進行中", "待確認")]),
            status.BatchResult(overview="無效", changes=[_change("已完成", "確認", quote="錯誤引文")]),
            status.BatchResult(overview="完成", changes=[_change("已完成", "確認", quote="順序正確")]),
        )
        read = {**params, "refresh": False}
        assert not (await service.dispatch(method, read))["items"]
        assert not model.ainvoke.called
        first = await service.dispatch(method, params, event_sink=emit)
        encode_success_result(request_id, method, first)
        assert [event["data"] for event in events] == [
            {"stage": "research", "completed": n, "total": 2} for n in (0, 1)
        ]
        assert first["items"][0]["history"][-1]["status"] == "進行中"
        assert "positions" not in first and "private" not in str(first)
        _turn(repo, project, "2026-12-12", "順序正確", "好", later)
        with pytest.raises(DesktopServiceError, match="quote"):
            await service.dispatch(method, params)
        assert await service.dispatch(method, read) == first
        done = await service.dispatch(method, params)
        assert len(done["items"]) == 1
        assert done["items"][0]["history"][-1]["quote"] == "順序正確"
        assert await service.dispatch(method, params) == done
        assert model.ainvoke.await_count == 4 and service.session is None

    asyncio.run(exercise())


def test_status_update_rejects_duplicate_and_active_turn(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    _turn(repo, project, "2026-12-12", "修改方法章", "好")
    params = {"projectId": project["projectId"], "refresh": True}

    async def exercise():
        service._turn_active = True
        with pytest.raises(DesktopServiceError, match="active turn"):
            await service.dispatch("research.status", params)
        service._turn_active = False

        async def during_update(_messages):
            with pytest.raises(DesktopServiceError, match="research status update"):
                await service.dispatch("research.status", params)
            assert (await service.dispatch("session.list", {"projectId": project["projectId"], "refresh": True}))["total"] == 1
            return status.BatchResult(overview="準備改寫", changes=[_change("未開始", "準備修改")])

        model = _model(monkeypatch)
        model.ainvoke.side_effect = during_update
        await service.dispatch("research.status", params)
        assert model.ainvoke.await_count == 1

    asyncio.run(exercise())


def test_a_provider_that_never_answers_ends_the_update_and_frees_the_app(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    _turn(repo, project, "2026-12-12", "問題", "回答")
    model = Mock()
    model.with_structured_output.return_value = model

    async def never(_messages):
        await asyncio.Event().wait()

    model.ainvoke = never
    monkeypatch.setattr(status, "get_chat_model", lambda _config: model)
    monkeypatch.setattr(status, "MODEL_TIMEOUT_SECONDS", 0.05)
    with pytest.raises(Exception) as failure:
        asyncio.run(service.dispatch("research.status", {"projectId": project["projectId"], "refresh": True}))
    assert (failure.value.code, failure.value.retryable) == ("PROVIDER_REQUEST_FAILED", True)
    assert not service._research_updating


def test_panel_orders_by_status_then_latest_mention():
    def history(state, date):
        return [status.Entry(
            status=state, note="記錄", nextStep="未討論", quote="",
            source=status.Source(
                conversationId=uuid4().hex, turnId=uuid4().hex, title="提問",
                turnNumber=1, date=f"2026-{date}T10:00:00Z",
            ),
        )]

    report = status.Report(projectId="one", items={
        "一": history("受阻", "12-12"), "二": history("已定案", "11-01"),
        "三": history("進行中", "12-01"), "四": history("進行中", "12-02"),
        "五": history("未開始", "12-12"), "六": history("已完成", "12-01"),
        "七": history("已放棄", "12-12"),
    })
    assert [item["name"] for item in status.panel_data(report)["items"]] == list("四三一五六二七")
