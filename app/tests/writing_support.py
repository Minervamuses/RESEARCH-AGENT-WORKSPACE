"""An opened project with documents, writing requirements and a scripted model."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage

from agent.session import ChatSession
from agent.skills.runtime import resolve_skill_references
from desktop_support import _service, submission


class _Model:
    """Records each model input; can fail once after the prompt was saved, or follow a script."""

    def __init__(self):
        self.calls, self.tools, self.fail, self.answer = [], [], False, "好的。"
        # Replies used before `answer`: a text, or a list of (tool name, arguments).
        self.script, self.wait = [], None

    def bind_tools(self, tools):
        # The graph keeps one bound model per tool set, so each remembers its own.
        names = tuple(tool.name for tool in tools)
        return SimpleNamespace(ainvoke=lambda messages: self.reply(messages, names))

    async def reply(self, messages, names):
        self.calls.append(messages)
        self.tools.append(names)
        if self.fail:
            self.fail = False
            raise RuntimeError("offline")
        if self.wait is not None:
            await self.wait()
        reply = self.script.pop(0) if self.script else self.answer
        if isinstance(reply, str):
            return AIMessage(content=reply)
        return AIMessage(content="", tool_calls=[
            {"name": name, "args": args, "id": f"call-{len(self.calls)}-{index}"} for index, (name, args) in enumerate(reply)
        ])


class _Desk:
    """One opened project with documents A and B, sending turns as the desktop app does."""

    def __init__(self, service, model, root):
        self.service, self.model, self.root = service, model, root
        self.a, self.b = root / "a.md", root / "b.md"

    async def get(self, path):
        return await self.service.dispatch("document.get_writing", {"path": str(path)})

    async def save(self, path, text, enabled=True):
        view = await self.get(path)
        return await self.service.dispatch("document.save_writing", {
            "path": str(path), "text": text, "enabled": enabled, "expectedVersion": view["version"],
        })

    async def context(self, text, path=None, *, spec="current", references=(), action=None):
        project = await self.service.dispatch("workspace.select", {"rootPath": str(self.root), "action": "inspect"})
        context = {
            "projectId": project["projectId"], "rootPath": project["rootPath"], "permissionMode": self.service.permission_mode,
            "requestedThinkingMode": self.service.session.thinking_mode,
            "skillReferences": resolve_skill_references(text, self.service.session.loaded_skills),
            "projectRules": {"text": project["rulesText"], "fingerprint": project["rulesFingerprint"]},
            "references": list(references),
        }
        if path is not None:
            context["documentContext"] = await self.service.dispatch("document.open", {"path": str(path)})
            view = await self.get(path) if spec == "current" else spec
            if view is not None and view["status"] == "saved" and view["enabled"]:
                context["writingSpec"] = {key: view[key] for key in ("path", "version", "text")}
        if action is not None:
            context["writingAction"] = action
        return context

    async def send(self, text, path=None, *, context=None, turn_id=None, retry=False, **options):
        context = context or await self.context(text, path, **options)
        turn_id = turn_id or uuid.uuid4().hex
        self.result = None
        self.result = await self.service.dispatch("session.turn", submission(self.service, {
            "text": text, "turnId": turn_id, "retry": retry, "submittedContext": context,
        }))
        return self.prompt()

    def prompt(self):
        return next(message.content for message in reversed(self.model.calls[-1]) if isinstance(message, HumanMessage))

    def history(self):
        return [message.content for message in self.model.calls[-1][:-1] if isinstance(message, HumanMessage)]

    def turns(self):
        return self.service._conversation_repository.load(self.service.session.session_id).document.turns


async def _desk(tmp_path, monkeypatch, rules="", **options):
    model = _Model()
    monkeypatch.setattr("agent.graph.get_chat_model", lambda _config: model)
    monkeypatch.setattr("agent.tools.inventory.create_rag_tools", lambda _config: [])

    async def factory(config, *, load_mcp, **kwargs):
        return ChatSession(config, **kwargs)

    root = tmp_path / "project"
    root.mkdir()
    if rules:
        (root / "RESEARCH.md").write_text(rules, encoding="utf-8")
    service = _service(tmp_path / "desk", session_factory=factory, **options)
    preview = await service.dispatch("workspace.select", {"rootPath": str(root), "action": "inspect"})
    project = await service.dispatch("workspace.select", {
        "rootPath": str(root), "action": "initialize",
        "historyDirectory": preview["historyDirectory"], "expectedFingerprint": preview["researchFingerprint"],
    })
    await service.dispatch("session.create", {"loadMcp": False, "projectId": project["projectId"]})
    desk = _Desk(service, model, root)
    desk.a.write_text("A 稿第一段😀。\n\nA 稿第二段。\n", encoding="utf-8")
    desk.b.write_text("B 稿觀察。\n", encoding="utf-8")
    return desk
