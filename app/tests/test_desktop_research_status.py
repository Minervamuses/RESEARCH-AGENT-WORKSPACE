"""Research status with real project history and offline model responses."""

import asyncio
import hashlib
import json
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from agent.conversations import FailureInfo, ToolActivitySummary
from agent.desktop import research_status as status
from agent.desktop.errors import DesktopServiceError
from agent.desktop.protocol import encode_success_result, request_event
from agent.desktop.project import ProjectConflictError, ProjectUnavailableError
from desktop_support import _open_test_project, _service


def _project(tmp_path):
    service = _service(tmp_path)
    project = asyncio.run(_open_test_project(service, tmp_path / "paper"))
    return service, project, service._conversation_repository


def _turn(repo, project, date, user, answer, conversation=None, references=()):
    values = dict(
        turn_id=uuid4().hex, kind="conversational", display_input=user,
        semantic_input="private prompt", context_eligible=True,
        thinking_mode="normal", submitted_at=f"{date}T10:00:00Z",
    )
    if references:
        values["submitted_context"] = {
            "projectId": project["projectId"], "rootPath": project["rootPath"], "permissionMode": "ask",
            "requestedThinkingMode": "normal", "skillReferences": [],
            "projectRules": {"text": "", "fingerprint": hashlib.sha256(b"").hexdigest()},
            "references": [{
                "referenceId": f"r{number}", "kind": "chat", "text": text, "comment": comment,
                "chat": {"projectId": project["projectId"], "sessionId": uuid4().hex, "turnId": uuid4().hex,
                         "role": "assistant", "messageFingerprint": "0" * 64, "startUtf16": 0, "endUtf16": len(text)},
            } for number, (text, comment) in enumerate(references)],
        }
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
    assert skipped == [] and gaps == {pending: [1]}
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
    asyncio.run(status.update_status(project, repo, service.config))
    report, _text, _edited = status.read_report(tmp_path / "paper", project["projectId"])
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

    file = tmp_path / "paper" / "RESEARCH-STATUS.md"

    def run():
        asyncio.run(status.update_status(project, repo, service.config))
        return status.read_report(file.parent, project["projectId"])[0]

    unread = status.read_status(project, repo)
    assert (unread["updatedAt"], unread["pendingTurns"]) == (None, 2) and not file.exists()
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
    assert run() == done and status.read_status(project, repo)["pendingTurns"] == 0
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

    file = tmp_path / "paper" / "RESEARCH-STATUS.md"

    def refresh():
        asyncio.run(status.update_status(project, repo, service.config))
        return status.read_report(file.parent, key)[0]

    previous = refresh()
    assert previous.positions == {first: 1} and missing not in previous.positions
    assert refresh() == previous and model.ainvoke.await_count == 1
    snapshot = repo.load(missing)
    turn = snapshot.document.turns[0]
    repo.complete_turn(snapshot, turn_id=turn.turn_id, assistant_output="收到", finished_at=turn.submitted_at)
    saved = file.read_bytes()
    with pytest.raises(RuntimeError, match="offline"):
        refresh()
    assert file.read_bytes() == saved
    with monkeypatch.context() as patch:
        patch.setattr("agent.paths.os.replace", Mock(side_effect=OSError("full")))
        with pytest.raises(OSError, match="full"):
            refresh()
    assert file.read_bytes() == saved and status.read_report(file.parent, key)[0] == previous
    assert not list(file.parent.glob(".RESEARCH-STATUS.*"))
    file.chmod(0o640)
    result = refresh()
    assert file.stat().st_mode & 0o777 == 0o640  # An update keeps the author's permissions.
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
        asyncio.run(status.update_status(project, repo, service.config))
        return status.read_report(tmp_path / "paper", project["projectId"])[0]

    first = refresh()
    # The stopped turn will never get an answer; the failed one can still be retried.
    assert first.gaps == {cid: [3]} and "第 3 回合" in first.skipped[0] and len(first.skipped) == 1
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
    assert recovered.skipped == [] and recovered.gaps == {}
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
    asyncio.run(status.update_status(project, repo, service.config))
    snapshot = repo.load(old)
    turn = snapshot.document.turns[0]
    repo.complete_turn(snapshot, turn_id=turn.turn_id, assistant_output="好", finished_at=turn.submitted_at)
    asyncio.run(status.update_status(project, repo, service.config))
    history = status.read_report(tmp_path / "paper", project["projectId"])[0].items["修改方法章"]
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
        refused = await service.dispatch(method, params)
        assert refused["items"] == first["items"]
        assert "引文不在你的訊息裡" in refused["skipped"][0]
        assert await service.dispatch(method, read) == refused
        _turn(repo, project, "2026-12-13", "就這個順序正確", "好", later)
        done = await service.dispatch(method, params)
        assert len(done["items"]) == 1 and done["skipped"] == []
        assert done["items"][0]["history"][-1]["quote"] == "順序正確"
        assert await service.dispatch(method, params) == done
        assert model.ainvoke.await_count == 4 and service.session is None

    asyncio.run(exercise())


