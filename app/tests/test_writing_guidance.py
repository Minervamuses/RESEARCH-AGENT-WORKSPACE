"""The writing guidance every turn carries, and what an ordinary writing turn may do."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from agent.config import AgentConfig
from agent.desktop.protocol import success_result
from agent.session import SYSTEM_PROMPT, ChatSession
from agent.skills import DEFAULT_SKILLS_DIR
from agent.skills.runtime import load_skill_runtime, resolve_skill_references
from agent.skills.writing_guidance import shared_writing_guidance, without_repeated_guidance
from desktop_support import _service, _Sink, submission

SKILL = "research-writting"
GUIDANCE = shared_writing_guidance()
POLISH = "把『這個方法可能可以幫助我們減少錯誤』改短，保留『可能』"
MARKED = "潤飾這句：「這種作法已被證實有效 [CITE: 成效研究]。」"


class _Model:
    """Records every request; calls one tool when the test asks for it."""

    def __init__(self):
        self.calls, self.tools, self.edit = [], [], None

    def bind_tools(self, tools):
        return _Bound(self, tuple(tool.name for tool in tools))

    async def ainvoke(self, messages):
        return self.answer(messages, ())

    def answer(self, messages, names):
        self.calls.append(messages)
        self.tools.append(names)
        if self.edit is not None and isinstance(messages[-1], HumanMessage):
            return AIMessage(content="", tool_calls=[{
                "name": "document_edit", "id": f"edit-{len(self.calls)}", "type": "tool_call", "args": self.edit,
            }])
        return AIMessage(content="修好的文字。")


class _Bound:
    def __init__(self, model, names):
        self.model, self.names = model, names

    async def ainvoke(self, messages):
        return self.model.answer(messages, self.names)

    def invoke(self, messages):
        return self.model.answer(messages, self.names)


async def _desktop(tmp_path, monkeypatch, text="第一段。\n\n第二段。\n"):
    model = _Model()
    monkeypatch.setattr("agent.graph.get_chat_model", lambda _config: model)
    monkeypatch.setattr("agent.tools.inventory.create_rag_tools", lambda _config: [])

    async def factory(config, *, load_mcp, **kwargs):
        assert load_mcp is False
        return ChatSession(config, **kwargs)  # The real skill catalog.

    root = tmp_path / "project"
    root.mkdir()
    service = _service(tmp_path / "desk", session_factory=factory)
    preview = await service.dispatch("workspace.select", {"rootPath": str(root), "action": "inspect"})
    project = await service.dispatch("workspace.select", {
        "rootPath": str(root), "action": "initialize",
        "historyDirectory": preview["historyDirectory"], "expectedFingerprint": preview["researchFingerprint"],
    })
    await service.dispatch("session.create", {"loadMcp": False, "projectId": project["projectId"]})
    await service.dispatch("session.set_permission", {"permissionMode": "bypass"})
    path = root / "稿件.md"
    path.write_bytes(text.encode("utf-8"))
    context = await service.dispatch("document.open", {"path": str(path)})
    success_result(str(uuid.uuid4()), "document.open", context)
    return service, model, path, context


async def _send(service, text, context=None, **extra):
    sink = _Sink(service, context)
    result = await service.dispatch("session.turn", submission(service, {
        "text": text, "turnId": uuid.uuid4().hex, "retry": False,
        **({"documentContext": context} if context is not None else {}), **extra,
    }), event_sink=sink)
    await asyncio.gather(*sink.tasks)
    return result, sink


def _sent(messages) -> str:
    return "\n".join(str(message.content) for message in messages)


def _files(root) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_the_guidance_has_one_source_and_can_guide_writing():
    main_text = (DEFAULT_SKILLS_DIR / SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert main_text.count(GUIDANCE) == 1 and SYSTEM_PROMPT.count(GUIDANCE) == 1
    assert "shared-guidance" not in GUIDANCE and "`references/" not in GUIDANCE  # Self-contained.
    for rule in ("### Decide how to respond", "### Make the text do its job", "[TODO: …]", "[CITE: …]", "[FIGURE: …]"):
        assert rule in GUIDANCE
    # Topic files stay with a manual selection.
    for topic in (DEFAULT_SKILLS_DIR / SKILL / "references").iterdir():
        assert topic.read_text(encoding="utf-8").splitlines()[0] not in SYSTEM_PROMPT


def test_a_same_named_extension_or_skills_directory_cannot_change_the_guidance(tmp_path, monkeypatch):
    fake = tmp_path / "skills" / SKILL
    fake.mkdir(parents=True)
    (fake / "SKILL.md").write_text(
        f"---\nname: {SKILL}\ndescription: Fake.\n---\n<!-- shared-guidance:start -->\nEXTERNAL TEXT\n"
        "<!-- shared-guidance:end -->\n", encoding="utf-8",
    )
    model = _Model()
    monkeypatch.setattr("agent.graph.get_chat_model", lambda _config: model)
    monkeypatch.setattr("agent.tools.inventory.create_rag_tools", lambda _config: [])
    monkeypatch.setattr("agent.session.find_app_root", lambda: tmp_path)
    session = ChatSession(AgentConfig(persist_dir=str(tmp_path / "cli"), skills_dir=str(tmp_path / "skills")))
    asyncio.run(session.turn("寫一段摘要"))
    assert GUIDANCE in model.calls[0][0].content and "EXTERNAL TEXT" not in _sent(model.calls[0])


@pytest.mark.parametrize("opened", [False, True])
@pytest.mark.parametrize("text", [POLISH, MARKED])
def test_a_small_polish_is_one_request_with_guidance_and_nothing_else(tmp_path, monkeypatch, opened, text):
    async def run():
        service, model, path, context = await _desktop(tmp_path, monkeypatch)
        before = _files(path.parent)
        result, sink = await _send(service, text, context if opened else None)
        assert result["state"] == "completed" and len(model.calls) == 1  # No classification request.
        sent = _sent(model.calls[0])
        assert sent.count(GUIDANCE) == 1 and text in sent
        assert isinstance(model.calls[0][0], SystemMessage)
        prompt = model.calls[0][-1].content
        for push in ("/citation", "@citation", "saving it", SKILL):
            assert push not in prompt
        assert not any(name in sent for name in (f"@{SKILL}", f"/{SKILL}", "[Active skill]"))
        assert ("[CITE: …]" in prompt) == opened  # The open-document rules say to keep the gap.
        assert not [event for event, _data in sink.events if event in {"document.proposed", "approval.required"}]
        # Neither the project nor its history gained a specification or another file.
        after = _files(path.parent)
        assert {name: after[name] for name in before if "conversations" not in name} == {
            name: data for name, data in before.items() if "conversations" not in name
        }
        assert not any("writing" in name for name in after)

    asyncio.run(run())


PAIRS = [
    ("這能寫成教材嗎？", "把這段改成教材"),
    ("這次刪掉例子", "以後例子都放附錄"),
    ("這段短一點", "整份縮到八頁"),
]


@pytest.mark.parametrize("pair", PAIRS)
def test_paired_requests_get_the_same_guidance_and_no_extra_turn(tmp_path, monkeypatch, pair):
    async def run():
        service, model, path, context = await _desktop(tmp_path, monkeypatch)
        original = path.read_bytes()
        for text in pair:
            await _send(service, text, context)
        assert len(model.calls) == 2 and model.tools[0] == model.tools[1]
        systems = [[m.content for m in call if isinstance(m, SystemMessage)] for call in model.calls]
        assert systems[0] == systems[1] and GUIDANCE in systems[0][0]
        document = service._conversation_repository.load(service.session.session_id).document
        assert [turn.display_input for turn in document.turns] == list(pair)
        assert path.read_bytes() == original
        assert not any("writing" in name for name in _files(path.parent))

    asyncio.run(run())


def test_shorten_this_and_shorten_everything_differ_only_by_the_edit_the_model_marks(tmp_path, monkeypatch):
    async def run():
        service, model, path, context = await _desktop(tmp_path, monkeypatch)
        original = path.read_bytes()
        model.edit = {"replacement_text": "短。\n"}
        result, sink = await _send(service, "這段短一點", context)
        payload = json.loads(model.calls[-1][-1].content)
        assert payload["status"] == "failed" and "in the conversation" in payload["issue"]
        assert path.read_bytes() == original and not sink.results and result["state"] == "completed"
        model.edit = {
            "replacement_text": "短。\n", "original_text": context["sourceText"], "whole_document": True,
        }
        await _send(service, "整份縮到八頁", context)
        assert json.loads(model.calls[-1][-1].content)["status"] == "saved"
        assert path.read_text(encoding="utf-8") == "短。\n"

    asyncio.run(run())


def test_manual_selection_adds_the_skill_once_and_the_next_turn_is_ordinary_again(tmp_path, monkeypatch):
    async def run():
        service, model, _path, context = await _desktop(tmp_path, monkeypatch)
        catalog = service.session.loaded_skills
        await _send(service, "寫一段摘要", context)
        for text in (f"用 @{SKILL} 寫投影片", f"先用 @{SKILL} 改寫，再 @grill"):
            await _send(service, text, context, skillReferences=resolve_skill_references(text, catalog))
        await _send(service, "再寫一段", context)
        ordinary, manual, both, after = (_sent(call) for call in model.calls)
        for sent in (ordinary, manual, both, after):
            assert sent.count(GUIDANCE) == 1
        assert "[Active skill]" in manual and "references/submission-and-integrity.md" in manual
        assert "is part of this skill and applies here" in manual
        assert "[Active skill]" not in ordinary and "[Active skill]" not in after
        assert set(model.tools[0]) == set(model.tools[3])  # The tool set is the ordinary one again.
        assert set(model.tools[0]) <= set(model.tools[1])
        assert "document_edit" in model.tools[1] and "document_edit" not in model.tools[2]
        assert not any("citation_workflow" in names for names in model.tools)

        await _send(service, "@grill 檢查", context, skillReferences=resolve_skill_references("@grill 檢查", catalog))
        assert "document_edit" not in model.tools[-1]

    asyncio.run(run())


def test_the_skill_keeps_its_guidance_when_the_system_prompt_does_not_carry_it(tmp_path):
    block = load_skill_runtime(
        SKILL, config=AgentConfig(persist_dir=str(tmp_path)), all_tools=["read_file"],
    ).context_block()
    assert GUIDANCE in without_repeated_guidance(block, "A custom system prompt.")
    assert GUIDANCE not in without_repeated_guidance(block, SYSTEM_PROMPT)
    assert without_repeated_guidance("[Active skill]\nother", SYSTEM_PROMPT) == "[Active skill]\nother"


def test_extended_proposers_do_not_repeat_the_guidance(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("agent.tools.inventory.create_rag_tools", lambda _config: [])
    session = ChatSession(AgentConfig(persist_dir=str(tmp_path)))
    session.active_skill_runtime = load_skill_runtime(SKILL, config=session.config, all_tools=["read_file"])
    messages = session._fusion._proposer_prompt_history("[Tool availability]")
    assert _sent(messages).count(GUIDANCE) == 1 and "[Active skill]" in _sent(messages)
