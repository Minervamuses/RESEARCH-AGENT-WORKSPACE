"""Focused application-service tests for the Python desktop bridge."""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from agent.config import AgentConfig
from agent.cli.slash_commands import (
    SlashCommand,
    SlashCommandRegistry,
    SlashCommandResult,
)
from agent.conversations import ConversationRepository
from agent.desktop.project import initialize_project, open_project_history
from agent.desktop.protocol import success_result
from agent.desktop.service import DesktopService, DesktopServiceError
from agent.extensions.manager import ManagementError
from agent.session import ChatSession
from agent.skills import SkillMetadata
from agent.turns.results import TurnOutcome
from desktop_support import _FakeExtensionManager, _FakeSession, _SessionFactory, _dispatch_approved, _open_test_project, _service, _turn_params


class _CorrelatedEventSink:
    def __init__(self, request_id: str) -> None:
        self.request_id = request_id
        self.events: list[tuple[str, dict]] = []
        self.approval_ready = asyncio.Event()

    def __call__(self, event: str, data: dict) -> None:
        self.events.append((event, data))
        if event == "approval.required":
            self.approval_ready.set()


class _DesktopBashSession(_FakeSession):
    def __init__(
        self,
        config: AgentConfig,
        progress_cb,
        approval_handler,
        command_runner,
    ) -> None:
        super().__init__(config, progress_cb)
        from agent.tools.bash import create_bash_tool

        self._bash = create_bash_tool(
            config,
            approval_handler=approval_handler,
            command_runner=command_runner,
        )

    async def turn_outcome(
        self,
        text: str,
        *,
        display_input: str | None = None,
        turn_id: str | None = None,
        skill_name: str | None = None,
        retry: bool = False,
        options=None,
    ) -> TurnOutcome:
        del display_input, skill_name, retry, options
        assert turn_id is not None
        command, description = {
            "bash": ("printf fixture", "Return deterministic fixture output."),
            "bash-secret": (
                "curl -H 'Authorization: Bearer exposed-value' https://example.test",
                "Send a secret-like header.",
            ),
            "bash-secret-flag": (
                "fixture-client --api-key exposed-value",
                "Exercise a separated sensitive flag.",
            ),
            "bash-oversize": ("x" * 65_537, "Oversized command."),
        }[text]
        call_id = f"call-{text}"
        if self.progress_cb is not None:
            self.progress_cb(
                "tools",
                [AIMessage(
                    content="",
                    tool_calls=[{
                        "name": "bash",
                        "args": {
                            "command": command,
                            "description": description,
                            "timeout_sec": 5,
                        },
                        "id": call_id,
                        "type": "tool_call",
                    }],
                )],
            )
        raw = await asyncio.to_thread(
            self._bash.invoke,
            {
                "command": command,
                "description": description,
                "timeout_sec": 5,
            },
        )
        if self.progress_cb is not None:
            self.progress_cb(
                "tools",
                [ToolMessage(
                    content=raw,
                    tool_call_id=call_id,
                    name="bash",
                    status="success",
                )],
            )
        self._turn_number += 1
        return TurnOutcome(
            text=raw,
            turn_id=turn_id,
            turn_number=self._turn_number,
            state="completed",
            accepted=True,
            persisted=True,
        )


class _DesktopBashFactory:
    def __init__(self) -> None:
        self.created: _DesktopBashSession | None = None

    async def __call__(
        self,
        config: AgentConfig,
        *,
        load_mcp: bool,
        progress_cb,
        bash_approval_handler,
        bash_command_runner,
        conversation_repository,
        project_id,
        **_kwargs,
    ) -> _DesktopBashSession:
        del load_mcp, conversation_repository, project_id
        self.created = _DesktopBashSession(
            config,
            progress_cb,
            bash_approval_handler,
            bash_command_runner,
        )
        return self.created


def _canonical_session_factory(monkeypatch):
    monkeypatch.setattr(
        "agent.session.build_graph",
        lambda _config, extra_tools=None, **kwargs: object(),
    )
    sessions: list[ChatSession] = []

    async def factory(
        config,
        *,
        load_mcp,
        progress_cb,
        conversation_repository,
        project_id,
        session_id=None,
        **_kwargs,
    ):
        del load_mcp
        session = ChatSession(
            config,
            progress_cb=progress_cb,
            loaded_skills=[],
            conversation_repository=conversation_repository,
            project_id=project_id,
            session_id=session_id,
        )
        sessions.append(session)
        return session

    return factory, sessions


def test_diagnostics_stays_available_without_provider_keys(tmp_path: Path) -> None:
    service = _service(tmp_path)

    diagnostics = asyncio.run(service.dispatch("runtime.diagnostics", {}))

    assert diagnostics["backendState"] == "ready"
    assert diagnostics["model"] == "gemini:gemini-4-neon"
    assert diagnostics["modelKeyConfigured"] is False
    assert diagnostics["openRouterConfigured"] is False
    assert diagnostics["openAlexConfigured"] is False
    assert "ollamaReachable" not in diagnostics
    assert "ollamaModelAvailable" not in diagnostics
    assert diagnostics["originalWorkingDirectory"] == str(tmp_path)
    success_result(
        "00000000-0000-4000-8000-000000000101",
        "runtime.diagnostics",
        diagnostics,
    )


@pytest.mark.parametrize(
    ("params", "expected_load_mcp"),
    [({}, True), ({"loadMcp": False}, False)],
)
def test_session_create_defaults_mcp_on_and_preserves_explicit_opt_out(
    tmp_path: Path,
    params: dict[str, object],
    expected_load_mcp: bool,
) -> None:
    factory = _SessionFactory()
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))

    asyncio.run(service.dispatch("session.create", params))

    assert factory.calls[-1][1] is expected_load_mcp


def test_session_create_failure_keeps_backend_retryable(tmp_path: Path) -> None:
    factory = _SessionFactory()
    factory.fail_once = True
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))

    with pytest.raises(DesktopServiceError) as raised:
        asyncio.run(
            service.dispatch(
                "session.create",
                {"loadMcp": False, "graphRecursionLimit": 72},
            )
        )

    assert raised.value.code == "OPENROUTER_NOT_CONFIGURED"
    assert service.session is None
    snapshot = asyncio.run(
        service.dispatch(
            "session.create",
            {"loadMcp": False, "graphRecursionLimit": 72},
        )
    )
    assert factory.calls[-1][0].graph_recursion_limit == 72
    assert factory.calls[-1][1] is False
    assert snapshot["loadedSkills"] == ["research"]
    assert "activeSkill" not in snapshot
    assert "taskMode" not in snapshot
    success_result(
        "00000000-0000-4000-8000-000000000102",
        "session.create",
        snapshot,
    )


def test_session_catalog_projects_only_dispatchable_canonical_commands(tmp_path: Path) -> None:
    factory = _SessionFactory()
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))
    created = asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    assert created["slashCommands"][-1] == {
        "name": "research", "description": "Research local material.",
    }
    session = factory.created
    session.loaded_skills = [
        SkillMetadata(name, "中文" * 1000, Path(__file__))
        for name in ["writer", "_prompt-master", "duplicate", "duplicate",
                     "status", "exit", "skill", "Bad_Name", "citation"]
    ]
    catalog = service._session_snapshot(session)["slashCommands"]
    assert [item["name"] for item in catalog] == [
        "help", "status", "extension-management", "init", "ingest", "sync",
        "prune", "writer",
    ]
    assert len(catalog[-1]["description"].encode("utf-8")) <= 1024
    assert all(set(item) == {"name", "description"} for item in catalog)


def test_desktop_help_lists_exactly_the_composer_commands(tmp_path: Path) -> None:
    factory = _SessionFactory()
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))
    created = asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    result = asyncio.run(service.dispatch("session.turn", _turn_params("/help")))
    listed = [line.split(" - ")[0] for line in result["text"].splitlines() if line.startswith("/")]
    assert listed == [f"/{item['name']}" for item in created["slashCommands"]]
    assert "/quit" not in listed and "/clear" not in listed


def test_session_catalog_fails_explicitly_instead_of_truncating(tmp_path: Path) -> None:
    factory = _SessionFactory()
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    session = factory.created
    session.loaded_skills = [
        SkillMetadata(f"skill-{index}", "Description", Path(__file__))
        for index in range(505)
    ]
    assert len(service._session_snapshot(session)["slashCommands"]) == 512
    session.loaded_skills.append(SkillMetadata("overflow", "Description", Path(__file__)))
    with pytest.raises(DesktopServiceError, match="catalog exceeds"):
        service._session_snapshot(session)


def test_session_create_is_single_flight_and_blocks_shutdown(tmp_path: Path) -> None:
    async def run() -> None:
        create_started = asyncio.Event()
        create_release = asyncio.Event()
        calls = 0

        async def factory(
            config,
            *,
            load_mcp,
            progress_cb,
            conversation_repository,
            project_id,
            **_kwargs,
        ):
            del load_mcp, conversation_repository, project_id
            nonlocal calls
            calls += 1
            create_started.set()
            await create_release.wait()
            session = _FakeSession(config, progress_cb)
            session.session_id = f"session-{calls}"
            return session

        service = _service(tmp_path, session_factory=factory)
        await _open_test_project(service, tmp_path)
        first = asyncio.create_task(
            service.dispatch("session.create", {"loadMcp": False})
        )
        await create_started.wait()

        with pytest.raises(DesktopServiceError) as second:
            await service.dispatch("session.create", {"loadMcp": False})
        with pytest.raises(DesktopServiceError) as shutdown:
            await service.dispatch("runtime.shutdown", {})

        assert second.value.code == "SESSION_NOT_READY"
        assert shutdown.value.code == "SESSION_NOT_READY"
        assert service.lifecycle == "ready"
        assert calls == 1
        create_release.set()
        snapshot = await first
        assert snapshot["sessionId"] == "session-1"
        assert service.session is not None

    asyncio.run(run())


def test_composer_keeps_normal_text_and_runs_status_without_model(
    tmp_path: Path,
) -> None:
    factory = _SessionFactory()
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    session = factory.created
    assert session is not None

    raw_text = "  keep this spacing exactly  "
    answer = asyncio.run(service.dispatch("session.turn", _turn_params(raw_text)))
    assert session.turn_inputs == [raw_text]
    assert answer["responseKind"] == "answer"

    status = asyncio.run(
        service.dispatch("session.turn", _turn_params("/status"))
    )
    assert session.turn_inputs == [raw_text]
    assert status["responseKind"] == "command"
    assert "Session status:" in status["text"]


def test_composer_first_attempt_is_not_an_implicit_retry(tmp_path: Path) -> None:
    factory = _SessionFactory()
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))

    first_id = uuid.uuid4().hex
    retry_id = uuid.uuid4().hex
    asyncio.run(service.dispatch(
        "session.turn",
        _turn_params("first attempt", turn_id=first_id),
    ))
    asyncio.run(service.dispatch(
        "session.turn",
        _turn_params("explicit attempt", turn_id=retry_id, retry=True),
    ))

    assert factory.created is not None
    assert factory.created.turn_calls == [
        {
            "semanticInput": "first attempt",
            "displayInput": "first attempt",
            "turnId": first_id,
            "skillName": None,
            "retry": False,
        },
        {
            "semanticInput": "explicit attempt",
            "displayInput": "explicit attempt",
            "turnId": retry_id,
            "skillName": None,
            "retry": True,
        },
    ]


