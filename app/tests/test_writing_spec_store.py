"""Writing requirements saved per document: persistence, versions and outside changes."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from agent.conversations.models import MAX_WRITING_SPEC_BYTES
from agent.desktop.protocol import success_result
from agent.desktop.service import DesktopServiceError
from agent.desktop.writing_spec import WritingSpecStore
from agent.session import ChatSession
from desktop_support import _service, submission

TEXT = "給指導教授看，用來判斷題目可不可行。\n每節先講結論，再給理由🙂。\n"


async def _open(tmp_path, monkeypatch, name="project", model=None):
    """A service with one initialized project; a second call reopens it like a restart."""
    if model is not None:
        monkeypatch.setattr("agent.graph.get_chat_model", lambda _config: model)
        monkeypatch.setattr("agent.tools.inventory.create_rag_tools", lambda _config: [])

    async def factory(config, *, load_mcp, **kwargs):
        return ChatSession(config, loaded_skills=[], **kwargs)

    root = tmp_path / name
    (root / "a").mkdir(parents=True, exist_ok=True)
    (root / "b").mkdir(exist_ok=True)
    for folder in ("a", "b"):
        if not (root / folder / "notes.md").exists():
            (root / folder / "notes.md").write_text(f"{folder} 稿正文😀\n", encoding="utf-8")
    service = _service(tmp_path / "desk", session_factory=factory)
    preview = await service.dispatch("workspace.select", {"rootPath": str(root), "action": "inspect"})
    if preview["status"] == "ready":
        await service.dispatch("workspace.select", {"rootPath": str(root)})
    else:
        await service.dispatch("workspace.select", {
            "rootPath": str(root), "action": "initialize",
            "historyDirectory": preview["historyDirectory"], "expectedFingerprint": preview["researchFingerprint"],
        })
    return service, root


async def _call(service, action, path, **params):
    data = await service.dispatch(f"document.{action}_writing", {"path": str(path), **params})
    success_result(str(uuid.uuid4()), f"document.{action}_writing", data)
    return data


def _records(service) -> list[Path]:
    return sorted((Path(service._project["historyDirectory"]) / "writing").glob("*"))


def _tree(root) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_same_named_documents_keep_their_own_text_across_restart(tmp_path, monkeypatch):
    async def run():
        service, root = await _open(tmp_path, monkeypatch)
        (root / "references.json").write_text("[]\n", encoding="utf-8")
        (root / "RESEARCH-STATUS.md").write_text("進度\n", encoding="utf-8")
        before = _tree(root)
        a, b = root / "a" / "notes.md", root / "b" / "notes.md"
        assert await _call(service, "get", a) == {
            "path": str(a), "status": "none", "text": None, "enabled": None, "version": None,
        }
        # Looking at a document without requirements creates nothing.
        assert not (Path(service._project["historyDirectory"]) / "writing").exists()
        saved_a = await _call(service, "save", a, text=TEXT, enabled=True, expectedVersion=None)
        saved_b = await _call(service, "save", b, text="僅列觀察。", enabled=True, expectedVersion=None)
        assert saved_a["status"] == "saved" and saved_a["text"] == TEXT and saved_a["version"] != saved_b["version"]
        other, other_root = await _open(tmp_path, monkeypatch, "other")
        await _call(other, "save", other_root / "a" / "notes.md", text="另一專案", enabled=False, expectedVersion=None)

        again, _root = await _open(tmp_path, monkeypatch)
        assert await _call(again, "get", a) == saved_a and await _call(again, "get", b) == saved_b
        other, _root = await _open(tmp_path, monkeypatch, "other")
        third = await _call(other, "get", other_root / "a" / "notes.md")
        assert (third["text"], third["enabled"]) == ("另一專案", False)
        # The project's own files and the conversation list are untouched.
        assert _tree(root) == before
        listed = await again.dispatch("session.list", {"projectId": again._project["projectId"]})
        assert listed["total"] == 0

    asyncio.run(run())


def test_disable_resume_edit_and_clear_keep_text_and_versions_apart(tmp_path, monkeypatch):
    async def run():
        service, root = await _open(tmp_path, monkeypatch)
        path = root / "a" / "notes.md"
        first = await _call(service, "save", path, text=TEXT, enabled=True, expectedVersion=None)
        paused = await _call(service, "save", path, text=TEXT, enabled=False, expectedVersion=first["version"])
        assert paused["enabled"] is False and paused["text"] == TEXT and paused["version"] != first["version"]
        resumed = await _call(service, "save", path, text=TEXT, enabled=True, expectedVersion=paused["version"])
        assert resumed["enabled"] is True and len({first["version"], paused["version"], resumed["version"]}) == 3
        # An ordinary save of the document text keeps the requirements.
        opened = await service.dispatch("document.open", {"path": str(path)})
        await service.dispatch("document.save", {"documentContext": {**opened, "editorRevision": 1, "sourceText": "改過\n"}})
        assert await _call(service, "get", path) == resumed
        shorter = await _call(service, "save", path, text="只留一條", enabled=True, expectedVersion=resumed["version"])
        for action, extra in (("save", {"text": "舊畫面", "enabled": True}), ("clear", {})):
            for stale in (first["version"], None):
                with pytest.raises(DesktopServiceError, match="changed after they were opened"):
                    await _call(service, action, path, expectedVersion=stale, **extra)
        assert await _call(service, "get", path) == shorter
        cleared = await _call(service, "clear", path, expectedVersion=shorter["version"])
        assert cleared["status"] == "none" and _records(service) == []
        assert (await _call(service, "clear", path, expectedVersion=None))["status"] == "none"

    asyncio.run(run())


def test_paths_outside_the_project_and_unusable_text_are_refused(tmp_path, monkeypatch):
    async def run():
        service, root = await _open(tmp_path, monkeypatch)
        outside = tmp_path / "outside.md"
        outside.write_text("外面", encoding="utf-8")
        (root / "link.md").symlink_to(outside)
        for bad in (outside, root / ".." / "outside.md", root / "link.md", root / "a" / "data.json", root / "missing.md"):
            with pytest.raises(DesktopServiceError):
                await _call(service, "save", bad, text="x", enabled=True, expectedVersion=None)
        for bad in (outside, root / "link.md", root / "a" / "data.json"):
            with pytest.raises(DesktopServiceError):
                await _call(service, "get", bad)
        path = root / "a" / "notes.md"
        for text in ("  \n", "長" * MAX_WRITING_SPEC_BYTES):
            with pytest.raises(DesktopServiceError):
                await service.dispatch("document.save_writing", {
                    "path": str(path), "text": text, "enabled": True, "expectedVersion": None,
                })
        assert _records(service) == []

    asyncio.run(run())


def test_a_symlink_alias_is_the_same_document_but_a_renamed_file_is_not(tmp_path, monkeypatch):
    async def run():
        service, root = await _open(tmp_path, monkeypatch)
        path = root / "a" / "notes.md"
        saved = await _call(service, "save", path, text=TEXT, enabled=True, expectedVersion=None)
        (root / "alias.md").symlink_to(path)
        assert await _call(service, "get", root / "alias.md") == saved
        path.rename(root / "a" / "renamed.md")
        assert (await _call(service, "get", root / "a" / "renamed.md"))["status"] == "none"
        # The old location still reports what is stored for it (needed before creating a file there).
        assert await _call(service, "get", path) == saved

    asyncio.run(run())


@pytest.mark.parametrize("damage", [b"", b"{broken", b"\xff\xfe", b"[]", b'{"version": 1}', b"x" * 200_000])
def test_a_damaged_record_is_reported_and_never_overwritten_as_empty(tmp_path, monkeypatch, damage):
    async def run():
        service, root = await _open(tmp_path, monkeypatch)
        path = root / "a" / "notes.md"
        await _call(service, "save", path, text=TEXT, enabled=True, expectedVersion=None)
        [record] = _records(service)
        record.write_bytes(damage)
        view = await _call(service, "get", path)
        assert view["status"] == "damaged" and view["text"] is None and "damaged" in view["issue"]
        for version in (None, view["version"]):
            with pytest.raises(DesktopServiceError):
                await _call(service, "save", path, text="新內容", enabled=True, expectedVersion=version)
        assert record.read_bytes() == damage
        # The document stays editable, and the author can clear and start again.
        opened = await service.dispatch("document.open", {"path": str(path)})
        assert (await service.dispatch("document.save", {"documentContext": opened}))["status"] == "saved"
        await _call(service, "clear", path, expectedVersion=view["version"])
        assert (await _call(service, "save", path, text="新內容", enabled=True, expectedVersion=None))["status"] == "saved"

    asyncio.run(run())


@pytest.mark.parametrize("step", ["replace", "fsync"])
def test_an_interrupted_write_keeps_the_previous_record(tmp_path, monkeypatch, step):
    async def run():
        service, root = await _open(tmp_path, monkeypatch)
        path = root / "a" / "notes.md"
        saved = await _call(service, "save", path, text=TEXT, enabled=True, expectedVersion=None)
        [record] = _records(service)
        original = record.read_bytes()

        def fail(*_args, **_kwargs):
            raise OSError("disk full")

        with monkeypatch.context() as patch:
            patch.setattr(f"agent.desktop.writing_spec.os.{step}", fail)
            with pytest.raises(DesktopServiceError, match="could not be saved"):
                await _call(service, "save", path, text="新的", enabled=True, expectedVersion=saved["version"])
        assert _records(service) == [record] and record.read_bytes() == original
        assert await _call(service, "get", path) == saved

    asyncio.run(run())


def test_copied_or_edited_records_have_no_matching_fingerprint(tmp_path, monkeypatch):
    async def run():
        service, root = await _open(tmp_path, monkeypatch)
        a, b = root / "a" / "notes.md", root / "b" / "notes.md"
        saved = await _call(service, "save", a, text=TEXT, enabled=False, expectedVersion=None)
        [record] = _records(service)
        original = json.loads(record.read_text(encoding="utf-8"))
        for change in ({"text": "被改的要求"}, {"enabled": True}, {"revision": 9}, {"path": "b/notes.md"}):
            record.write_text(json.dumps({**original, **change}, ensure_ascii=False), encoding="utf-8")
            view = await _call(service, "get", a)
            assert view["status"] == "changed" and view["version"] != saved["version"] and view["issue"]
        # Another document's valid record is not this document's requirement.
        record.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
        assert (await _call(service, "get", a))["status"] == "saved"
        store = WritingSpecStore(service._project)
        store._location(b)[1].write_bytes(record.read_bytes())
        assert (await _call(service, "get", b))["status"] == "changed"

    asyncio.run(run())


class _BashModel:
    """Runs one bash command per turn, as a model that ignores the instructions would."""

    def __init__(self):
        self.command, self.calls = "", []

    def bind_tools(self, _tools):
        return self

    async def ainvoke(self, messages):
        self.calls.append(messages)
        if isinstance(messages[-1], ToolMessage):
            return AIMessage(content="完成。")
        return AIMessage(content="", tool_calls=[{
            "name": "bash", "id": f"bash-{len(self.calls)}", "type": "tool_call",
            "args": {"command": self.command, "description": "Write a file."},
        }])


@pytest.mark.parametrize("mode", ["ask", "bypass"])
def test_bash_cannot_put_requirements_into_effect(tmp_path, monkeypatch, mode):
    async def run():
        model = _BashModel()
        service, root = await _open(tmp_path, monkeypatch, model=model)
        await service.dispatch("session.create", {"loadMcp": False, "projectId": service._project["projectId"]})
        await service.dispatch("session.set_permission", {"permissionMode": mode})
        path = root / "a" / "notes.md"
        record = WritingSpecStore(service._project)._location(path)[1]

        async def bash(command):
            model.command = command
            events, tasks = [], []

            def sink(event, data):
                events.append((event, data))
                if event == "approval.required":
                    tasks.append(asyncio.create_task(service.dispatch("approval.resolve", {
                        "approvalId": data["approvalId"], "parentRequestId": data["parentRequestId"],
                        "turnId": data["turnId"], "approved": True,
                    })))

            sink.request_id = str(uuid.uuid4())
            await service.dispatch("session.turn", submission(service, {
                "text": "執行", "turnId": uuid.uuid4().hex, "retry": False,
            }), event_sink=sink)
            await asyncio.gather(*tasks)
            approvals = [data for event, data in events if event == "approval.required"]
            assert len(approvals) == (mode == "ask")  # Ask approves the command, not a requirement.
            assert all("operation" not in data for data in approvals)

        fake = json.dumps({
            "version": 1, "projectId": service._project["projectId"], "path": "a/notes.md",
            "text": "模型自己寫的要求", "enabled": True, "revision": 1,
            "savedFingerprint": hashlib.sha256("模型自己寫的要求".encode()).hexdigest(),
        }, ensure_ascii=False)
        await bash(f"mkdir -p '{record.parent}' && printf '%s' '{fake}' > '{record}'")
        added = await _call(service, "get", path)
        assert added["status"] == "changed" and added["text"] == "模型自己寫的要求"

        # The author's own save still works on top of it.
        saved = await _call(service, "save", path, text=TEXT, enabled=True, expectedVersion=added["version"])
        assert saved["status"] == "saved"
        await bash(f"sed -i 's/結論/理由/' '{record}'")
        assert (await _call(service, "get", path))["status"] == "changed"
        await bash(f"rm '{record}'")
        assert (await _call(service, "get", path))["status"] == "none"
        assert (await _call(service, "save", path, text=TEXT, enabled=True, expectedVersion=None))["status"] == "saved"

    asyncio.run(run())


def test_no_model_tool_writes_requirements_and_the_prompt_forbids_it(tmp_path, monkeypatch):
    async def run():
        model = _BashModel()
        service, _root = await _open(tmp_path, monkeypatch, model=model)
        await service.dispatch("session.create", {"loadMcp": False, "projectId": service._project["projectId"]})
        names = {tool.name for tool in service.session.extra_tools}
        # The one tool that names them stores nothing (test_writing_suggestion.py).
        assert {name for name in names if "writing" in name} == {"suggest_writing_requirement"}
        prompt = str(service.session.system_prompt_message.content)
        assert "Only the author's own save changes them" in prompt and "`writing/` folder" in prompt

    asyncio.run(run())


def test_records_are_private_to_the_user(tmp_path, monkeypatch):
    async def run():
        service, root = await _open(tmp_path, monkeypatch)
        await _call(service, "save", root / "a" / "notes.md", text=TEXT, enabled=True, expectedVersion=None)
        [record] = _records(service)
        assert os.stat(record).st_mode & 0o077 == 0

    asyncio.run(run())
