"""The research-writting skill and the writing rules every turn carries."""

from __future__ import annotations

import asyncio
import re

import pytest

from agent.config import AgentConfig
from agent.session import SYSTEM_PROMPT, ChatSession
from agent.skills import DEFAULT_SKILLS_DIR, discover_skills
from agent.skills.runtime import load_skill_runtime, resolve_skill_references

SKILL = "research-writting"
OLD_SKILLS = ("academic-paper-writing", "writing-genres")
ROOT = DEFAULT_SKILLS_DIR / SKILL


def _bundle_text() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(ROOT.rglob("*.md")))


def test_one_writing_skill_replaces_the_two_old_ones(tmp_path):
    catalog = discover_skills(AgentConfig(persist_dir=str(tmp_path)))
    names = [skill.name for skill in catalog]
    assert names.count(SKILL) == 1 and not set(OLD_SKILLS) & set(names)
    assert [skill.path for skill in catalog if skill.name == SKILL] == [ROOT / "SKILL.md"]
    assert not any((DEFAULT_SKILLS_DIR / name).exists() for name in OLD_SKILLS)
    assert resolve_skill_references("😀用 @research-writting 寫投影片", catalog) == [
        {"name": SKILL, "startUtf16": 4, "endUtf16": 22},
    ]
    assert not any(name in _bundle_text() for name in OLD_SKILLS)


def test_writing_skill_is_self_contained_and_its_topic_files_resolve(tmp_path):
    runtime = load_skill_runtime(SKILL, config=AgentConfig(persist_dir=str(tmp_path)), all_tools=["read_file"])
    # Topic files are opened on demand; ordinary work needs only the main text.
    assert runtime.pinned_references == {}
    linked = set(re.findall(r"`(references/[a-z-]+\.md)`", runtime.instructions))
    assert linked == {f"references/{path.name}" for path in (ROOT / "references").iterdir()}
    for path in linked:
        assert runtime.read_skill_resource(path).startswith("# ")
    for kind in ("論文", "計劃書", "Abstract", "教材", "筆記", "Poster", "投影片"):
        assert kind in runtime.instructions
    for marker in ("[TODO: …]", "[CITE: …]", "[FIGURE: …]", "[@key]", "\\cite{key}"):
        assert marker in runtime.instructions


@pytest.mark.parametrize("old_rule", [
    r"ask one short question before writing", r"ask when unknown", r"ask only the smallest set",
    r"ask for sources", r"ask for it or", r"ask for the missing", r"[Ss]tate the count",
    r"noclobber", r"with bash", r"\bbash\b", r"short note on what changed",
])
def test_writing_skill_drops_the_old_question_count_and_shell_rules(old_rule):
    assert re.search(old_rule, _bundle_text()) is None


RULES_HEADING = "Writing rules (every turn):"


def test_system_prompt_carries_the_writing_rules_before_the_language_policy():
    section = SYSTEM_PROMPT.split(RULES_HEADING, 1)[1].split("Language policy:", 1)[0]
    for rule in ("[TODO: …]", "[CITE: …]", "[FIGURE: …]",
                 "`.md`, `.markdown` and `.tex`", "`@grill`", "separate steps"):
        assert rule in section
    assert not any(name in SYSTEM_PROMPT for name in (SKILL, *OLD_SKILLS))  # No turn recommends a writing skill.
    assert SYSTEM_PROMPT.index(RULES_HEADING) < SYSTEM_PROMPT.index("Language policy:")
    assert "ALWAYS use Traditional Chinese" in SYSTEM_PROMPT  # The language policy is unchanged.