def test_composer_help_is_durable_display_only_before_handler(
    monkeypatch,
    tmp_path: Path,
) -> None:
    repository = ConversationRepository(tmp_path / "history")
    factory, sessions = _canonical_session_factory(monkeypatch)
    observed = []

    async def help_handler(context, _parsed):
        snapshot = repository.load_optional(context.session.session_id)
        observed.append(
            None
            if snapshot is None
            else (
                snapshot.document.turns[-1].state,
                snapshot.document.turns[-1].kind,
                snapshot.document.turns[-1].display_input,
            )
        )
        return SlashCommandResult(message="canonical desktop help")

    registry = SlashCommandRegistry([
        SlashCommand(
            name="help",
            description="Show local help.",
            handler=help_handler,
        )
    ])
    service = _service(
        tmp_path,
        conversation_repository=repository,
        session_factory=factory,
        slash_registry=registry,
    )
    asyncio.run(_open_test_project(service, tmp_path, history_directory=str(repository.root.parent)))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    turn_id = uuid.uuid4().hex

    result = asyncio.run(service.dispatch(
        "session.turn",
        _turn_params("/help", turn_id=turn_id),
    ))

    assert len(sessions) == 1
    snapshot = repository.load(sessions[0].session_id)
    turn = snapshot.document.turns[0]
    assert observed == [("pending", "display-only", "/help")]
    assert turn.turn_id == turn_id
    assert turn.state == "completed"
    assert turn.kind == "display-only"
    assert turn.semantic_input is None
    assert turn.context_eligible is False
    assert turn.thinking_mode is None
    assert turn.assistant_output == "canonical desktop help"
    assert repository.latest_context(snapshot) == ()
    assert result["turnId"] == turn_id
    assert result["turnNumber"] == 1
    assert result["state"] == "completed"
    assert result["accepted"] is True
    assert result["persisted"] is True
    assert result["responseKind"] == "command"
    assert result["text"] == "canonical desktop help"


def test_composer_confirmed_prune_is_prompt_first_and_completed_duplicate_safe(
    monkeypatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    repository = ConversationRepository(tmp_path / "history")
    factory, sessions = _canonical_session_factory(monkeypatch)
    observed: list[tuple[str, str, str, str]] = []
    prune_calls = 0

    async def forbidden(*_args):
        raise AssertionError("unrelated knowledge operation")

    async def diff_folder(_target, _config):
        session_id = sessions[-1].session_id
        turn = repository.load(session_id).document.turns[-1]
        observed.append(("diff", turn.turn_id, turn.state, turn.kind))
        return {
            "missing_from_store": [],
            "missing_from_disk": ["gone.md"],
        }

    async def prune_folder(_target, _config):
        nonlocal prune_calls
        prune_calls += 1
        session_id = sessions[-1].session_id
        turn = repository.load(session_id).document.turns[-1]
        observed.append(("prune", turn.turn_id, turn.state, turn.kind))
        return ["gone-pid"]

    service = _service(
        tmp_path,
        conversation_repository=repository,
        session_factory=factory,
        knowledge_operations=SimpleNamespace(
            init_workspace=forbidden,
            ingest_file=forbidden,
            ingest_folder=forbidden,
            diff_folder=diff_folder,
            prune_folder=prune_folder,
        ),
    )
    asyncio.run(_open_test_project(service, tmp_path, history_directory=str(repository.root.parent)))
    asyncio.run(_dispatch_approved(service, "session.create", {"loadMcp": False}))
    preview_id = uuid.uuid4().hex
    apply_id = uuid.uuid4().hex

    asyncio.run(_dispatch_approved(service,
        "session.turn",
        _turn_params(f"/prune {source}", turn_id=preview_id),
    ))
    applied = asyncio.run(_dispatch_approved(service,
        "session.turn",
        _turn_params(f"/prune {source} --yes", turn_id=apply_id),
    ))
    duplicate = asyncio.run(_dispatch_approved(service,
        "session.turn",
        _turn_params(f"/prune {source} --yes", turn_id=apply_id),
    ))

    snapshot = repository.load(sessions[-1].session_id)
    assert [(turn.turn_id, turn.kind, turn.state) for turn in snapshot.document.turns] == [
        (preview_id, "display-only", "completed"),
        (apply_id, "display-only", "completed"),
    ]
    assert all(turn.semantic_input is None for turn in snapshot.document.turns)
    assert all(not turn.context_eligible for turn in snapshot.document.turns)
    assert repository.latest_context(snapshot) == ()
    assert observed == [
        ("diff", preview_id, "pending", "display-only"),
        ("diff", apply_id, "pending", "display-only"),
        ("prune", apply_id, "pending", "display-only"),
    ]
    assert prune_calls == 1
    assert duplicate["turnId"] == applied["turnId"] == apply_id
    assert duplicate["turnNumber"] == applied["turnNumber"] == 2
    assert duplicate["text"] == applied["text"]
    assert duplicate["state"] == applied["state"] == "completed"


@pytest.mark.parametrize(
    ("failure_type", "expected_state"),
    [
        pytest.param(RuntimeError, "failed", id="failed"),
        pytest.param(asyncio.CancelledError, "interrupted", id="interrupted"),
    ],
)
def test_composer_terminal_prune_restarts_without_replay_and_retries_same_id_only(
    monkeypatch,
    tmp_path: Path,
    failure_type,
    expected_state: str,
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    config = AgentConfig(
        persist_dir=str(tmp_path / "store"),
        extension_dropin_dir=str(tmp_path / "dropin"),
        extension_state_dir=str(tmp_path / "state"),
    )
    repository = ConversationRepository(tmp_path / "history")
    factory, sessions = _canonical_session_factory(monkeypatch)
    prune_calls = 0

    async def forbidden(*_args):
        raise AssertionError("unrelated knowledge operation")

    async def diff_folder(_target, _config):
        return {
            "missing_from_store": [],
            "missing_from_disk": ["gone.md"],
        }

    async def prune_folder(_target, _config):
        nonlocal prune_calls
        prune_calls += 1
        if prune_calls == 1:
            raise failure_type("fixture command stopped")
        return ["gone-pid"]

    operations = SimpleNamespace(
        init_workspace=forbidden,
        ingest_file=forbidden,
        ingest_folder=forbidden,
        diff_folder=diff_folder,
        prune_folder=prune_folder,
    )
    service = _service(
        tmp_path,
        config=config,
        conversation_repository=repository,
        session_factory=factory,
        knowledge_operations=operations,
    )
    asyncio.run(_open_test_project(service, tmp_path, history_directory=str(repository.root.parent)))
    asyncio.run(_dispatch_approved(service, "session.create", {"loadMcp": False}))
    session_id = sessions[-1].session_id
    apply_id = uuid.uuid4().hex
    asyncio.run(_dispatch_approved(service,
        "session.turn",
        _turn_params(f"/prune {source}", turn_id=uuid.uuid4().hex),
    ))

    with pytest.raises(DesktopServiceError):
        asyncio.run(_dispatch_approved(service,
            "session.turn",
            _turn_params(f"/prune {source} --yes", turn_id=apply_id),
        ))

    failed = repository.load(session_id).document.turns[-1]
    assert failed.turn_id == apply_id
    assert failed.state == expected_state
    assert failed.assistant_output is None
    assert failed.failure is not None
    assert failed.failure.retryable is True
    assert prune_calls == 1

    restarted = _service(
        tmp_path,
        config=config,
        conversation_repository=repository,
        session_factory=factory,
        knowledge_operations=operations,
    )
    asyncio.run(_open_test_project(restarted, tmp_path, history_directory=str(repository.root.parent)))
    asyncio.run(_dispatch_approved(restarted,
        "session.select",
        {"projectId": service._selected_project_id, "sessionId": session_id},
    ))
    assert prune_calls == 1

    asyncio.run(_dispatch_approved(restarted,
        "session.turn",
        _turn_params(f"/prune {source}", turn_id=uuid.uuid4().hex),
    ))
    with pytest.raises(DesktopServiceError):
        asyncio.run(_dispatch_approved(restarted,
            "session.turn",
            _turn_params(f"/prune {source} --yes", turn_id=apply_id),
        ))
    assert prune_calls == 1

    retried = asyncio.run(_dispatch_approved(restarted,
        "session.turn",
        _turn_params(
            f"/prune {source} --yes",
            turn_id=apply_id,
            retry=True,
        ),
    ))

    snapshot = repository.load(session_id)
    matching = [
        turn for turn in snapshot.document.turns if turn.turn_id == apply_id
    ]
    assert prune_calls == 2
    assert len(matching) == 1
    assert matching[0].state == "completed"
    assert matching[0].turn_number == failed.turn_number
    assert retried["turnId"] == apply_id
    assert retried["turnNumber"] == failed.turn_number
    assert retried["state"] == "completed"


def test_composer_routes_dynamic_skill_once_as_answer(tmp_path: Path) -> None:
    factory = _SessionFactory()
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    session = factory.created
    assert session is not None

    raw_text = '/research draft  "quoted"   text'
    skill_answer = asyncio.run(
        service.dispatch("session.turn", _turn_params(raw_text))
    )
    ordinary_answer = asyncio.run(
        service.dispatch("session.turn", _turn_params("ordinary follow-up"))
    )

    assert skill_answer["responseKind"] == "answer"
    assert ordinary_answer["responseKind"] == "answer"
    assert session.skill_turn_inputs == [
        ('draft  "quoted"   text', "research"),
        ("ordinary follow-up", None),
    ]


@pytest.mark.parametrize("unavailable_kind", ["loader", "applied"])
def test_composer_citation_uses_shared_command_and_available_catalog(monkeypatch, tmp_path, unavailable_kind):
    from agent.cli.slash_commands import (
        SlashCommandContext, build_default_registry, execute_slash_command, parse_slash_command,
    )
    from test_citation_e2e import _SearchSaveModel, _fixture_services, _rag_search
    from tests.citation_fixtures import RoutingFetcher
    from skills.citation.service import CitationService

    save_calls = []
    original_save = CitationService.save

    async def counted_save(self, *args, **kwargs):
        save_calls.append(args)
        return await original_save(self, *args, **kwargs)

    monkeypatch.setattr(CitationService, "save", counted_save)
    model = _SearchSaveModel()
    monkeypatch.setattr("agent.graph.get_chat_model", lambda _config: model)
    monkeypatch.setattr("agent.tools.inventory.create_rag_tools", lambda _config: [_rag_search])
    fetcher = RoutingFetcher()
    services = _fixture_services(monkeypatch, tmp_path, fetcher=fetcher)
    applied_skills = None

    async def factory(config, *, load_mcp, **kwargs):
        assert load_mcp is False
        return ChatSession(config, loaded_skills=applied_skills, **kwargs)

    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))
    if unavailable_kind == "applied":
        import shutil
        from agent.extensions.startup import load_extension_startup
        from test_extension_skill_startup import _apply_skill

        service.config.skills_dir = str(tmp_path / "empty-skills")
        target = Path(service.config.extension_dropin_dir) / "skill/citation"
        shutil.copytree(Path(__file__).resolve().parents[1] / "skills/citation", target)
        _apply_skill(service.config, "citation")
        startup = load_extension_startup(service.config)
        assert startup.diagnostics == ()
        applied_skills = list(startup.skills)
    created = asyncio.run(_dispatch_approved(service, "session.create", {"loadMcp": False}))
    catalog = created["slashCommands"]
    assert len([command for command in catalog if command["name"] == "citation"]) == 1
    assert services == []
    session = service.session
    assert session.active_skill_runtime is None
    session.set_thinking_mode("extended")
    context = SlashCommandContext(session=session, registry=build_default_registry(session))
    for raw in ("/citation", "/citation   ", "/citation OFF", "/citation none", "/citation deactivate"):
        expected = asyncio.run(execute_slash_command(parse_slash_command(raw), context))
        with pytest.raises(DesktopServiceError) as caught:
            asyncio.run(_dispatch_approved(service, "session.turn", _turn_params(raw)))
        assert caught.value.code == "PROTOCOL_INVALID"
        assert str(caught.value) == expected.message
    assert model.invocations == []
    assert services == []
    assert session.thinking_mode == "extended"

    raw = "/CiTaTiOn off topic: 搜尋並保存 Paper A"
    params = _turn_params(raw)
    result = asyncio.run(_dispatch_approved(service, "session.turn", params))
    assert result["responseKind"] == "answer"
    assert "已保存並引用來源 [1]。" in result["text"]
    assert session.citation_policy.loaded_service is None and session.active_skill_runtime is None
    assert session.thinking_mode == "extended"
    assert service._session_snapshot(session)["thinkingMode"] == "extended"
    turn = session.conversation_repository.load(session.session_id).document.turns[-1]
    assert turn.display_input == raw
    assert turn.semantic_input == "off topic: 搜尋並保存 Paper A"
    assert turn.thinking_mode == "normal" and turn.assistant_output == result["text"]
    success_result("00000000-0000-4000-8000-000000000102", "session.turn", result)

    # Missing or invalid Citation stays absent from the executable catalog.
    def unavailable(_name):
        raise ValueError("fixture unavailable Citation")

    if unavailable_kind == "loader":
        monkeypatch.setattr(session, "skill_runtime_for", unavailable)
    else:
        installed = applied_skills[0].path.parent
        with (installed / "SKILL.md").open("a") as handle:
            handle.write("\nFixture integrity damage\n")
        with pytest.raises(ValueError, match="applied bundle changed"):
            session.skill_runtime_for("citation")
    assert "citation" not in [c["name"] for c in service._session_snapshot(session)["slashCommands"]]
    count = len(model.invocations)
    counts = (count, len(fetcher.calls), len(services), len(save_calls))
    assert count == 3 and len(services) == len(save_calls) == 1
    canonical = session.conversation_repository.path_for(session.session_id)
    paths = [canonical, *(path for path in (tmp_path / "cite").rglob("*") if path.is_file())]
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}
    # After catalog validation, a duplicate must never consult the loader again.
    loader = session.skill_runtime_for
    loads = []

    def observe_load(name):
        loads.append(name)
        return loader(name)

    monkeypatch.setattr(session, "skill_runtime_for", observe_load)
    for retry in (False, True):
        duplicate = asyncio.run(_dispatch_approved(service, "session.turn", {**params, "retry": retry}))
        assert duplicate["text"] == result["text"]
        assert duplicate["turnNumber"] == result["turnNumber"]
        assert duplicate["state"] == "completed"
        success_result("00000000-0000-4000-8000-000000000102", "session.turn", duplicate)
    assert loads == []
    assert (len(model.invocations), len(fetcher.calls), len(services), len(save_calls)) == counts
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths} == before
    with pytest.raises(DesktopServiceError) as caught:
        asyncio.run(_dispatch_approved(service, "session.turn", _turn_params("/citation save")))
    assert caught.value.code == "PROTOCOL_INVALID"
    assert len(model.invocations) == count


