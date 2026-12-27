"""One suggested requirement per turn: accepted by a tool that stores nothing, saved only by the author."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from langchain_core.messages import ToolMessage

from agent.desktop.errors import DesktopServiceError
from writing_support import _desk

TOOL = "suggest_writing_requirement"
LINE = "例子都放附錄。"
SPEC = "每節先講結論。\n例子放在各節正文。"


def _suggest(requirement=LINE, **extra):
    return (TOOL, {"requirement": requirement, **extra})


def _statuses(desk):
    return [json.loads(m.content) for m in desk.model.calls[-1] if isinstance(m, ToolMessage)]


def _files(desk):
    return {
        str(path): path.read_bytes() for path in desk.root.parent.rglob("*")
        if path.is_file() and "conversations" not in path.parts
    }


@pytest.mark.parametrize("mode", ["ask", "bypass"])
def test_a_suggestion_comes_with_the_result_and_only_the_author_saves_it(tmp_path, monkeypatch, mode):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        await desk.service.dispatch("session.set_permission", {"permissionMode": mode})
        view = await desk.save(desk.a, SPEC)
        before = _files(desk)
        # No event sink here: a tool that asked for approval would be denied.
        desk.model.script = [[_suggest("以後\n 例子都放附錄。")], "知道了。"]
        await desk.send("以後例子都放附錄", desk.a)
        assert _statuses(desk) == [{"status": "offered", "saved": False}]
        assert desk.result["writingSuggestion"] == {"path": str(desk.a), "text": "以後 例子都放附錄。"}
        assert _files(desk) == before

        # The click: one more line against the version that was shown.
        text = f"{SPEC}\n{LINE}"
        after = await desk.service.dispatch("document.save_writing", {
            "path": str(desk.a), "text": text, "enabled": True, "expectedVersion": view["version"],
        })
        assert after["version"] != view["version"] and (await desk.get(desk.a))["text"] == text
        assert desk.a.read_bytes() == before[str(desk.a)]
        with pytest.raises(DesktopServiceError, match="changed after they were opened"):
            await desk.service.dispatch("document.save_writing", {
                "path": str(desk.a), "text": "舊版本加一句", "enabled": True, "expectedVersion": view["version"],
            })

    asyncio.run(run())


def test_an_edit_for_now_and_a_requirement_for_later_can_share_a_turn(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        await desk.send("這次刪掉例子", desk.a)
        assert TOOL in desk.model.tools[-1] and "document_edit" in desk.model.tools[-1]
        assert "writingSuggestion" not in desk.result
        tool = next(tool for tool in desk.service.session.extra_tools if tool.name == TOOL)
        for words in ("from now on", "for this time", "does not want it saved", "how the author edits", "do not say it was saved"):
            assert words in tool.description

    asyncio.run(run())


def test_only_one_suggestion_and_no_repetition(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        desk.model.script = [[_suggest(), _suggest("用條列。")], [_suggest("再一句。")], "好。"]
        turn_id, context = uuid.uuid4().hex, await desk.context("以後例子都放附錄", desk.a)
        await desk.send("以後例子都放附錄", context=context, turn_id=turn_id)
        assert [status["status"] for status in _statuses(desk)] == ["offered", "failed", "failed"]
        assert desk.result["writingSuggestion"]["text"] == LINE
        # Submitting the finished turn again returns its answer, not its card.
        calls = len(desk.model.calls)
        await desk.send("以後例子都放附錄", context=context, turn_id=turn_id)
        assert len(desk.model.calls) == calls and "writingSuggestion" not in desk.result
        transcript = await desk.service.dispatch("session.transcript", {
            "projectId": context["projectId"], "sessionId": desk.service.session.session_id, "offset": 0, "limit": 10,
        })
        assert "writingSuggestion" not in json.dumps(transcript, ensure_ascii=False)
        # What the author already saved is no news.
        await desk.save(desk.a, LINE)
        desk.model.script = [[_suggest()], "已經有了。"]
        await desk.send("以後例子都放附錄", desk.a)
        assert _statuses(desk) == [{"status": "already saved"}] and "writingSuggestion" not in desk.result

    asyncio.run(run())


def test_a_conflict_names_a_line_that_is_really_saved(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        await desk.save(desk.a, SPEC)
        desk.model.script = [
            [_suggest(conflicts_with="例子要放前面。")], [_suggest(conflicts_with=" 例子放在各節正文。\n")], "好。",
        ]
        await desk.send("以後例子都放附錄", desk.a)
        first, second = _statuses(desk)
        assert first["status"] == "failed" and "Copy that line verbatim" in first["issue"] and second["status"] == "offered"
        assert desk.result["writingSuggestion"]["conflictsWith"] == "例子放在各節正文。"
        assert (await desk.get(desk.a))["text"] == SPEC

    asyncio.run(run())


@pytest.mark.parametrize("requirement", [" \n", "字" * 700])
def test_a_refused_call_leaves_no_suggestion(tmp_path, monkeypatch, requirement):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        desk.model.script = [[_suggest(requirement)], "建議加入規格：例子都放附錄。"]
        await desk.send("以後例子都放附錄", desk.a)
        assert _statuses(desk)[0]["status"] == "failed" and "writingSuggestion" not in desk.result

    asyncio.run(run())


def test_the_tool_is_offered_only_where_requirements_can_be_kept(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        for options in ({}, {"action": {"kind": "try"}}, {"path": desk.a, "action": {"kind": "analyze"}}):
            path = options.pop("path", None)
            desk.model.script = [[_suggest()], "建議加入規格：例子都放附錄。"]
            await desk.send("以後例子都放附錄", path, **options)
            assert TOOL not in desk.model.tools[-1] and "writingSuggestion" not in desk.result
        # A @grill turn only checks the text.
        await desk.send("@grill 以後例子都放附錄", desk.a)
        assert TOOL not in desk.model.tools[-1]

    asyncio.run(run())


def test_a_failed_or_stopped_turn_delivers_no_suggestion(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        before = _files(desk)
        reached = asyncio.Event()

        async def hang_after_the_tool():
            if len(desk.model.calls[-1]) and any(isinstance(m, ToolMessage) for m in desk.model.calls[-1]):
                reached.set()
                await asyncio.Event().wait()

        desk.model.script, desk.model.wait = [[_suggest()], "不會送達。"], hang_after_the_tool
        turn_id, context = uuid.uuid4().hex, await desk.context("以後例子都放附錄", desk.a)
        turn = asyncio.create_task(desk.send("以後例子都放附錄", context=context, turn_id=turn_id))
        await reached.wait()
        work = desk.service._turn_work
        assert work.writing_suggestion is not None
        stopped = await desk.service.dispatch("session.stop", {
            "sessionId": desk.service.session.session_id, "turnId": turn_id, "parentRequestId": work.parent_request_id,
        })
        assert "writingSuggestion" not in stopped
        with pytest.raises(DesktopServiceError):
            await turn
        assert _files(desk) == before
        # Sending it again starts over and can offer it then.
        desk.model.script, desk.model.wait = [[_suggest()], "好。"], None
        await desk.send("以後例子都放附錄", context=context, turn_id=turn_id, retry=True)
        assert desk.result["writingSuggestion"]["text"] == LINE

    asyncio.run(run())
