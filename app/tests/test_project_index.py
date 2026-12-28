"""/index in the desktop app and the terminal, and what the model sees before and after."""

import asyncio
import json
import sys
import uuid
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from agent import project_index
from agent.cli.slash_commands import SlashCommandContext, SlashCommandError, build_default_registry, execute_slash_command, parse_slash_command
from agent.config import AgentConfig
from agent.desktop.errors import DesktopServiceError
from agent.session import ChatSession
from agent.tools.inventory import INDEX_TOOL_NAMES
from rag import has_index, search
from desktop_support import submission
from tests.test_desktop_service import _canonical_session_factory, _open_test_project, _service, _turn_params
from tests.test_project_permissions import _ApprovalSink

pytestmark = pytest.mark.usefixtures("offline_embeddings")


@pytest.fixture
def summaries(monkeypatch):
    """Stand in for the paid folder-summary model."""
    seen = SimpleNamespace(prompts=[], configs=[], error=None)

    class Model:
        async def ainvoke(self, messages):
            return self.invoke(messages)

        def invoke(self, messages):
            seen.prompts.append(messages[0].content)
            if seen.error is not None:
                raise seen.error
            return AIMessage(content=json.dumps({"tags": ["notes"], "summary": "Fixture notes."}))

    def model(config):
        seen.configs.append(config)
        return Model()

    monkeypatch.setattr(project_index, "get_chat_model", model)
    return seen


async def _opened(monkeypatch, tmp_path, files):
    root = tmp_path / "research"
    history = root / "history"
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    factory, sessions = _canonical_session_factory(monkeypatch)
    service = _service(tmp_path, session_factory=factory)
    await _open_test_project(service, root, history_directory=str(history))
    await service.dispatch("session.create", {"loadMcp": False})
    return root, service, sessions


async def _index(service, *, approve=True, **turn):
    sink = _ApprovalSink(service, approve=approve)
    try:
        return await service.dispatch("session.turn", submission(service, _turn_params("/index", **turn)), event_sink=sink), sink
    finally:
        await asyncio.gather(*sink.tasks)


def test_index_asks_once_and_makes_the_tools_appear_in_the_same_session(monkeypatch, tmp_path, summaries):
    async def run():
        root, service, sessions = await _opened(monkeypatch, tmp_path, {
            "notes/a.md": "greenhouse irrigation", ".env": "PRIVATE=1",
        })
        (root / "history" / "old.md").write_text("an old conversation", encoding="utf-8")
        session = sessions[-1]
        assert not set(INDEX_TOOL_NAMES) & set(session.tool_access_resolution().effective_tools)
        assert not any("rag_" in str(message.content) for message in session.base_prompt_history())

        result, sink = await _index(service)

        assert "Index updated: 2 file(s)" in result["text"] and result["responseKind"] == "command"
        [approval] = sink.approvals
        parameters = json.loads(approval["parametersSummary"])
        assert approval["operation"] == "knowledge.index" and approval["targetPath"] == str(root)
        assert parameters["add"] == ["RESEARCH.md", "notes/a.md"]
        assert parameters["foldersToSummarize"] == ["(project root)", "notes"]
        assert "paid" in parameters["sentToModel"]
        # Neither credentials nor saved conversations were sent or indexed.
        assert len(summaries.prompts) == 2 and not any(".env" in text or "history" in text for text in summaries.prompts)
        assert summaries.configs[0].llm_request_timeout_ms == 120_000
        assert {hit.pid for hit in search("anything", config=session.config)} == {"RESEARCH.md", "notes/a.md"}
        assert session.config.persist_dir == str(root / "history" / "index")

        assert set(INDEX_TOOL_NAMES) <= set(session.tool_access_resolution().effective_tools)
        assert any("[Project index]" in str(message.content) for message in session.base_prompt_history())

        again, sink = await _index(service)
        assert "up to date" in again["text"] and sink.approvals == []
    asyncio.run(run())