def test_composer_extension_status_and_preview_gate_are_typed_and_no_call(
    tmp_path: Path,
) -> None:
    manager = _FakeExtensionManager(tmp_path)
    factory = _SessionFactory()
    service = _service(
        tmp_path,
        session_factory=factory,
        extension_manager=manager,
    )
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))

    status = asyncio.run(service.dispatch(
        "session.turn",
        _turn_params("/extension-management status"),
    ))
    preview_gate = asyncio.run(service.dispatch(
        "session.turn",
        _turn_params("/extension-management"),
    ))
    dry_run_gate = asyncio.run(service.dispatch(
        "session.turn",
        _turn_params("/extension-management --dry-run"),
    ))

    assert status["responseKind"] == "command"
    assert status["extensionAction"] == "status"
    assert "running revision: 3" in status["text"]
    assert preview_gate["extensionAction"] == "preview"
    assert dry_run_gate["extensionAction"] == "preview"
    assert "may contact" in preview_gate["text"].casefold()
    assert manager.status_calls == 1
    assert manager.preview_calls == 0
    assert factory.created is not None
    assert factory.created.turn_inputs == []

    with pytest.raises(DesktopServiceError) as invalid:
        asyncio.run(service.dispatch(
            "session.turn",
            _turn_params("/extension-management apply"),
        ))
    assert invalid.value.code == "PROTOCOL_INVALID"
    assert manager.preview_calls == 0


def test_restart_lists_conversations_already_saved_in_project_history(
    tmp_path: Path,
) -> None:
    config = AgentConfig(
        persist_dir=str(tmp_path / "store"),
    )
    project = initialize_project(
        str(tmp_path), config.persist_dir,
        history_directory=str(tmp_path / "history"), expected_fingerprint=None,
    )
    repository = open_project_history(project["projectId"], project["historyDirectory"])
    conversation_ids = []
    for index in range(3):
        conversation_id = uuid.uuid4().hex
        conversation_ids.append(conversation_id)
        repository.create(
            conversation_id=conversation_id,
            project_id=project["projectId"],
            turn_id=uuid.uuid4().hex,
            kind="conversational",
            display_input=f"saved before restart {index}",
            semantic_input=f"saved before restart {index}",
            context_eligible=True,
            thinking_mode="normal",
            submitted_at=f"2026-09-04T00:00:0{index}Z",
        )
    factory = _SessionFactory()

    service = _service(
        tmp_path,
        config=config,
        conversation_repository=repository,
        session_factory=factory,
    )
    asyncio.run(_open_test_project(service, tmp_path, history_directory=str(repository.root.parent)))
    sessions = asyncio.run(service.dispatch(
        "session.list",
        {"projectId": service._selected_project_id, "offset": 0, "limit": 50},
    ))

    assert sessions["total"] == 3
    assert [item["sessionId"] for item in sessions["items"]] == conversation_ids
    assert [item["turnCount"] for item in sessions["items"]] == [1, 1, 1]
    assert sessions["items"][0]["title"] == "saved before restart 0"
    assert factory.calls == []


def test_session_list_scans_history_once_per_call(monkeypatch):
    import tempfile
    from support.fixture_session import FIXTURE_ROOT_PREFIX
    from test_desktop_fixture import _service as fixture_service

    with tempfile.TemporaryDirectory(prefix=FIXTURE_ROOT_PREFIX, dir="/tmp") as temporary_root:
        service = fixture_service(Path(temporary_root), open_project=True)
        repository = service._conversation_repository
        scan, load = ConversationRepository.scan, ConversationRepository.load
        counts = {"scan": 0, "load": 0}

        def count_scan(current):
            assert current.root == repository.root
            counts["scan"] += 1
            return scan(current)

        def count_load(current, conversation_id):
            counts["load"] += 1
            return load(current, conversation_id)

        monkeypatch.setattr(ConversationRepository, "scan", count_scan)
        monkeypatch.setattr(ConversationRepository, "load", count_load)

        async def refresh():
            return await service.dispatch(
                "session.list",
                {"projectId": service._selected_project_id, "offset": 0, "limit": 50},
            )

        # One scan per list call; the scan reads each of the two saved files once.
        before = asyncio.run(refresh())
        assert counts == {"scan": 1, "load": 2}
        counts.update(scan=0, load=0)
        after = asyncio.run(refresh())
        assert counts == {"scan": 1, "load": 2}
        assert after == before


def test_session_list_shows_json_created_after_project_open(
    tmp_path: Path,
) -> None:
    config = AgentConfig(
        persist_dir=str(tmp_path / "store"),
    )
    project = initialize_project(
        str(tmp_path), config.persist_dir,
        history_directory=str(tmp_path / "history"), expected_fingerprint=None,
    )
    repository = open_project_history(project["projectId"], project["historyDirectory"])
    factory = _SessionFactory()
    service = _service(
        tmp_path,
        config=config,
        conversation_repository=repository,
        session_factory=factory,
    )
    asyncio.run(_open_test_project(service, tmp_path, history_directory=str(repository.root.parent)))
    conversation_id = uuid.uuid4().hex
    repository.create(
        conversation_id=conversation_id,
        project_id=project["projectId"],
        turn_id=uuid.uuid4().hex,
        kind="conversational",
        display_input="appeared after startup",
        semantic_input="appeared after startup",
        context_eligible=True,
        thinking_mode="normal",
        submitted_at="2026-09-04T00:00:00Z",
    )

    sessions = asyncio.run(service.dispatch(
        "session.list",
        {"projectId": service._selected_project_id, "offset": 0, "limit": 50},
    ))

    assert [item["sessionId"] for item in sessions["items"]] == [
        conversation_id
    ]
    assert sessions["items"][0]["turnCount"] == 1
    assert factory.calls == []


@pytest.mark.parametrize(
    "text",
    ["/", "/unknown", "/mode normal", "/research", "/citation prompt",
     "/quit", "/exit", "/clear", "/thinking normal"],
)
def test_composer_rejects_invalid_or_disallowed_commands_before_model(
    tmp_path: Path,
    text: str,
) -> None:
    factory = _SessionFactory()
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    session = factory.created
    assert session is not None

    with pytest.raises(DesktopServiceError) as raised:
        asyncio.run(service.dispatch("session.turn", _turn_params(text)))

    assert raised.value.code == "PROTOCOL_INVALID"
    assert session.turn_inputs == []


def test_composer_rejects_duplicate_skill_collision_before_model(
    tmp_path: Path,
) -> None:
    factory = _SessionFactory()
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    session = factory.created
    assert session is not None
    session.loaded_skills.append(
        SkillMetadata("research", "Duplicate research Skill.", Path(__file__))
    )

    with pytest.raises(DesktopServiceError) as raised:
        asyncio.run(
            service.dispatch("session.turn", _turn_params("/research prompt"))
        )

    assert raised.value.code == "PROTOCOL_INVALID"
    assert session.turn_inputs == []


@pytest.mark.parametrize(
    "method",
    [
        "session.list_skills",
        "session.activate_skill",
        "session.deactivate_skill",
    ],
)
def test_removed_generic_skill_methods_are_unknown(
    tmp_path: Path,
    method: str,
) -> None:
    factory = _SessionFactory()
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))

    with pytest.raises(DesktopServiceError) as raised:
        asyncio.run(service.dispatch(method, {}))

    assert raised.value.code == "PROTOCOL_INVALID"
    assert factory.created is not None
    assert factory.created.turn_inputs == []


def test_composer_rejects_aliases_and_unsupported_typed_results(
    tmp_path: Path,
) -> None:
    handler_calls = 0

    async def handler(_context, _parsed):
        nonlocal handler_calls
        handler_calls += 1
        return SlashCommandResult(message="local", should_exit=True)

    registry = SlashCommandRegistry(
        [
            SlashCommand(
                name="status",
                aliases=("s",),
                description="test status",
                handler=handler,
            )
        ]
    )
    factory = _SessionFactory()
    service = _service(
        tmp_path,
        session_factory=factory,
        slash_registry=registry,
    )
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))

    with pytest.raises(DesktopServiceError) as alias_error:
        asyncio.run(service.dispatch("session.turn", _turn_params("/s")))
    assert alias_error.value.code == "PROTOCOL_INVALID"
    assert handler_calls == 0

    with pytest.raises(DesktopServiceError) as result_error:
        asyncio.run(service.dispatch("session.turn", _turn_params("/status")))
    assert result_error.value.code == "PROTOCOL_INVALID"
    assert handler_calls == 1
    assert factory.created is not None
    assert factory.created.turn_inputs == []


