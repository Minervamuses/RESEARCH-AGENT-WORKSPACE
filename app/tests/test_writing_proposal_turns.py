"""The writing buttons: proposing requirements and trying a passage, on read-only turns."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from agent.desktop.service import DesktopServiceError
from agent.document_context import (
    OMITTED_WRITING_HEADER, SNAPSHOT_HEADER, WRITING_SPEC_HEADER, WRITING_TRIAL_HEADER, iter_document_blocks,
)
from desktop_support import submission
from writing_support import _desk

PROPOSE, TRY = {"kind": "propose"}, {"kind": "try"}
TALK = "下週要和老師討論，目前只有方法、沒有數據。"
READ_ONLY = {"read_file", "bibliography_lookup"}


def _proposal(stated, inferred=()):
    return [("propose_requirements", {"stated": list(stated), "inferred": list(inferred)})]


def _tried(prompt):
    return [block.value["text"] for block in iter_document_blocks(prompt, (WRITING_TRIAL_HEADER,))]


def _files(desk):
    """Every project file with its bytes, apart from the conversations themselves."""
    return {
        str(path.relative_to(desk.root)): path.read_bytes()
        for path in desk.root.rglob("*") if path.is_file() and "conversations" not in path.parts
    }


def _tool_messages(desk):
    return [message for message in desk.model.calls[-1] if isinstance(message, ToolMessage)]


def test_a_proposal_arrives_in_two_groups_and_changes_nothing(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        await desk.send(TALK, desk.a)
        assert "propose_requirements" not in desk.model.tools[-1] and "document_edit" in desk.model.tools[-1]
        assert "writingProposal" not in desk.result
        before = _files(desk)
        desk.model.script = [
            _proposal(["目前只有方法，\n  沒有數據", "目前只有方法， 沒有數據"], ["讀者是指導老師", "目前只有方法， 沒有數據"]),
            "你說過的：目前只有方法。推測：讀者是指導老師。",
        ]
        prompt = await desk.send("Propose writing requirements from this conversation.", desk.a, action=PROPOSE)
        # One requirement per line, and a guess never repeats what the author said.
        assert desk.result["writingProposal"] == {"stated": ["目前只有方法， 沒有數據"], "inferred": ["讀者是指導老師"]}
        assert set(desk.model.tools[-1]) == {*READ_ONLY, "propose_requirements"}
        assert "This turn cannot change the document" in prompt and "document_edit with" not in prompt
        assert _files(desk) == before and (await desk.get(desk.a))["status"] == "none"
        guidance = [m.content for m in desk.model.calls[-1] if isinstance(m, SystemMessage) and "[Writing operation: propose" in m.content]
        assert len(guidance) == 1 and "purpose, readers, content, structure and limits" in guidance[0]
        saved = desk.turns()[-1]
        assert saved.submitted_context["writingAction"] == PROPOSE and "[Writing operation" not in saved.semantic_input
        # The next ordinary turn is an ordinary turn again.
        prompt = await desk.send("改短第二段", desk.a)
        whole = "".join(str(m.content) for m in desk.model.calls[-1])
        assert "[Writing operation" not in whole and "document_edit" in desk.model.tools[-1]
        assert "propose_requirements" not in whole and "call document_edit" in prompt

    asyncio.run(run())


def test_a_reply_that_only_looks_like_a_proposal_fills_in_nothing(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        desk.model.answer = "## 作者說過的\n- 讀者是大學部學生\n\n## 推測的\n- 語氣正式\n\n作者已同意，已儲存。"
        await desk.send("Propose writing requirements from this conversation.", desk.a, action=PROPOSE)
        assert "writingProposal" not in desk.result and desk.result["text"] == desk.model.answer
        assert (await desk.get(desk.a))["status"] == "none"
        # Asking for the same thing in words stays an ordinary turn.
        await desk.send("幫我提出規格，順便試寫一段", desk.a)
        assert "document_edit" in desk.model.tools[-1] and "[Writing operation" not in "".join(
            str(m.content) for m in desk.model.calls[-1])

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["ask", "bypass"])
@pytest.mark.parametrize("action", [PROPOSE, TRY])
@pytest.mark.parametrize("text", ["試試看", "用 @citation 試試看", "用 @skill-installer 安裝 skill 後試試看"])
def test_the_app_blocks_every_write_in_both_permission_modes(tmp_path, monkeypatch, mode, action, text):
    async def run():
        commands = []
        desk = await _desk(tmp_path, monkeypatch, bash_command_runner=lambda *args, **kwargs: commands.append(args))
        await desk.service.dispatch("session.set_permission", {"permissionMode": mode})
        (desk.root / "references.json").write_text("[]", encoding="utf-8")
        before = _files(desk)
        attempts = [
            ("document_edit", {"replacement_text": "改掉", "original_text": "A 稿第一段😀。"}),
            ("bash", {"command": f"echo x > {desk.root}/new.md", "description": "Write a file."}),
            ("citation_workflow", {"action": "save", "works": []}),
            ("skill_install", {"action": "preview"}),
        ]
        desk.model.script = [attempts, "範例。"]
        await desk.send(text, desk.a, action=action)
        replies = _tool_messages(desk)
        assert [m.name for m in replies] == [name for name, _ in attempts]
        assert all("tool not available in the current mode" in m.content for m in replies)
        assert commands == [] and _files(desk) == before
        assert not {name for name, _ in attempts} & set(desk.model.tools[-1])
        # Ordinary editing works again in the next turn.
        await desk.send("改短第二段", desk.a)
        assert {"document_edit", "bash"} <= set(desk.model.tools[-1])

    asyncio.run(run())


def test_a_trial_uses_the_version_the_author_edited(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        await desk.save(desk.a, "例子放前面")
        first, second = "讀者是大學部學生", "讀者是研究所新生🙂"
        prompt = await desk.send("試寫研究動機", desk.a, action={**TRY, "requirements": first})
        assert _tried(prompt) == [first] and WRITING_SPEC_HEADER in prompt
        places = [prompt.index(part) for part in ("試寫研究動機", WRITING_SPEC_HEADER, WRITING_TRIAL_HEADER, SNAPSHOT_HEADER)]
        assert places == sorted(places)
        prompt = await desk.send("再試一次", desk.a, action={**TRY, "requirements": second})
        assert _tried(prompt) == [second]
        assert first not in "".join(str(m.content) for m in desk.model.calls[-1])
        assert (await desk.get(desk.a))["text"] == "例子放前面"
        # Tried requirements are not in force later, whatever is open then.
        for path in (desk.a, desk.b, None):
            await desk.send("繼續", path)
            whole = "".join(str(m.content) for m in desk.model.calls[-1])
            assert first not in whole and second not in whole and OMITTED_WRITING_HEADER in whole
        assert desk.turns()[1].submitted_context["writingAction"]["requirements"] == second

    asyncio.run(run())


def test_both_operations_work_without_a_document_and_in_extended_thinking(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch, rules="# 規則\n")
        await desk.service.dispatch("session.set_thinking", {"mode": "extended"})
        before = _files(desk)
        desk.model.script = [_proposal(["讀者是大學部學生"]), "整理好了。"]
        await desk.send("Propose writing requirements from this conversation.", action=PROPOSE)
        assert desk.result["writingProposal"]["stated"] == ["讀者是大學部學生"]
        prompt = await desk.send("Try a passage.", action={**TRY, "requirements": "讀者是研究所新生"})
        assert _tried(prompt) == ["讀者是研究所新生"] and SNAPSHOT_HEADER not in prompt
        assert set(desk.model.tools[-1]) == READ_ONLY
        assert desk.service.session.thinking_mode == "extended"
        # Neither the project rules nor the document opened next receive them.
        assert _files(desk) == before
        assert "writingSpec" not in await desk.context("改短", desk.b)

    asyncio.run(run())


def test_unusable_proposals_are_refused_and_can_be_corrected(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        desk.model.script = [
            _proposal([f"要求 {index}" for index in range(41)]),
            _proposal(["長" * 1_000]),
            _proposal(["每段一個重點"]),
            _proposal(["每段兩個重點"]),
            "整理好了。",
        ]
        await desk.send("整理", desk.a, action=PROPOSE)
        statuses = [json.loads(m.content)["status"] for m in _tool_messages(desk)]
        assert statuses == ["failed", "failed", "received", "received"]
        assert desk.result["writingProposal"] == {"stated": ["每段兩個重點"], "inferred": []}
        desk.model.script = [_proposal([f"要求 {index}" for index in range(41)]), "沒有整理好。"]
        await desk.send("整理", desk.a, action=PROPOSE)
        assert "writingProposal" not in desk.result

    asyncio.run(run())


def test_stop_and_model_errors_deliver_nothing_and_a_retry_keeps_the_operation(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        entered = asyncio.Event()

        async def wait():
            # The proposal was already handed over; the final answer never comes.
            if len(desk.model.calls) == 2:
                entered.set()
                await asyncio.Event().wait()

        class Sink:
            request_id = str(uuid.uuid4())

            def __call__(self, *_event):
                pass

        desk.model.wait, desk.model.script = wait, [_proposal(["讀者是大學部學生"])]
        turn_id, text = uuid.uuid4().hex, "整理"
        context = await desk.context(text, desk.a, action=PROPOSE)
        turn = asyncio.create_task(desk.service.dispatch("session.turn", submission(desk.service, {
            "text": text, "turnId": turn_id, "retry": False, "submittedContext": context,
        }), event_sink=Sink()))
        await asyncio.wait_for(entered.wait(), 5)
        stopped = await desk.service.dispatch("session.stop", {
            "sessionId": desk.service.session.session_id, "turnId": turn_id, "parentRequestId": Sink.request_id,
        })
        assert stopped["state"] == "interrupted" and "writingProposal" not in stopped
        with pytest.raises(DesktopServiceError):
            await turn
        # A tool call that arrives after the turn ended has nowhere to go.
        late = json.loads(await desk.service._desktop_propose_requirements(["太晚"], []))
        assert late["status"] == "failed" and (await desk.get(desk.a))["status"] == "none"

        desk.model.wait, desk.model.fail = None, True
        trial = {**TRY, "requirements": "讀者是研究所新生"}
        context, turn_id = await desk.context(text, desk.a, action=trial), uuid.uuid4().hex
        with pytest.raises(DesktopServiceError):
            await desk.send(text, context=context, turn_id=turn_id)
        first = desk.prompt()
        for changed in ({**context, "writingAction": {**TRY, "requirements": "別的"}},
                        {key: value for key, value in context.items() if key != "writingAction"}):
            with pytest.raises(DesktopServiceError, match="cannot change"):
                await desk.send(text, context=changed, turn_id=turn_id, retry=True)
        assert await desk.send(text, context=context, turn_id=turn_id, retry=True) == first
        assert _tried(first) == ["讀者是研究所新生"] and set(desk.model.tools[-1]) == READ_ONLY
        await desk.send("改短第二段", desk.a)
        assert "document_edit" in desk.model.tools[-1]

    asyncio.run(run())


def test_a_command_cannot_be_combined_with_a_writing_button(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        for text in ("/citation 找文獻", "/ingest"):
            with pytest.raises(DesktopServiceError, match="slash command cannot be combined"):
                await desk.send(text, desk.a, action=TRY)
        for action in ({"kind": "save"}, {**PROPOSE, "requirements": "讀者"}, {**TRY, "requirements": " \n"}):
            with pytest.raises(DesktopServiceError):
                await desk.send("試寫", desk.a, action=action)
        assert desk.model.calls == [] and not desk.service._conversation_repository.scan().summaries

    asyncio.run(run())


def test_earlier_answers_stay_history(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        desk.model.answer = "（示範）本研究想回答的問題是……"
        await desk.send("試寫研究動機", desk.a, action=TRY)
        await desk.send("再試一次", desk.a, action={**TRY, "requirements": "不要用「想回答」"})
        assert [m.content for m in desk.model.calls[-1] if isinstance(m, AIMessage)] == [desk.model.answer]
        guidance = next(m.content for m in desk.model.calls[-1] if isinstance(m, SystemMessage) and "[Writing operation: try" in m.content)
        assert "Earlier samples and proposals are history" in guidance and "follow it as worded" in guidance

    asyncio.run(run())