def test_cli_and_desktop_sessions_send_the_writing_rules_every_turn(tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage, SystemMessage

    from desktop_support import _open_test_project, _service, submission

    class Model:
        def __init__(self):
            self.calls = []

        def bind_tools(self, tools):
            return self

        async def ainvoke(self, messages):
            self.calls.append(messages)
            return AIMessage(content="好")

    model = Model()
    monkeypatch.setattr("agent.graph.get_chat_model", lambda _config: model)
    monkeypatch.setattr("agent.tools.inventory.create_rag_tools", lambda _config: [])
    monkeypatch.setattr("agent.session.find_app_root", lambda: tmp_path)

    # CLI: the default ChatSession system prompt.
    cli = ChatSession(AgentConfig(persist_dir=str(tmp_path / "cli")))
    for text in ("第一回合", "第二回合"):
        asyncio.run(cli.turn(text))
    for call in model.calls:
        assert RULES_HEADING in call[0].content and isinstance(call[0], SystemMessage)

    # Desktop: the project system prompt keeps the rules ahead of RESEARCH.md rules.
    model.calls.clear()

    async def factory(config, *, load_mcp, **kwargs):
        return ChatSession(config, **kwargs)

    async def desktop():
        service = _service(tmp_path / "desk", session_factory=factory)
        project = tmp_path / "project"
        (project / "RESEARCH.md").parent.mkdir(parents=True, exist_ok=True)
        await _open_test_project(service, project)
        await service.dispatch("session.create", {"loadMcp": False})
        for text in ("第一回合", "第二回合"):
            await service.dispatch("session.turn", submission(service, {"text": text, "turnId": __import__("uuid").uuid4().hex, "retry": False}))

    asyncio.run(desktop())
    assert len(model.calls) == 2
    for call in model.calls:
        system = call[0].content
        assert RULES_HEADING in system
        assert system.index(RULES_HEADING) < system.index("### RESEARCH.md rules")


def test_old_conversations_keep_their_text_and_old_skill_retries_say_it_is_gone(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    import json
    import uuid

    from agent.desktop.service import DesktopServiceError
    from agent.turns.results import TurnOutcome
    from desktop_support import _open_test_project, _service, submission

    async def run():
        calls = []

        async def factory(config, *, load_mcp, **kwargs):
            return ChatSession(config, **kwargs)

        service = _service(tmp_path / "desk", session_factory=factory)
        await _open_test_project(service, tmp_path / "project")
        await service.dispatch("session.create", {"loadMcp": False})
        session = service.session

        async def fail(_text):
            calls.append(_text)
            raise RuntimeError("offline")

        session._run_turn = fail
        text = "請用 @citation 潤飾😀"
        params = {"text": text, "turnId": uuid.uuid4().hex, "retry": False,
                  "skillReferences": resolve_skill_references(text, session.loaded_skills)}
        with pytest.raises(DesktopServiceError):
            await service.dispatch("session.turn", submission(service, params))
        # The same record as an older version saved it, with the retired skill name.
        path = session.conversation_repository.path_for(session.session_id)
        old = json.loads(path.read_text(encoding="utf-8").replace("@citation", "@academic-paper-writing"))
        old_references = [{"name": "academic-paper-writing", "startUtf16": 3, "endUtf16": 26}]
        old["turns"][0]["submittedContext"]["skillReferences"] = old_references
        path.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        saved = path.read_bytes()
        old_text = text.replace("@citation", "@academic-paper-writing")

        async def answer(_text):
            calls.append(_text)
            return TurnOutcome(text="must not run")

        session._run_turn = answer
        with pytest.raises(DesktopServiceError, match="unavailable or was removed: academic-paper-writing"):
            await service.dispatch("session.turn", submission(service, {
                **params, "text": old_text, "retry": True,
                "skillReferences": old_references,
            }))
        with pytest.raises(DesktopServiceError, match="Unknown slash command: /writing-genres"):
            await service.dispatch("session.turn", submission(service, {
                "text": "/writing-genres 寫摘要", "turnId": uuid.uuid4().hex, "retry": False,
            }))
        assert len(calls) == 1 and path.read_bytes() == saved
        assert session.reload_and_recover().document.turns[0].display_input == old_text

    asyncio.run(run())