def test_composer_bounds_local_command_output_and_safe_errors(
    tmp_path: Path,
) -> None:
    async def large_handler(_context, _parsed):
        return SlashCommandResult(message="🙂" * 20_000)

    registry = SlashCommandRegistry(
        [
            SlashCommand(
                name="status",
                description="large status",
                handler=large_handler,
            )
        ]
    )
    factory = _SessionFactory()
    service = _service(
        tmp_path,
        session_factory=factory,
        slash_registry=registry,
    )
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))

    result = asyncio.run(
        service.dispatch("session.turn", _turn_params("/status"))
    )

    assert len(result["text"].encode("utf-8")) == 65_536


def test_composer_routes_exact_knowledge_commands_through_injected_operations(
    tmp_path: Path,
) -> None:
    source = tmp_path / "knowledge-source"
    source.mkdir()
    document = source / "paper.md"
    document.write_text("research", encoding="utf-8")
    calls: list[tuple[str, object]] = []

    async def init_workspace(config):
        calls.append(("init", config))
        return 2, 5, tmp_path / "workspace", {"app"}

    async def ingest_file(target, config):
        calls.append(("ingest_file", (target, config)))
        return "paper-pid", 3

    async def ingest_folder(target, config):
        calls.append(("ingest_folder", (target, config)))
        return 1, 3

    async def diff_folder(target, config):
        calls.append(("diff", (target, config)))
        return {
            "missing_from_store": ["paper.md"],
            "missing_from_disk": ["removed.md"],
        }

    async def prune_folder(target, config):
        calls.append(("prune", (target, config)))
        return ["removed-pid"]

    operations = SimpleNamespace(
        init_workspace=init_workspace,
        ingest_file=ingest_file,
        ingest_folder=ingest_folder,
        diff_folder=diff_folder,
        prune_folder=prune_folder,
    )
    factory = _SessionFactory()
    service = _service(
        tmp_path,
        session_factory=factory,
        knowledge_operations=operations,
    )
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(_dispatch_approved(service, "session.create", {"loadMcp": False}))

    commands = [
        "/init",
        f"/ingest {document}",
        f"/ingest {source}",
        f"/sync {source}",
        f"/prune {source}",
        f"/prune {source} --yes",
    ]
    results = [
        asyncio.run(_dispatch_approved(service, "session.turn", _turn_params(command)))
        for command in commands
    ]

    assert factory.created is not None
    assert factory.created.turn_inputs == []
    assert all(result["responseKind"] == "command" for result in results)
    assert "initialized: 2 files, 5 chunks" in results[0]["text"]
    assert "ingested paper-pid (3 chunks)" in results[1]["text"]
    assert "ingested 1 files (3 chunks)" in results[2]["text"]
    assert "+ paper.md" in results[3]["text"]
    assert "Would prune 1 orphaned path(s)" in results[4]["text"]
    assert "Re-run the same command with --yes" in results[4]["text"]
    assert "pruned 1 orphaned pid(s)" in results[5]["text"]
    assert "previewId" not in repr(results)
    assert [name for name, _payload in calls] == [
        "init",
        "ingest_file",
        "ingest_folder",
        "diff",
        "diff",
        "diff",
        "prune",
    ]


def test_composer_knowledge_paths_fail_closed_before_injected_operations(
    tmp_path: Path,
) -> None:
    protected = tmp_path / "store"
    protected.mkdir()
    source = tmp_path / "source"
    source.mkdir()
    document = source / "paper.md"
    document.write_text("research", encoding="utf-8")
    unsupported = source / ".env"
    unsupported.write_text("PRIVATE=value", encoding="utf-8")
    linked = tmp_path / "linked"
    linked.symlink_to(source, target_is_directory=True)
    called = False

    async def forbidden(*_args):
        nonlocal called
        called = True
        raise AssertionError("knowledge operation must not run")

    operations = SimpleNamespace(
        init_workspace=forbidden,
        ingest_file=forbidden,
        ingest_folder=forbidden,
        diff_folder=forbidden,
        prune_folder=forbidden,
    )
    factory = _SessionFactory()
    service = _service(
        tmp_path,
        session_factory=factory,
        knowledge_operations=operations,
    )
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))

    invalid = [
        "/init extra",
        "/ingest",
        "/ingest relative.md",
        "/ingest ~/paper.md",
        r"/ingest C:\\Users\\paper.md",
        f"/ingest {unsupported}",
        f"/sync {tmp_path / 'missing'}",
        f"/sync {document}",
        f"/sync {protected}",
        f"/sync {linked}",
        "/sync /",
        f"/ingest {linked / document.name}",
        f"/prune {document}",
        f"/prune {source} --yes extra",
    ]
    for command in invalid:
        with pytest.raises(DesktopServiceError) as raised:
            asyncio.run(service.dispatch("session.turn", _turn_params(command)))
        assert raised.value.code in {"PROTOCOL_INVALID", "INVALID_PATH"}, command

    assert called is False
    assert factory.created is not None
    assert factory.created.turn_inputs == []


def test_composer_sync_is_read_only_and_prune_confirmation_is_one_use(
    tmp_path: Path, monkeypatch,
) -> None:
    root_a = tmp_path / "source-a"
    root_b = tmp_path / "source-b"
    root_a.mkdir()
    root_b.mkdir()
    disk_file = root_a / "disk-only.md"
    disk_file.write_bytes(b"disk remains unchanged")
    fake_store = {"known.md", "gone-a.md"}
    pruned: list[tuple[Path, tuple[str, ...]]] = []

    async def forbidden(*_args):
        raise AssertionError("unrelated construction seam entered")

    async def diff_folder(target, _config):
        return {
            "missing_from_store": (
                ["disk-only.md"] if target == root_a.resolve() else []
            ),
            "missing_from_disk": sorted(
                path for path in fake_store if path.startswith("gone-")
            ),
        }

    async def prune_folder(target, _config):
        orphans = tuple(sorted(path for path in fake_store if path.startswith("gone-")))
        pruned.append((target, orphans))
        fake_store.difference_update(orphans)
        return [f"pid:{path}" for path in orphans]

    operations = SimpleNamespace(
        init_workspace=forbidden,
        ingest_file=forbidden,
        ingest_folder=forbidden,
        diff_folder=diff_folder,
        prune_folder=prune_folder,
    )
    factory, _sessions = _canonical_session_factory(monkeypatch)
    service = _service(
        tmp_path,
        session_factory=factory,
        knowledge_operations=operations,
    )
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(_dispatch_approved(service, "session.create", {"loadMcp": False}))

    before_source = disk_file.read_bytes()
    before_store = set(fake_store)
    sync = asyncio.run(
        _dispatch_approved(service, "session.turn", _turn_params(f"/sync {root_a}"))
    )
    assert sync["responseKind"] == "command"
    assert disk_file.read_bytes() == before_source
    assert fake_store == before_store

    with pytest.raises(DesktopServiceError) as missing:
        asyncio.run(
            _dispatch_approved(service,
                "session.turn", _turn_params(f"/prune {root_a} --yes")
            )
        )
    assert missing.value.code == "PRUNE_PREVIEW_STALE"

    preview = asyncio.run(
        _dispatch_approved(service, "session.turn", _turn_params(f"/prune {root_a}"))
    )
    assert "gone-a.md" in preview["text"]
    assert pruned == []
    assert fake_store == before_store

    with pytest.raises(DesktopServiceError) as wrong_root:
        asyncio.run(
            _dispatch_approved(service,
                "session.turn", _turn_params(f"/prune {root_b} --yes")
            )
        )
    assert wrong_root.value.code == "PRUNE_PREVIEW_STALE"
    with pytest.raises(DesktopServiceError) as consumed_by_mismatch:
        asyncio.run(
            _dispatch_approved(service,
                "session.turn", _turn_params(f"/prune {root_a} --yes")
            )
        )
    assert consumed_by_mismatch.value.code == "PRUNE_PREVIEW_STALE"
    assert pruned == []

    asyncio.run(
        _dispatch_approved(service, "session.turn", _turn_params(f"/prune {root_a}"))
    )
    fake_store.add("gone-b.md")
    with pytest.raises(DesktopServiceError) as changed:
        asyncio.run(
            _dispatch_approved(service,
                "session.turn", _turn_params(f"/prune {root_a} --yes")
            )
        )
    assert changed.value.code == "PRUNE_PREVIEW_STALE"
    assert pruned == []

    fake_store.remove("gone-b.md")
    asyncio.run(
        _dispatch_approved(service, "session.turn", _turn_params(f"/prune {root_a}"))
    )
    applied = asyncio.run(
        _dispatch_approved(service,
            "session.turn", _turn_params(f"/prune {root_a} --yes")
        )
    )
    assert applied["responseKind"] == "command"
    assert pruned == [(root_a.resolve(), ("gone-a.md",))]
    assert fake_store == {"known.md"}
    with pytest.raises(DesktopServiceError) as reused:
        asyncio.run(
            _dispatch_approved(service,
                "session.turn", _turn_params(f"/prune {root_a} --yes")
            )
        )
    assert reused.value.code == "PRUNE_PREVIEW_STALE"

    restarted = _service(
        tmp_path,
        session_factory=factory,
        knowledge_operations=operations,
    )
    asyncio.run(_open_test_project(restarted, tmp_path))
    asyncio.run(_dispatch_approved(restarted, "session.create", {"loadMcp": False}))
    with pytest.raises(DesktopServiceError) as after_restart:
        asyncio.run(
            _dispatch_approved(restarted,
                "session.turn", _turn_params(f"/prune {root_a} --yes")
            )
        )
    assert after_restart.value.code == "PRUNE_PREVIEW_STALE"
    assert len(pruned) == 1


def test_composer_knowledge_command_uses_turn_lock_and_reports_failure(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        async def blocking_init(_config):
            started.set()
            await release.wait()
            return 1, 1, tmp_path / "workspace", {"app"}

        async def forbidden(*_args):
            raise AssertionError("unexpected knowledge operation")

        operations = SimpleNamespace(
            init_workspace=blocking_init,
            ingest_file=forbidden,
            ingest_folder=forbidden,
            diff_folder=forbidden,
            prune_folder=forbidden,
        )
        factory = _SessionFactory()
        service = _service(
            tmp_path,
            session_factory=factory,
            knowledge_operations=operations,
        )
        await _open_test_project(service, tmp_path)
        await _dispatch_approved(service, "session.create", {"loadMcp": False})
        first = asyncio.create_task(
            _dispatch_approved(service, "session.turn", _turn_params("/init"))
        )
        await started.wait()
        with pytest.raises(DesktopServiceError) as normal_busy:
            await _dispatch_approved(service,
                "session.turn", _turn_params("normal question")
            )
        with pytest.raises(DesktopServiceError) as command_busy:
            await _dispatch_approved(service, "session.turn", _turn_params("/init"))
        assert normal_busy.value.code == "BUSY_TURN"
        assert command_busy.value.code == "BUSY_TURN"
        release.set()
        assert (await first)["responseKind"] == "command"
        assert factory.created is not None
        assert factory.created.turn_inputs == []

    asyncio.run(run())

    async def failing_init(_config):
        raise RuntimeError("private construction failure detail")

    async def forbidden(*_args):
        raise AssertionError("unexpected knowledge operation")

    failed_factory = _SessionFactory()
    failed = _service(
        tmp_path,
        session_factory=failed_factory,
        knowledge_operations=SimpleNamespace(
            init_workspace=failing_init,
            ingest_file=forbidden,
            ingest_folder=forbidden,
            diff_folder=forbidden,
            prune_folder=forbidden,
        ),
    )
    asyncio.run(_open_test_project(failed, tmp_path / "failed-project"))
    asyncio.run(_dispatch_approved(failed, "session.create", {"loadMcp": False}))
    with pytest.raises(DesktopServiceError) as raised:
        asyncio.run(_dispatch_approved(failed, "session.turn", _turn_params("/init")))
    assert raised.value.code == "RAG_WRITE_FAILED"
    assert raised.value.details is not None
    assert raised.value.details["state"] is None
    assert raised.value.details["accepted"] is False
    assert raised.value.details["persisted"] is False
    assert "private construction" not in str(raised.value)
    assert failed_factory.created is not None
    assert failed_factory.created.turn_inputs == []


def test_composer_rejects_oversized_prune_preview_without_arming_confirmation(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    oversized_orphans = [
        f"{index:03}-{'x' * 4_000}.md"
        for index in range(20)
    ]
    prune_calls = 0

    async def forbidden(*_args):
        raise AssertionError("unrelated knowledge operation")

    async def diff_folder(_target, _config):
        return {
            "missing_from_store": [],
            "missing_from_disk": oversized_orphans,
        }

    async def prune_folder(_target, _config):
        nonlocal prune_calls
        prune_calls += 1
        return []

    factory = _SessionFactory()
    service = _service(
        tmp_path,
        session_factory=factory,
        knowledge_operations=SimpleNamespace(
            init_workspace=forbidden,
            ingest_file=forbidden,
            ingest_folder=forbidden,
            diff_folder=diff_folder,
            prune_folder=prune_folder,
        ),
    )
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))

    with pytest.raises(DesktopServiceError) as preview:
        asyncio.run(
            service.dispatch("session.turn", _turn_params(f"/prune {source}"))
        )
    assert preview.value.code == "RAG_READ_FAILED"

    with pytest.raises(DesktopServiceError) as apply:
        asyncio.run(
            service.dispatch(
                "session.turn",
                _turn_params(f"/prune {source} --yes"),
            )
        )
    assert apply.value.code == "PRUNE_PREVIEW_STALE"
    assert prune_calls == 0
    assert factory.created is not None
    assert factory.created.turn_inputs == []