def test_a_refused_index_changes_nothing_and_bypass_does_not_ask(monkeypatch, tmp_path, summaries):
    async def run():
        _root, service, sessions = await _opened(monkeypatch, tmp_path, {"a.md": "text"})
        with pytest.raises(DesktopServiceError) as refused:
            await _index(service, approve=False)
        assert refused.value.code == "APPROVAL_DENIED"
        assert summaries.prompts == [] and not has_index(sessions[-1].config)
        await service.dispatch("session.set_permission", {"permissionMode": "bypass"})
        _result, sink = await _index(service)
        assert sink.approvals == [] and has_index(sessions[-1].config)
    asyncio.run(run())


@pytest.mark.parametrize("error,code", [
    (RuntimeError("embedding model not found; pull it first"), "OLLAMA_MODEL_MISSING"),
    (ConnectionError("Failed to connect to Ollama"), "OLLAMA_UNREACHABLE"),
    (RuntimeError("private detail"), "RAG_WRITE_FAILED"),
])
def test_a_failed_index_is_reported_and_the_same_turn_can_be_retried(
    monkeypatch, tmp_path, summaries, error, code,
):
    async def run():
        _root, service, sessions = await _opened(monkeypatch, tmp_path, {"a.md": "text"})
        summaries.error, turn_id = error, uuid.uuid4().hex
        with pytest.raises(DesktopServiceError) as failed:
            await _index(service, turn_id=turn_id)
        assert failed.value.code == code and failed.value.retryable
        assert "private detail" not in str(failed.value)
        # The same turn id is not run again unless the user asks for a retry.
        with pytest.raises(DesktopServiceError):
            await _index(service, turn_id=turn_id)
        assert len(summaries.prompts) == 1
        summaries.error = None
        result, _sink = await _index(service, turn_id=turn_id, retry=True)
        assert result["state"] == "completed" and has_index(sessions[-1].config)
        turns = service._conversation_repository.load(sessions[-1].session_id).document.turns
        assert [(turn.kind, turn.state, turn.context_eligible) for turn in turns] == [("display-only", "completed", False)]
    asyncio.run(run())


def test_index_takes_no_arguments(monkeypatch, tmp_path):
    async def run():
        _root, service, _sessions = await _opened(monkeypatch, tmp_path, {"a.md": "text"})
        with pytest.raises(DesktopServiceError, match="takes no arguments"):
            await service.dispatch("session.turn", submission(service, _turn_params("/index notes")))
    asyncio.run(run())


def test_a_failed_index_does_not_end_the_terminal_chat(monkeypatch, tmp_path):
    (tmp_path / "a.md").write_text("text", encoding="utf-8")
    config = AgentConfig(state_dir=str(tmp_path / "state"), project_dir=str(tmp_path))
    config.persist_dir = project_index.cli_index_directory(config.state_dir, tmp_path)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("Ollama is not running")

    monkeypatch.setattr("agent.cli.slash_commands.apply_project_index", refuse)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    context = SlashCommandContext(session=SimpleNamespace(config=config), registry=build_default_registry())
    with pytest.raises(SlashCommandError, match="Ollama is not running. Run /index again"):
        asyncio.run(execute_slash_command(parse_slash_command("/index"), context))


def test_the_terminal_shows_the_plan_and_keeps_folders_apart(monkeypatch, tmp_path, summaries, capsys):
    configs = []
    for name in ("one", "two"):
        root = tmp_path / name
        root.mkdir()
        (root / "same.md").write_text(f"text of {name}", encoding="utf-8")
        config = AgentConfig(state_dir=str(tmp_path / "state"), project_dir=str(root))
        config.persist_dir = project_index.cli_index_directory(config.state_dir, root)
        configs.append(config)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))

    def index(config, answer):
        monkeypatch.setattr("builtins.input", lambda _prompt: answer)
        context = SlashCommandContext(session=SimpleNamespace(config=config), registry=build_default_registry())
        return asyncio.run(execute_slash_command(parse_slash_command("/index"), context)).message

    assert index(configs[0], "") == "Nothing was indexed." and summaries.prompts == []
    assert "same.md" in capsys.readouterr().out
    for config in configs:
        assert "Index updated" in index(config, "y")
    assert [hit.text for config in configs for hit in search("text", config=config)] == ["text of one", "text of two"]
