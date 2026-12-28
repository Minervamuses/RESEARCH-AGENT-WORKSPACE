"""From a conversation to a new document, and on to the next day, as the desktop app sends it."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from langchain_core.messages import SystemMessage, ToolMessage

from agent.desktop.errors import DesktopServiceError
from agent.document_context import SNAPSHOT_HEADER, WRITING_SPEC_HEADER, WRITING_TRIAL_HEADER, iter_document_blocks
from desktop_support import submission
from writing_support import _desk

DRAFT, TEXT = {"kind": "draft"}, "Draft a new document."
BODY = "# 第一課：張量\n\n先建立一個張量。\n\n再看它的形狀。\n"
SPEC = "學生會 Python，沒有 PyTorch 經驗。\n每節附可執行範例。"


def _requirements(stated=(), inferred=()):
    return ("propose_requirements", {"stated": list(stated), "inferred": list(inferred)})


def _document(text=BODY, file_name="lecture.md"):
    return ("propose_new_document", {"text": text, "file_name": file_name})


def _statuses(desk):
    return [m.content for m in desk.model.calls[-1] if isinstance(m, ToolMessage)]


def _instructions(desk):
    return next(m.content for m in desk.model.calls[-1] if isinstance(m, SystemMessage) and "[Writing operation: draft" in m.content)


def _files(desk):
    history = desk.root / desk.service._project["historyDirectory"]
    return {
        str(path): path.read_bytes() for base in (desk.root, history) for path in base.rglob("*")
        if path.is_file() and "conversations" not in path.parts
    }


async def _create(desk, path="lecture.md", text=BODY, requirements=SPEC):
    return await desk.service.dispatch("document.create", {
        "operationId": uuid.uuid4().hex, "path": path, "text": text,
        **({} if requirements is None else {"requirements": requirements}),
    })


def _bypass(desk):
    return desk.service.dispatch("session.set_permission", {"permissionMode": "bypass"})


def test_from_an_empty_project_to_one_open_document(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        await _bypass(desk)
        desk.a.unlink()
        desk.b.unlink()
        before = _files(desk)
        await desk.send("我要寫實驗室的 PyTorch 教材，學生會 Python。")
        desk.model.script = [[_requirements(["學生會 Python"], ["語氣輕鬆"])], "整理如下。"]
        await desk.send("Propose writing requirements from this conversation.", action={"kind": "propose"})
        assert desk.result["writingProposal"] == {"stated": ["學生會 Python"], "inferred": ["語氣輕鬆"]}
        desk.model.script = ["試寫：張量就像多維的清單。"]
        await desk.send("Try a passage.", action={"kind": "try", "requirements": "學生會 Python"})

        # The author changed a requirement, so the draft follows that version and asks for no other.
        desk.model.script = [[_document()], "寫了第一課。"]
        prompt = await desk.send(TEXT, action={**DRAFT, "requirements": SPEC})
        assert [block.value["text"] for block in iter_document_blocks(prompt, (WRITING_TRIAL_HEADER,))] == [SPEC]
        assert desk.result["writingDocument"] == {"fileName": "lecture.md", "text": BODY} and "writingProposal" not in desk.result
        assert set(desk.model.tools[-1]) == {"read_file", "bibliography_lookup", "propose_new_document"}
        assert "the author's current version for the new document" in _instructions(desk)
        assert _files(desk) == before

        result = await _create(desk)
        path = desk.root / "lecture.md"
        assert path.read_text(encoding="utf-8") == BODY and "試寫" not in BODY
        assert result["writing"]["text"] == SPEC and "語氣輕鬆" not in result["writing"]["text"]
        added = set(_files(desk)) - set(before)
        assert len(added) == 2 and str(path) in added

    asyncio.run(run())


def test_a_first_draft_also_collects_what_the_author_said(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        desk.model.script = [[_requirements(["每節附範例"], ["可能不需要數學"]), _document()], "好。"]
        await desk.send(TEXT, action=DRAFT)
        assert desk.result["writingProposal"] == {"stated": ["每節附範例"], "inferred": ["可能不需要數學"]}
        assert desk.result["writingDocument"]["text"] == BODY
        guidance = _instructions(desk)
        # The same rules as for a proposal: one-time wishes, replaced ones and those not to be saved stay out.
        assert "Leave out what was meant for one time or one passage, what the author asked not to save" in guidance
        assert "keep only the latest version" in guidance and "never the requirements" in guidance

    asyncio.run(run())


def test_the_open_document_and_its_requirements_stay_out_of_a_new_draft(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        await desk.save(desk.a, "A 稿專用的要求")
        prompt = await desk.send(TEXT, action=DRAFT)
        assert SNAPSHOT_HEADER not in prompt and WRITING_SPEC_HEADER not in prompt and "A 稿" not in prompt
        with pytest.raises(DesktopServiceError):
            await desk.send(TEXT, desk.a, action=DRAFT)

    asyncio.run(run())


@pytest.mark.parametrize(("document", "words"), [
    (_document(" \n"), "no text"), (_document(file_name="notes/a.md"), "plain file name"), (_document(file_name="a.docx"), "plain file name"),
    (_document("見 [@invented2020]。"), "invented2020"), (_document("見 \\cite{invented2020}。", "a.tex"), "invented2020"),
    (_document("字" * 400_000), "exceeds"),
])
def test_an_unusable_draft_is_refused_and_can_be_corrected(tmp_path, monkeypatch, document, words):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        desk.model.script = [[document], [_document()], "好。"]
        await desk.send(TEXT, action=DRAFT)
        first, second = (json.loads(status) for status in _statuses(desk))
        assert first["status"] == "failed" and words in first["issue"] and second["status"] == "received"
        assert desk.result["writingDocument"]["text"] == BODY

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["ask", "bypass"])
def test_preparing_the_text_cannot_write_anything(tmp_path, monkeypatch, mode):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        if mode == "bypass":
            await _bypass(desk)
        before = _files(desk)
        attempts = [
            ("bash", {"command": f"touch {desk.root}/sneaky.md"}), ("document_edit", {"replacement_text": "x", "whole_document": True}),
            ("write_file", {"path": "sneaky.md", "content": "x"}),
        ]
        desk.model.script = [attempts, [_document()], "好。"]
        await desk.send(TEXT, action=DRAFT)
        assert all("not available" in status for status in _statuses(desk)[:3])
        assert desk.result["writingDocument"]["text"] == BODY and _files(desk) == before

        # Stop while the model is still writing: no result, no file, and the conversation goes on.
        started = asyncio.Event()

        async def hang():
            started.set()
            await asyncio.Event().wait()

        desk.model.wait = hang
        turn_id = uuid.uuid4().hex
        turn = asyncio.create_task(desk.send(TEXT, context=await desk.context(TEXT, action=DRAFT), turn_id=turn_id))
        await started.wait()
        work = desk.service._turn_work
        await desk.service.dispatch("session.stop", {
            "sessionId": desk.service.session.session_id, "turnId": turn_id, "parentRequestId": work.parent_request_id,
        })
        with pytest.raises(DesktopServiceError):
            await turn
        desk.model.wait = None
        assert _files(desk) == before
        await desk.send("繼續聊。")

    asyncio.run(run())


def test_without_requirements_the_document_stands_alone(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        await _bypass(desk)
        before = _files(desk)
        desk.model.script = [[_requirements(), _document()], "好。"]
        await desk.send(TEXT, action=DRAFT)
        assert desk.result["writingProposal"] == {"stated": [], "inferred": []}
        assert "writing" not in await _create(desk, requirements=None)
        assert set(_files(desk)) - set(before) == {str(desk.root / "lecture.md")}

    asyncio.run(run())


def test_the_next_day_another_conversation_continues_the_document(tmp_path, monkeypatch):
    async def run():
        desk = await _desk(tmp_path, monkeypatch)
        await _bypass(desk)
        created = await _create(desk)
        path = desk.root / "lecture.md"
        project = await desk.service.dispatch("workspace.select", {"rootPath": str(desk.root), "action": "open"})
        await desk.service.dispatch("session.create", {"loadMcp": False, "projectId": project["projectId"]})
        await _bypass(desk)

        context = await desk.context("把這段改短", path)
        start = len(BODY[:BODY.index("先建立")].encode("utf-16-le")) // 2
        context["documentContext"].update(rangeStartUtf16=start, rangeEndUtf16=start + len("先建立一個張量。"))
        assert context["writingSpec"]["version"] == created["writing"]["version"]
        desk.model.script = [[("document_edit", {"replacement_text": "先建張量。"})], "改好了。"]
        applied = {}

        def sink(event, data):
            if event == "document.proposed":
                applied["task"] = asyncio.create_task(desk.service.dispatch("document.apply", {
                    "turnId": data["turnId"], "callId": data["callId"], "documentContext": context["documentContext"],
                }))

        sink.request_id = "turn-1"
        await desk.service.dispatch("session.turn", submission(desk.service, {
            "text": "把這段改短", "turnId": uuid.uuid4().hex, "retry": False, "submittedContext": context,
        }), event_sink=sink)
        assert (await applied["task"])["status"] == "saved"
        assert path.read_text(encoding="utf-8") == BODY.replace("先建立一個張量。", "先建張量。")
        assert SPEC in desk.prompt() or json.dumps(SPEC, ensure_ascii=False)[1:-1] in desk.prompt()

        await desk.save(path, SPEC, enabled=False)
        assert WRITING_SPEC_HEADER not in await desk.send("再看一次", path)

    asyncio.run(run())