def test_turn_is_fail_fast_busy_and_emits_only_safe_tool_data(tmp_path: Path) -> None:
    async def run() -> None:
        factory = _SessionFactory()
        service = _service(tmp_path, session_factory=factory)
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {"loadMcp": False})
        session = factory.created
        assert session is not None
        session.block_turn = True
        events: list[tuple[str, dict]] = []
        first = asyncio.create_task(
            service.dispatch(
                "session.turn",
                _turn_params("/research 第一題"),
                event_sink=lambda event, data: events.append((event, data)),
            )
        )
        await session.turn_started.wait()

        with pytest.raises(DesktopServiceError) as second_dynamic:
            await service.dispatch(
                "session.turn",
                _turn_params("/research 第二題"),
            )
        with pytest.raises(DesktopServiceError) as second:
            await service.dispatch("session.turn", _turn_params("第二題"))
        with pytest.raises(DesktopServiceError) as mutation:
            await service.dispatch("session.set_thinking", {"mode": "extended"})

        assert second_dynamic.value.code == "BUSY_TURN"
        assert second.value.code == "BUSY_TURN"
        assert mutation.value.code == "BUSY_TURN"
        session.turn_release.set()
        result = await first
        assert result["text"] == "完成：第一題"
        assert result["toolSummaries"] == [
            {"name": "rag_search", "status": "ok", "callId": "call-safe-1"}
        ]
        rendered = repr(events) + repr(result)
        assert "private query" not in rendered
        assert "private tool result" not in rendered
        assert session.skill_turn_inputs == [("第一題", "research")]

    asyncio.run(run())


def test_cancelled_dynamic_turn_clears_busy_and_allows_shutdown(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        factory = _SessionFactory()
        service = _service(tmp_path, session_factory=factory)
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {"loadMcp": False})
        session = factory.created
        assert session is not None
        session.block_turn = True
        turn = asyncio.create_task(
            service.dispatch(
                "session.turn",
                _turn_params("/research cancellable prompt"),
            )
        )
        await session.turn_started.wait()

        turn.cancel()
        with pytest.raises(DesktopServiceError) as stopped:
            await turn
        assert stopped.value.code == "TURN_CANCELLED"

        assert service._turn_active is False
        assert session.skill_turn_inputs == [
            ("cancellable prompt", "research")
        ]
        session.block_turn = False
        assert await service.dispatch("runtime.shutdown", {}) == {
            "status": "stopped",
        }

    asyncio.run(run())


def test_conversation_replacement_clears_installer_before_saving_controls(
    monkeypatch,
    tmp_path: Path,
) -> None:
    async def run() -> None:
        factory, sessions = _canonical_session_factory(monkeypatch)
        service = _service(tmp_path, session_factory=factory)
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {"loadMcp": False})
        first = sessions[-1]
        await service.dispatch("session.turn", _turn_params("/help"))
        pending: set[str] = set()

        def begin_installer(session: ChatSession) -> None:
            pending.add(session.session_id)
            session.set_thinking_mode("normal")

            def clear() -> dict:
                pending.discard(session.session_id)
                session.set_thinking_mode("extended")
                return {}

            monkeypatch.setattr(session, "clear_skill_installer", clear)

        begin_installer(first)
        await service.dispatch("session.select", {
            "projectId": service._selected_project_id,
            "sessionId": first.session_id,
        })
        assert pending == {first.session_id}

        await service.dispatch("session.create", {"loadMcp": False})
        second = sessions[-1]
        assert first.session_id not in pending
        assert first.thinking_mode == "extended"
        assert service._control_snapshots[first.session_id].thinking_mode == "extended"
        await service.dispatch("session.turn", _turn_params("/help"))
        begin_installer(second)

        selected = await service.dispatch("session.select", {
            "projectId": service._selected_project_id,
            "sessionId": first.session_id,
        })

        assert pending == set()
        assert second.thinking_mode == "extended"
        assert service._control_snapshots[second.session_id].thinking_mode == "extended"
        assert selected["thinkingMode"] == "extended"

    asyncio.run(run())


def test_session_shutdown_clears_active_session(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        factory = _SessionFactory()
        service = _service(tmp_path, session_factory=factory)
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {})
        session = factory.created
        assert session is not None
        pending_installer = True

        def clear_skill_installer() -> dict:
            nonlocal pending_installer
            pending_installer = False
            return {}

        session.clear_skill_installer = clear_skill_installer

        result = await asyncio.wait_for(
            service.dispatch("runtime.shutdown", {}),
            timeout=1,
        )

        assert result == {"status": "stopped"}
        assert service.session is None
        assert pending_installer is False

    asyncio.run(run())


def test_runtime_shutdown_is_idempotent(tmp_path: Path) -> None:
    async def run() -> None:
        factory = _SessionFactory()
        service = _service(tmp_path, session_factory=factory)
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {})
        session = factory.created
        assert session is not None

        assert await asyncio.wait_for(
            service.dispatch("runtime.shutdown", {}),
            timeout=1,
        ) == {"status": "stopped"}
        assert service.lifecycle == "stopped"
        assert await service.dispatch("runtime.shutdown", {}) == {"status": "stopped"}
        with pytest.raises(DesktopServiceError) as late_work:
            await service.dispatch("session.turn", _turn_params("too late"))
        assert late_work.value.code == "SESSION_NOT_READY"

    asyncio.run(run())


def _composer_ingest_service(tmp_path: Path, ingest_file) -> DesktopService:
    operations = SimpleNamespace(ingest_file=ingest_file)
    service = _service(
        tmp_path,
        session_factory=_SessionFactory(),
        knowledge_operations=operations,
    )
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    return service


def test_composer_ingest_rejects_unsupported_and_extension_state(tmp_path: Path) -> None:
    called = False

    async def fake_ingest(_target, _config):
        nonlocal called
        called = True
        return "pid", 1

    unsupported = tmp_path / ".env"
    unsupported.write_text("PRIVATE=value", encoding="utf-8")
    dropin = tmp_path / "dropin"
    dropin.mkdir()
    private_extension = dropin / "private.md"
    private_extension.write_text("private extension instructions", encoding="utf-8")
    service = _composer_ingest_service(tmp_path, fake_ingest)

    for target in (unsupported, private_extension):
        with pytest.raises(DesktopServiceError) as raised:
            asyncio.run(service.dispatch("session.turn", _turn_params(f"/ingest {target}")))
        assert raised.value.code == "INVALID_PATH"
    assert called is False


def test_composer_ingest_rejects_zero_chunks_and_maps_ollama_failures(tmp_path: Path) -> None:
    target = tmp_path / "research.md"
    target.write_text("research content", encoding="utf-8")
    behavior = {"result": ("research", 0), "error": None}

    async def fake_ingest(_target, _config):
        if behavior["error"] is not None:
            raise behavior["error"]
        return behavior["result"]

    service = _composer_ingest_service(tmp_path, fake_ingest)
    command = _turn_params(f"/ingest {target}")

    with pytest.raises(DesktopServiceError) as empty:
        asyncio.run(_dispatch_approved(service, "session.turn", command))
    assert empty.value.code == "RAG_WRITE_FAILED"

    behavior["error"] = RuntimeError("embedding model not found; pull it first")
    with pytest.raises(DesktopServiceError) as ollama:
        asyncio.run(_dispatch_approved(service, "session.turn", _turn_params(f"/ingest {target}")))
    assert ollama.value.code == "OLLAMA_MODEL_MISSING"
    assert ollama.value.retryable is True

    behavior["error"] = RuntimeError("ollama.ResponseError: prompt too long (status code: 400)")
    with pytest.raises(DesktopServiceError) as response_error:
        asyncio.run(_dispatch_approved(service, "session.turn", _turn_params(f"/ingest {target}")))
    assert response_error.value.code == "RAG_WRITE_FAILED"


def test_extension_preview_is_opaque_and_apply_returns_safe_durable_result(
    tmp_path: Path,
) -> None:
    manager = _FakeExtensionManager(tmp_path)
    factory = _SessionFactory()
    service = _service(
        tmp_path,
        extension_manager=manager,
        session_factory=factory,
    )
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    catalog_before = service._session_snapshot(factory.created)["slashCommands"]

    preview = asyncio.run(service.dispatch("extensions.preview", {}))

    assert preview["proposedSkills"] == ["writer"]
    assert preview["bindings"] == [
        {
            "name": "local-search",
            "server": "local_search",
            "bindingHash": "a" * 64,
            "requiresApproval": True,
            "command": "/conda/envs/app/bin/python",
            "arguments": ["server.py", "--fixture"],
            "workingDirectory": str(tmp_path / "dropin" / "mcp" / "local-search"),
            "environmentNames": ["LOCAL_SEARCH_MODE"],
        }
    ]
    assert "private-manager-hash" not in repr(preview)
    assert "PRIVATE_TOKEN" not in repr(preview)
    assert "secret-from-untrusted-extension-metadata" not in repr(preview)
    success_result(
        "00000000-0000-4000-8000-000000000103",
        "extensions.preview",
        preview,
    )

    applied = asyncio.run(
        service.dispatch(
            "extensions.apply",
            {
                "previewId": preview["previewId"],
                "approvedBindingHashes": ["a" * 64],
                "turnId": uuid.uuid4().hex,
                "retry": False,
            },
        )
    )
    assert manager.applied_preview is manager.preview_object
    assert service._session_snapshot(factory.created)["slashCommands"] == catalog_before
    assert applied["appliedRevision"] == 1
    assert applied["state"] == "completed"
    assert applied["accepted"] is True
    assert applied["persisted"] is True
    assert applied["displayInput"].startswith("One-shot local action: ")
    assert applied["text"].startswith("Extension Management applied revision ")
    assert "secret-from-untrusted-extension-metadata" not in repr(applied)
    success_result(
        "00000000-0000-4000-8000-000000000104",
        "extensions.apply",
        applied,
    )