def _hanging(monkeypatch, *, answer_first=0):
    """A model that answers ``answer_first`` batches and then never returns."""
    waiting = asyncio.Event()
    model = _model(monkeypatch)
    answered = 0

    async def respond(_messages):
        nonlocal answered
        if answered < answer_first:
            answered += 1
            return status.BatchResult(overview=f"第 {answered} 批", changes=[_change("進行中", f"第 {answered} 批")])
        waiting.set()
        await asyncio.Event().wait()

    model.ainvoke.side_effect = respond
    return waiting


def test_the_update_runs_beside_other_work_and_cancel_keeps_finished_batches(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    first = _turn(repo, project, "2026-12-11", "修改方法章", "好的，我來改")
    _turn(repo, project, "2026-12-12", "改完了嗎", "改好了，請確認", first)
    params = {"projectId": project["projectId"], "refresh": True}
    monkeypatch.setattr(status, "_BATCH_CHARS", 12)

    async def exercise():
        waiting = _hanging(monkeypatch, answer_first=1)
        update = asyncio.create_task(service.dispatch("research.status", params))
        await waiting.wait()
        with pytest.raises(DesktopServiceError, match="already running"):
            await service.dispatch("research.status", params)
        # Everything the author does meanwhile is admitted.
        draft = tmp_path / "paper" / "draft.md"
        draft.write_text("一\n")
        context = await service.dispatch("document.open", {"path": str(draft)})
        saved = await service.dispatch("document.save", {"documentContext": {**context, "editorRevision": 1, "sourceText": "二\n"}})
        assert saved["status"] == "saved"
        await service.dispatch("session.select", {"projectId": project["projectId"], "sessionId": first})
        assert service._research_task is not None
        assert await service.dispatch("research.cancel", {}) == {"status": "stopped"}
        result = await update
        assert (result["overview"], result["pendingTurns"]) == ("第 1 批", 1)
        assert service._research_task is None
        assert await service.dispatch("research.cancel", {}) == {"status": "stopped"}

        # The next update reads only what the cancelled one did not.
        model = _model(monkeypatch, status.BatchResult(overview="完成", changes=[]))
        assert (await service.dispatch("research.status", params))["pendingTurns"] == 0
        turns = json.loads(model.ainvoke.call_args.args[0][1].content)["turns"]
        assert [turn["source"]["turnNumber"] for turn in turns] == [2]

    asyncio.run(exercise())


@pytest.mark.parametrize("leave", ["switch", "shutdown", "request"])
def test_leaving_the_project_ends_the_update(tmp_path, monkeypatch, leave):
    service, project, repo = _project(tmp_path)
    _turn(repo, project, "2026-12-12", "問題", "回答")

    async def exercise():
        waiting = _hanging(monkeypatch)
        update = asyncio.create_task(service.dispatch(
            "research.status", {"projectId": project["projectId"], "refresh": True},
        ))
        await waiting.wait()
        if leave == "switch":
            await _open_test_project(service, tmp_path / "other")
            assert service._research_task is None and (await update)["projectId"] == project["projectId"]
        elif leave == "shutdown":
            await service.close()
            await update
        else:
            update.cancel()
            with pytest.raises(asyncio.CancelledError):
                await update
        assert service._research_task is None
        assert not (tmp_path / "paper" / "RESEARCH-STATUS.md").exists()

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
    assert service._research_task is None


@pytest.mark.parametrize(("change", "reason"), [
    ({"source": 9}, "不存在的回合"),
    ({"name": " "}, "沒有項目名稱"),
    ({"status": "已完成"}, "缺少你的確認"),
    ({"quote": "助理說的話"}, "不在你的訊息裡"),
    ({"previousName": "沒有這項"}, "找不到原項目"),
])
def test_one_unusable_change_is_named_and_the_rest_apply(change, reason):
    turn = status.Turn(user="改好  了\n方法章", assistant="助理說的話", source=status.Source(
        conversationId=uuid4().hex, turnId=uuid4().hex, title="提問", turnNumber=1, date="2026-12-12T10:00:00Z",
    ))
    report = status.Report(projectId="one")
    good = _change("已完成", "改好了", quote="改好 了 方法章")
    bad = _change("進行中", "其他").model_copy(update={"name": "其他", **change})
    [note] = status._apply(report, [turn], status.BatchResult(overview="概況", changes=[bad, good]))
    assert reason in note
    # Only spacing may differ, and the author's own spacing is what is kept.
    assert [entry.quote for entry in report.items["修改方法章"]] == ["改好  了\n方法章"]
    assert list(report.items) == ["修改方法章"]


def test_renaming_onto_an_existing_item_merges_both_histories():
    def turn(number, day):
        return status.Turn(user="同一件事", assistant="好", source=status.Source(
            conversationId=uuid4().hex, turnId=uuid4().hex, title="提問", turnNumber=number, date=f"2026-12-{day}T10:00:00Z",
        ))

    def change(name, source, **extra):
        return _change("進行中", f"記錄 {source}", source=source).model_copy(update={"name": name, **extra})

    report = status.Report(projectId="one")
    assert status._apply(report, [turn(1, "01"), turn(2, "02"), turn(3, "03")], status.BatchResult(
        overview="概況", changes=[change("甲", 1), change("乙", 2), change("甲", 3, previousName="乙")],
    )) == []
    assert [entry.note for entry in report.items["甲"]] == ["記錄 1", "記錄 2", "記錄 3"]
    assert list(report.items) == ["甲"]


def test_a_second_change_to_a_renamed_item_and_a_name_repeated_as_its_old_one_apply():
    turn = status.Turn(user="改名", assistant="好", source=status.Source(
        conversationId=uuid4().hex, turnId=uuid4().hex, title="提問", turnNumber=1, date="2026-12-01T10:00:00Z",
    ))

    def change(name, note, previous=""):
        return _change("進行中", note).model_copy(update={"name": name, "previousName": previous})

    report = status.Report(projectId="one")
    assert status._apply(report, [turn], status.BatchResult(overview="概況", changes=[
        change("甲", "一", "甲"), change("乙", "二", "甲"), change("乙", "三", "甲"),
    ])) == []
    assert {name: [entry.note for entry in entries] for name, entries in report.items.items()} == {"乙": ["一", "二", "三"]}


def test_passage_comments_are_the_authors_words_and_the_passage_is_only_context(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    commented = _turn(repo, project, "2026-12-11", "", "好", references=[("論點" * 300, "這段改成先講結論"), ("第二段", "刪掉")])
    old = _turn(repo, project, "2026-12-12", (
        "/citation Main request:\n找來源\n\nRequests for frozen references:\n\nReference 3f-a:\n這段需要來源"
    ), "好")
    titles = {item.conversation_id: item.title for item in repo.scan().summaries}
    assert titles == {commented: "這段改成先講結論 刪掉", old: "/citation 找來源 這段需要來源"}

    change = _change("已定案", "刪掉第二段", quote="刪掉", source=1)
    stolen = _change("已定案", "引用段落", quote="第二段", source=1)
    model = _model(monkeypatch, status.BatchResult(overview="概況", changes=[change, stolen]))
    result = asyncio.run(status.update_status(project, repo, service.config))
    first, second = json.loads(model.ainvoke.call_args.args[0][1].content)["turns"]
    assert first["user"] == "這段改成先講結論\n\n刪掉"
    assert first["passages"] == ["論點" * 150, "第二段"]
    assert second["user"].split() == ["/citation", "找來源", "這段需要來源"] and second["passages"] == []
    assert len(result["items"][0]["history"]) == 1 and "引文不在你的訊息裡" in result["skipped"][0]


def test_a_second_request_for_earlier_turns_uses_what_it_has(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    _turn(repo, project, "2026-12-12", "照舊", "好")
    again = status.BatchResult(overview="概況", changes=[], lookback=[1])
    model = _model(monkeypatch, again, again)
    assert asyncio.run(status.update_status(project, repo, service.config))["overview"] == "概況"
    assert model.ainvoke.await_count == 2


def test_a_hand_edited_file_is_shown_and_backed_up_before_refresh_rewrites_it(tmp_path, monkeypatch):
    service, project, repo = _project(tmp_path)
    _turn(repo, project, "2026-12-12", "改方法章", "好")
    _model(monkeypatch, status.BatchResult(overview="概況", changes=[_change("進行中", "開始改")]))
    asyncio.run(status.update_status(project, repo, service.config))
    file = tmp_path / "paper" / "RESEARCH-STATUS.md"
    assert status.read_status(project, repo)["edited"] is False

    # A file from before the hash was added is recognised by its visible text alone.
    file.write_text(file.read_text().replace('"bodyHash":"', '"unused":"'))
    assert status.read_status(project, repo)["edited"] is False

    edited = file.read_text().replace("# 研究進度", "# 我的研究進度")
    file.write_text(edited)
    shown = status.read_status(project, repo)
    assert shown["edited"] is True and shown["items"][0]["name"] == "修改方法章"
    assert file.read_text() == edited
    assert asyncio.run(status.update_status(project, repo, service.config))["edited"] is False
    [backup] = file.parent.glob("RESEARCH-STATUS.edited-*.md")
    assert backup.read_text() == edited and file.read_text().startswith("# 研究進度")
    assert backup.name in file.read_text()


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