def test_extension_apply_maps_manager_lock_conflict_to_busy(monkeypatch, tmp_path):
    manager = _FakeExtensionManager(tmp_path)
    service = _service(tmp_path, extension_manager=manager, session_factory=_SessionFactory())
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    preview = asyncio.run(service.dispatch("extensions.preview", {}))

    def busy(*_args, **_kwargs):
        raise ManagementError("another extension apply is already running")

    monkeypatch.setattr(manager, "apply", busy)
    with pytest.raises(DesktopServiceError) as raised:
        asyncio.run(service.dispatch("extensions.apply", {
            "previewId": preview["previewId"],
            "approvedBindingHashes": ["a" * 64],
            "turnId": uuid.uuid4().hex,
            "retry": False,
        }))
    assert raised.value.code == "BUSY_EXTENSION_OPERATION"
    assert raised.value.retryable is True
    assert str(raised.value) == "The extension operation could not be completed."
    assert manager.applied_preview is None


def test_extension_apply_is_prompt_first_and_replays_completed_report_after_restart(
    monkeypatch,
    tmp_path: Path,
) -> None:
    repository = ConversationRepository(tmp_path / "history")
    factory, sessions = _canonical_session_factory(monkeypatch)
    manager = _FakeExtensionManager(tmp_path)
    service = _service(
        tmp_path,
        extension_manager=manager,
        conversation_repository=repository,
        session_factory=factory,
    )
    asyncio.run(_open_test_project(service, tmp_path, history_directory=str(repository.root.parent)))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    session_id = sessions[-1].session_id
    preview = asyncio.run(service.dispatch("extensions.preview", {}))
    turn_id = uuid.uuid4().hex
    params = {
        "previewId": preview["previewId"],
        "approvedBindingHashes": ["a" * 64],
        "turnId": turn_id,
        "retry": False,
    }
    observed = []

    def observe_pending() -> None:
        turn = repository.load(session_id).document.turns[-1]
        observed.append((turn.turn_id, turn.kind, turn.state, turn.display_input))

    manager.before_apply = observe_pending
    applied = asyncio.run(service.dispatch("extensions.apply", params))

    turn = repository.load(session_id).document.turns[-1]
    assert observed == [(turn_id, "display-only", "pending", turn.display_input)]
    assert turn.turn_id == turn_id
    assert turn.kind == "display-only"
    assert turn.state == "completed"
    assert turn.semantic_input is None
    assert turn.context_eligible is False
    assert turn.thinking_mode is None
    assert repository.latest_context(repository.load(session_id)) == ()
    assert preview["previewId"] not in turn.display_input
    assert "a" * 64 not in turn.display_input
    assert preview["previewId"] not in repository.path_for(session_id).read_text(
        encoding="utf-8"
    )
    assert "a" * 64 not in repository.path_for(session_id).read_text(
        encoding="utf-8"
    )
    assert applied["sessionId"] == session_id
    assert applied["turnId"] == turn_id
    assert applied["turnNumber"] == turn.turn_number
    assert applied["state"] == "completed"
    assert applied["accepted"] is True
    assert applied["persisted"] is True
    assert applied["text"] == turn.assistant_output
    assert applied["appliedRevision"] == 1
    assert manager.apply_calls == 1

    restarted = _service(
        tmp_path,
        extension_manager=manager,
        conversation_repository=repository,
        session_factory=factory,
    )
    asyncio.run(_open_test_project(restarted, tmp_path, history_directory=str(repository.root.parent)))
    asyncio.run(restarted.dispatch(
        "session.select",
        {"projectId": service._selected_project_id, "sessionId": session_id},
    ))
    replayed = asyncio.run(restarted.dispatch("extensions.apply", params))

    assert replayed == applied
    assert manager.apply_calls == 1
    assert len(repository.load(session_id).document.turns) == 1


class _UncleanExtensionCrash(BaseException):
    pass


def test_extension_apply_unclean_crash_restores_interrupted_without_replay(
    monkeypatch,
    tmp_path: Path,
) -> None:
    repository = ConversationRepository(tmp_path / "history")
    factory, sessions = _canonical_session_factory(monkeypatch)
    manager = _FakeExtensionManager(tmp_path)
    service = _service(
        tmp_path,
        extension_manager=manager,
        conversation_repository=repository,
        session_factory=factory,
    )
    asyncio.run(_open_test_project(service, tmp_path, history_directory=str(repository.root.parent)))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    session_id = sessions[-1].session_id
    preview = asyncio.run(service.dispatch("extensions.preview", {}))
    turn_id = uuid.uuid4().hex

    def crash_after_prompt() -> None:
        turn = repository.load(session_id).document.turns[-1]
        assert (turn.turn_id, turn.kind, turn.state) == (
            turn_id,
            "display-only",
            "pending",
        )
        raise _UncleanExtensionCrash("synthetic process death")

    manager.before_apply = crash_after_prompt
    with pytest.raises(_UncleanExtensionCrash):
        asyncio.run(service.dispatch(
            "extensions.apply",
            {
                "previewId": preview["previewId"],
                "approvedBindingHashes": ["a" * 64],
                "turnId": turn_id,
                "retry": False,
            },
        ))

    pending = repository.load(session_id).document.turns[-1]
    assert pending.state == "pending"
    assert manager.apply_calls == 1

    manager.before_apply = None
    restarted = _service(
        tmp_path,
        extension_manager=manager,
        conversation_repository=repository,
        session_factory=factory,
    )
    asyncio.run(_open_test_project(restarted, tmp_path, history_directory=str(repository.root.parent)))
    asyncio.run(restarted.dispatch(
        "session.select",
        {"projectId": service._selected_project_id, "sessionId": session_id},
    ))

    interrupted = repository.load(session_id).document.turns[-1]
    assert interrupted.turn_id == turn_id
    assert interrupted.state == "interrupted"
    assert interrupted.failure is not None
    assert interrupted.failure.retryable is False
    assert manager.apply_calls == 1

    with pytest.raises(DesktopServiceError) as replay:
        asyncio.run(restarted.dispatch(
            "extensions.apply",
            {
                "previewId": preview["previewId"],
                "approvedBindingHashes": ["a" * 64],
                "turnId": turn_id,
                "retry": True,
            },
        ))
    assert replay.value.code == "EXTENSION_APPLY_FAILED"
    assert replay.value.retryable is False
    assert replay.value.details == {
        "turnId": turn_id,
        "state": "interrupted",
        "accepted": True,
        "persisted": True,
    }
    assert manager.apply_calls == 1


def test_extension_preview_rejects_a_binding_with_undisplayable_secret_args(
    tmp_path: Path,
) -> None:
    manager = _FakeExtensionManager(tmp_path)
    candidate = manager.preview_object.mcp_candidates["mcp:local-search"]
    candidate.args = ("server.py", "--api-key", "must-not-cross-wire")
    service = _service(tmp_path, extension_manager=manager)

    with pytest.raises(DesktopServiceError) as rejected:
        asyncio.run(service.dispatch("extensions.preview", {}))

    assert rejected.value.code == "EXTENSION_PREVIEW_FAILED"
    assert "must-not-cross-wire" not in str(rejected.value)


def test_pending_bash_turn_blocks_extension_preview(tmp_path: Path) -> None:
    async def run() -> None:
        manager = _FakeExtensionManager(tmp_path)
        factory = _DesktopBashFactory()
        service = _service(
            tmp_path,
            extension_manager=manager,
            session_factory=factory,
            bash_command_runner=lambda *_args, **_kwargs: None,
            approval_timeout_seconds=1,
        )
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {"loadMcp": False})
        sink = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000309"
        )
        turn = asyncio.create_task(service.dispatch(
            "session.turn", _turn_params("bash"), event_sink=sink
        ))
        await asyncio.wait_for(sink.approval_ready.wait(), timeout=1)
        event = next(
            data for name, data in sink.events if name == "approval.required"
        )

        with pytest.raises(DesktopServiceError) as blocked:
            await service.dispatch("extensions.preview", {})
        assert blocked.value.code == "BUSY_EXTENSION_OPERATION"
        assert manager.preview_calls == 0

        await service.dispatch("approval.resolve", {
            "approvalId": event["approvalId"],
            "parentRequestId": event["parentRequestId"],
            "turnId": event["turnId"],
            "approved": False,
        })
        await turn

    asyncio.run(run())


def test_extension_preview_blocks_a_concurrent_session_turn(tmp_path: Path) -> None:
    async def run() -> None:
        manager = _FakeExtensionManager(tmp_path)
        preview_started = threading.Event()
        preview_release = threading.Event()
        original_preview = manager.preview

        def blocking_preview():
            preview_started.set()
            if not preview_release.wait(timeout=1):
                raise TimeoutError("test preview release timed out")
            return original_preview()

        manager.preview = blocking_preview
        factory = _SessionFactory()
        service = _service(
            tmp_path,
            extension_manager=manager,
            session_factory=factory,
        )
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {"loadMcp": False})
        preview = asyncio.create_task(service.dispatch("extensions.preview", {}))
        assert await asyncio.to_thread(preview_started.wait, 1)

        with pytest.raises(DesktopServiceError) as blocked:
            await service.dispatch("session.turn", _turn_params("question"))
        assert blocked.value.code == "BUSY_EXTENSION_OPERATION"
        assert factory.created is not None
        assert factory.created.turn_inputs == []

        preview_release.set()
        await asyncio.wait_for(preview, timeout=1)

    asyncio.run(run())


def test_desktop_bash_approve_executes_once_and_replay_is_denied(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runner_calls: list[tuple[tuple, dict]] = []

        class _Done:
            returncode = 0
            stdout = "fixture output\n"
            stderr = ""

        def runner(*args, **kwargs):
            runner_calls.append((args, kwargs))
            return _Done()

        factory = _DesktopBashFactory()
        service = _service(
            tmp_path,
            session_factory=factory,
            bash_command_runner=runner,
            approval_timeout_seconds=1,
        )
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {"loadMcp": False})
        sink = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000301"
        )
        turn = asyncio.create_task(service.dispatch(
            "session.turn",
            _turn_params("bash"),
            event_sink=sink,
        ))
        await asyncio.wait_for(sink.approval_ready.wait(), timeout=1)
        event = next(data for name, data in sink.events if name == "approval.required")

        resolved = await service.dispatch("approval.resolve", {
            "approvalId": event["approvalId"],
            "parentRequestId": event["parentRequestId"],
            "turnId": event["turnId"],
            "approved": True,
        })
        result = await asyncio.wait_for(turn, timeout=1)
        payload = json.loads(result["text"])

        assert resolved == {
            "approvalId": event["approvalId"],
            "approved": True,
        }
        assert event["parentRequestId"] == sink.request_id
        assert event["command"] == "printf fixture"
        assert event["description"] == "Return deterministic fixture output."
        assert event["executionTimeoutSeconds"] == 5
        assert payload["approved"] is True
        assert payload["stdout"] == "fixture output\n"
        assert len(runner_calls) == 1

        with pytest.raises(DesktopServiceError) as replay:
            await service.dispatch("approval.resolve", {
                "approvalId": event["approvalId"],
                "parentRequestId": event["parentRequestId"],
                "turnId": event["turnId"],
                "approved": True,
            })
        assert replay.value.code == "APPROVAL_DENIED"
        assert len(runner_calls) == 1

    asyncio.run(run())


def test_desktop_bash_deny_timeout_and_unsafe_context_execute_nothing(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runner_calls = 0

        def runner(*_args, **_kwargs):
            nonlocal runner_calls
            runner_calls += 1
            raise AssertionError("denied desktop Bash request must not execute")

        factory = _DesktopBashFactory()
        service = _service(
            tmp_path,
            session_factory=factory,
            bash_command_runner=runner,
            approval_timeout_seconds=0.03,
        )
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {"loadMcp": False})

        denied_sink = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000302"
        )
        denied_turn = asyncio.create_task(service.dispatch(
            "session.turn", _turn_params("bash"), event_sink=denied_sink
        ))
        await asyncio.wait_for(denied_sink.approval_ready.wait(), timeout=1)
        denied = next(
            data for name, data in denied_sink.events if name == "approval.required"
        )
        await service.dispatch("approval.resolve", {
            "approvalId": denied["approvalId"],
            "parentRequestId": denied["parentRequestId"],
            "turnId": denied["turnId"],
            "approved": False,
        })
        assert json.loads((await denied_turn)["text"])["approved"] is False

        timeout_sink = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000303"
        )
        timed_out = await asyncio.wait_for(service.dispatch(
            "session.turn", _turn_params("bash"), event_sink=timeout_sink
        ), timeout=1)
        assert timeout_sink.approval_ready.is_set()
        assert json.loads(timed_out["text"])["approved"] is False

        for text in ("bash-secret", "bash-secret-flag", "bash-oversize"):
            unsafe_sink = _CorrelatedEventSink(
                "00000000-0000-4000-8000-000000000304"
            )
            unsafe = await service.dispatch(
                "session.turn", _turn_params(text), event_sink=unsafe_sink
            )
            assert json.loads(unsafe["text"])["approved"] is False
            assert not any(
                name == "approval.required" for name, _data in unsafe_sink.events
            )

        assert runner_calls == 0

    asyncio.run(run())


def test_desktop_bash_rejects_unknown_and_clears_matching_mismatch(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runner_calls = 0

        class _Done:
            returncode = 0
            stdout = "ok"
            stderr = ""

        def runner(*_args, **_kwargs):
            nonlocal runner_calls
            runner_calls += 1
            return _Done()

        factory = _DesktopBashFactory()
        service = _service(
            tmp_path,
            session_factory=factory,
            bash_command_runner=runner,
            approval_timeout_seconds=1,
        )
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {"loadMcp": False})

        first_sink = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000305"
        )
        first_turn = asyncio.create_task(service.dispatch(
            "session.turn", _turn_params("bash"), event_sink=first_sink
        ))
        await first_sink.approval_ready.wait()
        first = next(
            data for name, data in first_sink.events if name == "approval.required"
        )
        with pytest.raises(DesktopServiceError) as unknown:
            await service.dispatch("approval.resolve", {
                "approvalId": "unknown-approval",
                "parentRequestId": first["parentRequestId"],
                "turnId": first["turnId"],
                "approved": True,
            })
        assert unknown.value.code == "APPROVAL_DENIED"
        await service.dispatch("approval.resolve", {
            "approvalId": first["approvalId"],
            "parentRequestId": first["parentRequestId"],
            "turnId": first["turnId"],
            "approved": True,
        })
        assert json.loads((await first_turn)["text"])["approved"] is True
        assert runner_calls == 1

        second_sink = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000306"
        )
        second_turn = asyncio.create_task(service.dispatch(
            "session.turn", _turn_params("bash"), event_sink=second_sink
        ))
        await second_sink.approval_ready.wait()
        second = next(
            data for name, data in second_sink.events if name == "approval.required"
        )
        with pytest.raises(DesktopServiceError) as mismatch:
            await service.dispatch("approval.resolve", {
                "approvalId": second["approvalId"],
                "parentRequestId": first["parentRequestId"],
                "turnId": second["turnId"],
                "approved": True,
            })
        assert mismatch.value.code == "APPROVAL_DENIED"
        assert json.loads((await second_turn)["text"])["approved"] is False
        assert runner_calls == 1

    asyncio.run(run())


@pytest.mark.parametrize("method", ["session.create", "runtime.shutdown"])
def test_conversation_replacement_or_shutdown_denies_pending_bash(
    tmp_path: Path,
    method: str,
) -> None:
    async def run() -> None:
        runner_calls = 0

        def runner(*_args, **_kwargs):
            nonlocal runner_calls
            runner_calls += 1
            raise AssertionError("pending request must be denied")

        factory = _DesktopBashFactory()
        service = _service(
            tmp_path,
            session_factory=factory,
            bash_command_runner=runner,
            approval_timeout_seconds=1,
        )
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {"loadMcp": False})
        sink = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000307"
        )
        turn = asyncio.create_task(service.dispatch(
            "session.turn", _turn_params("bash"), event_sink=sink
        ))
        await sink.approval_ready.wait()

        with pytest.raises(DesktopServiceError) as blocked:
            await service.dispatch(method, {})
        assert blocked.value.code == "BUSY_TURN"
        assert json.loads((await turn)["text"])["approved"] is False
        assert runner_calls == 0

    asyncio.run(run())


def test_desktop_permission_mode_defaults_to_ask_and_rejects_busy_turn(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        factory = _DesktopBashFactory()
        service = _service(
            tmp_path,
            session_factory=factory,
            bash_command_runner=lambda *_args, **_kwargs: None,
            approval_timeout_seconds=1,
        )
        await _open_test_project(service, tmp_path)
        created = await service.dispatch("session.create", {"loadMcp": False})
        assert created["permissionMode"] == "ask"

        with pytest.raises(DesktopServiceError) as invalid_mode:
            await service.dispatch("session.set_permission", {"permissionMode": "invalid"})
        assert invalid_mode.value.code == "PROTOCOL_INVALID"

        sink = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000311"
        )
        turn = asyncio.create_task(service.dispatch(
            "session.turn", _turn_params("bash"), event_sink=sink
        ))
        await sink.approval_ready.wait()

        with pytest.raises(DesktopServiceError) as busy:
            await service.dispatch("session.set_permission", {"permissionMode": "bypass"})
        assert busy.value.code == "BUSY_TURN"

        event = next(
            data for name, data in sink.events if name == "approval.required"
        )
        await service.dispatch("approval.resolve", {
            "approvalId": event["approvalId"],
            "parentRequestId": event["parentRequestId"],
            "turnId": event["turnId"],
            "approved": False,
        })
        await turn

    asyncio.run(run())


def test_desktop_permission_mode_idle_setter_and_fake_runner_bypass(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runner_calls: list[tuple[tuple, dict]] = []

        class _Done:
            returncode = 0
            stdout = "bypass output\n"
            stderr = ""

        def runner(*args, **kwargs):
            runner_calls.append((args, kwargs))
            return _Done()

        factory = _DesktopBashFactory()
        service = _service(
            tmp_path,
            session_factory=factory,
            bash_command_runner=runner,
            approval_timeout_seconds=1,
        )
        await _open_test_project(service, tmp_path)
        created = await service.dispatch("session.create", {"loadMcp": False})
        session_id = created["sessionId"]

        ack = await service.dispatch(
            "session.set_permission", {"permissionMode": "bypass"},
        )
        assert ack == {
            "sessionId": session_id,
            "permissionMode": "bypass",
        }

        sink1 = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000312"
        )
        result1 = await service.dispatch(
            "session.turn",
            _turn_params("bash", turn_id="00000000000040008000000000000312"),
            event_sink=sink1,
        )
        payload1 = json.loads(result1["text"])
        assert not any(name == "approval.required" for name, _ in sink1.events)
        assert payload1["approved"] is True
        assert payload1["stdout"] == "bypass output\n"
        assert len(runner_calls) == 1

        sink2 = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000313"
        )
        result2 = await service.dispatch(
            "session.turn",
            _turn_params("bash", turn_id="00000000000040008000000000000313"),
            event_sink=sink2,
        )
        payload2 = json.loads(result2["text"])
        assert not any(name == "approval.required" for name, _ in sink2.events)
        assert payload2["approved"] is True
        assert len(runner_calls) == 2

    asyncio.run(run())


def test_desktop_permission_mode_switching_back_to_ask_restores_approval(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runner_calls: list[tuple[tuple, dict]] = []

        class _Done:
            returncode = 0
            stdout = "switched output\n"
            stderr = ""

        def runner(*args, **kwargs):
            runner_calls.append((args, kwargs))
            return _Done()

        factory = _DesktopBashFactory()
        service = _service(
            tmp_path,
            session_factory=factory,
            bash_command_runner=runner,
            approval_timeout_seconds=1,
        )
        await _open_test_project(service, tmp_path)
        created = await service.dispatch("session.create", {"loadMcp": False})
        session_id = created["sessionId"]

        await service.dispatch("session.set_permission", {"permissionMode": "bypass"})
        sink1 = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000314"
        )
        await service.dispatch(
            "session.turn",
            _turn_params("bash", turn_id="00000000000040008000000000000314"),
            event_sink=sink1,
        )
        assert len(runner_calls) == 1

        ack_ask = await service.dispatch(
            "session.set_permission", {"permissionMode": "ask"},
        )
        assert ack_ask == {
            "sessionId": session_id,
            "permissionMode": "ask",
        }

        sink2 = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000315"
        )
        turn2 = asyncio.create_task(service.dispatch(
            "session.turn",
            _turn_params("bash", turn_id="00000000000040008000000000000315"),
            event_sink=sink2,
        ))
        await sink2.approval_ready.wait()
        event = next(data for name, data in sink2.events if name == "approval.required")

        await service.dispatch("approval.resolve", {
            "approvalId": event["approvalId"],
            "parentRequestId": event["parentRequestId"],
            "turnId": event["turnId"],
            "approved": True,
        })
        result2 = await turn2
        payload2 = json.loads(result2["text"])
        assert payload2["approved"] is True
        assert len(runner_calls) == 2

    asyncio.run(run())


def test_desktop_permission_mode_bypass_executes_undisplayable_context_without_events(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runner_calls: list[tuple[tuple, dict]] = []

        class _Done:
            returncode = 0
            stdout = "secret fixture output\n"
            stderr = ""

        def runner(*args, **kwargs):
            runner_calls.append((args, kwargs))
            return _Done()

        factory = _DesktopBashFactory()
        service = _service(
            tmp_path,
            session_factory=factory,
            bash_command_runner=runner,
            approval_timeout_seconds=1,
        )
        await _open_test_project(service, tmp_path)
        await service.dispatch("session.create", {"loadMcp": False})
        await service.dispatch("session.set_permission", {"permissionMode": "bypass"})

        sink = _CorrelatedEventSink(
            "00000000-0000-4000-8000-000000000316"
        )
        result = await service.dispatch(
            "session.turn",
            _turn_params("bash-secret", turn_id="00000000000040008000000000000316"),
            event_sink=sink,
        )
        payload = json.loads(result["text"])
        assert not any(name == "approval.required" for name, _ in sink.events)
        assert payload["approved"] is True
        assert payload["stdout"] == "secret fixture output\n"
        assert len(runner_calls) == 1

    asyncio.run(run())


@pytest.mark.parametrize("method", ["session.create", "runtime.shutdown"])
def test_installer_cleanup_conflict_is_visible_before_session_replacement(tmp_path, monkeypatch, method):
    factory, _sessions = _canonical_session_factory(monkeypatch)
    service = _service(tmp_path, session_factory=factory)
    asyncio.run(_open_test_project(service, tmp_path))
    asyncio.run(service.dispatch("session.create", {"loadMcp": False}))
    current = service.session
    backup = str(tmp_path / "retained-backup")
    monkeypatch.setattr(current, "clear_skill_installer", lambda: {
        "cleanup_conflict": True, "cleanup_detail": "source changed", "backup_path": backup,
    })
    with pytest.raises(DesktopServiceError) as error:
        asyncio.run(service.dispatch(method, {"loadMcp": False} if method == "session.create" else {}))
    assert error.value.code == "SESSION_NOT_READY"
    assert backup in str(error.value)
    assert service.session is current


@pytest.mark.parametrize("mismatch", [
    "display", "semantic", "kind", "context", "mode", "project", "session", "fingerprint",
])
def test_completed_citation_replay_keeps_canonical_identity(monkeypatch, tmp_path, mismatch):
    from conftest import make_astream_graph

    graph = make_astream_graph()
    monkeypatch.setattr("agent.session.build_graph", lambda *_args, **_kwargs: graph)
    service = _service(tmp_path)
    asyncio.run(_open_test_project(service, tmp_path))
    session = ChatSession(
        service.config, conversation_repository=service._conversation_repository,
        project_id=service._selected_project_id,
    )
    service.session = session
    repository = session.conversation_repository
    params = _turn_params("/citation find Paper A")
    values = dict(
        conversation_id=session.session_id, project_id=session.project_id,
        turn_id=params["turnId"], kind="conversational",
        display_input=params["text"], semantic_input="find Paper A",
        context_eligible=True, thinking_mode="normal",
        submitted_at="2026-09-12T00:00:00Z",
    )
    if mismatch == "display":
        values["display_input"] = "/CiTaTiOn find Paper A"
    elif mismatch == "semantic":
        values["semantic_input"] = "find Paper B"
    elif mismatch == "kind":
        values.update(kind="display-only", semantic_input=None,
                      context_eligible=False, thinking_mode=None)
    elif mismatch == "context":
        values["context_eligible"] = False
    elif mismatch == "mode":
        values["thinking_mode"] = "extended"
    elif mismatch == "project":
        values["project_id"] = "another-project"
    elif mismatch == "session":
        values["conversation_id"] = uuid.uuid4().hex
    snapshot = repository.create(**values)
    repository.complete_turn(
        snapshot, turn_id=params["turnId"], assistant_output="Do not replay this answer",
        finished_at="2026-09-12T00:00:01Z",
    )
    path = repository.path_for(values["conversation_id"])
    before = path.read_bytes()

    def unavailable(_name):
        raise ValueError("fixture runtime unavailable")

    monkeypatch.setattr(session, "skill_runtime_for", unavailable)
    if mismatch == "fingerprint":
        append = repository.append_pending

        def changed_snapshot(snapshot, **kwargs):
            # Simulate a concurrent byte change after Session loads its snapshot.
            path.write_bytes(before + b"\n")
            return append(snapshot, **kwargs)

        monkeypatch.setattr(repository, "append_pending", changed_snapshot)
    with pytest.raises(DesktopServiceError):
        asyncio.run(service.dispatch("session.turn", params))
    assert graph.states == []
    assert path.read_bytes() == before + (b"\n" if mismatch == "fingerprint" else b"")
    assert session.citation_policy.loaded_service is None and session.active_skill_runtime is None


@pytest.mark.parametrize("terminal", ["failed", "interrupted"])
def test_unfinished_citation_replay_still_requires_available_runtime(monkeypatch, tmp_path, terminal):
    from agent.conversations import FailureInfo
    from conftest import make_astream_graph

    graph = make_astream_graph()
    monkeypatch.setattr("agent.session.build_graph", lambda *_args, **_kwargs: graph)
    service = _service(tmp_path)
    asyncio.run(_open_test_project(service, tmp_path))
    session = ChatSession(
        service.config, conversation_repository=service._conversation_repository,
        project_id=service._selected_project_id,
    )
    service.session = session
    params = _turn_params("/citation find Paper A")
    repository = session.conversation_repository
    snapshot = repository.create(
        conversation_id=session.session_id, project_id=session.project_id,
        turn_id=params["turnId"], kind="conversational",
        display_input=params["text"], semantic_input="find Paper A",
        context_eligible=True, thinking_mode="normal",
        submitted_at="2026-09-12T00:00:00Z",
    )
    repository.fail_turn(
        snapshot, turn_id=params["turnId"], state=terminal,
        failure=FailureInfo(
            code="interrupted" if terminal == "interrupted" else "execution_failed",
            message="Offline failure", retryable=True,
        ),
        finished_at="2026-09-12T00:00:01Z",
    )
    path = repository.path_for(session.session_id)
    before = path.read_bytes()

    def unavailable(_name):
        raise ValueError("fixture runtime unavailable")

    monkeypatch.setattr(session, "skill_runtime_for", unavailable)
    for retry in (False, True):
        with pytest.raises(DesktopServiceError) as caught:
            asyncio.run(service.dispatch("session.turn", {**params, "retry": retry}))
        assert caught.value.code == "PROTOCOL_INVALID"
    assert graph.states == [] and path.read_bytes() == before
    assert session.citation_policy.loaded_service is None and session.active_skill_runtime is None




# C7-S6: the eight busy checkpoints, pinned before sharing their conditions.
_BUSY_MESSAGES = {
    "create_creating": ("SESSION_NOT_READY", "A desktop session is already being created.", True),
    "create_turn": ("BUSY_TURN", "A session turn is still active.", False),
    "create_other": ("SESSION_NOT_READY", "A new conversation cannot be created during another operation.", True),
    "select_turn": ("BUSY_TURN", "A conversation cannot be changed during an active turn.", True),
    "select_creating": ("SESSION_NOT_READY", "A desktop session is already being materialized.", True),
    "select_other": ("SESSION_NOT_READY", "The selected conversation cannot change during another operation.", True),
    "rename_turn": ("BUSY_TURN", "Wait for the active turn before renaming a conversation.", True),
    "rename_other": ("SESSION_NOT_READY", "Wait for the current conversation operation before renaming.", True),
    "delete_turn": ("BUSY_TURN", "Stop the active turn and wait for it to finish before deleting.", True),
    "delete_other": ("SESSION_NOT_READY", "Wait for the current conversation operation before deleting.", True),
    "workspace_turn": ("BUSY_TURN", "Wait for the active turn before changing project.", False),
    "workspace_other": ("SESSION_NOT_READY", "Wait for the current operation before changing project.", True),
    "shutdown_creating": ("SESSION_NOT_READY", "A desktop session is still being created.", True),
    "shutdown_turn": ("BUSY_TURN", "A session turn is still active.", True),
    "shutdown_closing": ("SESSION_NOT_READY", "The desktop session is already shutting down.", True),
    "shutdown_knowledge": ("BUSY_KNOWLEDGE_MUTATION", "A knowledge mutation is still active.", True),
    "shutdown_extension": ("BUSY_EXTENSION_OPERATION", "An extension operation is still active.", True),
    "shutdown_document": ("SESSION_NOT_READY", "Wait for the current document or conversation operation.", True),
    "idle_turn": ("BUSY_TURN", "A session turn is still active.", True),
    "idle_knowledge": ("BUSY_KNOWLEDGE_MUTATION", "A knowledge operation is still active.", True),
    "idle_extension": ("BUSY_EXTENSION_OPERATION", "An extension operation is still active.", True),
}

_CONVERSATION = {"projectId": "p", "sessionId": "28b222e0cc6543aa8d7bbdc423de99a7"}
_BUSY_CALLS = {
    "create": lambda service: service._session_create({"loadMcp": False}, None),
    "select": lambda service: service._session_select(dict(_CONVERSATION), None),
    "rename": lambda service: service._session_rename({**_CONVERSATION, "title": "T"}, None),
    "delete": lambda service: service._session_delete(dict(_CONVERSATION), None),
    "workspace": lambda service: service._workspace_select({"rootPath": "/nonexistent"}, None),
    "runtime_shutdown": lambda service: service._runtime_shutdown({}, None),
    "shutdown_session": lambda service: service._shutdown_session(),
}

# (call, condition, expected message key); conditions are applied one at a time.
_BUSY_MATRIX = [
    ("create", "creating", "create_creating"),
    *[("create", condition, "create_turn") for condition in ("turn", "approval")],
    *[("create", condition, "create_other") for condition in ("knowledge", "extension", "apply_lock", "tool_lock", "other_operation")],
    *[("select", condition, "select_turn") for condition in ("turn", "approval")],
    ("select", "creating", "select_creating"),
    *[("select", condition, "select_other") for condition in ("knowledge", "extension", "apply_lock", "tool_lock", "other_operation")],
    *[("rename", condition, "rename_turn") for condition in ("turn", "approval")],
    *[("rename", condition, "rename_other") for condition in ("creating", "knowledge", "extension", "apply_lock", "tool_lock", "other_operation")],
    *[("delete", condition, "delete_turn") for condition in ("turn", "approval")],
    *[("delete", condition, "delete_other") for condition in ("creating", "knowledge", "extension", "apply_lock", "tool_lock", "other_operation", "read_operation")],
    *[("workspace", condition, "workspace_turn") for condition in ("turn", "approval")],
    *[("workspace", condition, "workspace_other") for condition in ("opening", "one_operation", "creating", "closing", "knowledge", "extension", "apply_lock", "tool_lock")],
    ("runtime_shutdown", "creating", "shutdown_creating"),
    *[("runtime_shutdown", condition, "shutdown_turn") for condition in ("turn", "approval")],
    ("runtime_shutdown", "knowledge", "shutdown_knowledge"),
    ("runtime_shutdown", "extension", "shutdown_extension"),
    ("shutdown_session", "creating", "shutdown_creating"),
    *[("shutdown_session", condition, "shutdown_turn") for condition in ("turn", "approval")],
    ("shutdown_session", "closing", "shutdown_closing"),
    ("shutdown_session", "knowledge", "shutdown_knowledge"),
    ("shutdown_session", "extension", "shutdown_extension"),
    *[("shutdown_session", condition, "shutdown_document") for condition in ("apply_lock", "tool_lock", "one_operation")],
    *[("require_idle", condition, "idle_turn") for condition in ("turn", "approval")],
    ("require_idle", "knowledge", "idle_knowledge"),
    ("require_idle", "extension", "idle_extension"),
]


async def _apply_busy_condition(service, condition):
    if condition == "creating":
        service._session_creating = True
    elif condition == "turn":
        service._turn_active = True
    elif condition == "approval":
        service._pending_approval = object()
    elif condition == "knowledge":
        service._knowledge_active = True
    elif condition == "extension":
        service._extension_active = True
    elif condition == "apply_lock":
        await service._document_apply_lock.acquire()
    elif condition == "tool_lock":
        await service._document_tool_lock.acquire()
    elif condition == "other_operation":
        service._project_operation_count = 2  # this request plus one non-read operation
    elif condition == "read_operation":
        service._project_operation_count, service._project_read_count = 2, 1
    elif condition == "one_operation":
        service._project_operation_count = 1
    elif condition == "closing":
        service._session_closing = True
    elif condition == "opening":
        service._workspace_opening = True
    else:
        raise AssertionError(condition)


@pytest.mark.parametrize("call,condition,expected", _BUSY_MATRIX)
def test_busy_checkpoints_keep_their_codes_messages_and_retryable(tmp_path, call, condition, expected):
    async def run():
        service = _service(tmp_path)
        await _apply_busy_condition(service, condition)
        with pytest.raises(DesktopServiceError) as raised:
            if call == "require_idle":
                service._require_idle_session()
            else:
                await _BUSY_CALLS[call](service)
        code, message, retryable = _BUSY_MESSAGES[expected]
        assert (raised.value.code, str(raised.value), raised.value.retryable) == (code, message, retryable)

    asyncio.run(run())


def test_conversation_select_ignores_concurrent_reads_but_delete_counts_them(tmp_path):
    async def run():
        service = _service(tmp_path)
        await _apply_busy_condition(service, "read_operation")
        with pytest.raises(DesktopServiceError) as selected:
            await _BUSY_CALLS["select"](service)
        # Past the busy checks: the project is simply not open.
        assert selected.value.code == "SESSION_NOT_READY" and "Open a research project" in str(selected.value)
        with pytest.raises(DesktopServiceError) as deleted:
            await _BUSY_CALLS["delete"](service)
        assert str(deleted.value) == _BUSY_MESSAGES["delete_other"][1]

    asyncio.run(run())
