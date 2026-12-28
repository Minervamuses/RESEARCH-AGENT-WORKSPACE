"""Focused tests for authoritative desktop turn results delivered by the terminal result."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest

from agent.config import AgentConfig
from agent.desktop.service import DesktopService, DesktopServiceError
from agent.turns.results import TurnOutcome
from desktop_support import submission
from writing_support import _desk


class _AnswerSession:
    def __init__(self, text: str) -> None:
        self.session_id = "00000000000040008000000000000021"
        self.text = text
        self.thinking_mode = "normal"
        self.loaded_skills = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.blocked = False
        self.error: Exception | None = None
        self.validation_errors: list[str] = []

    async def turn_outcome(
        self,
        _text: str,
        *,
        display_input: str | None = None,
        turn_id: str | None = None,
        skill_name: str | None = None,
        retry: bool = False,
        options=None,
        skill_references=(),
        submitted_context=None,
    ) -> TurnOutcome:
        del display_input, skill_name, retry, options
        assert turn_id is not None
        self.started.set()
        if self.blocked:
            await self.release.wait()
        if self.error is not None:
            raise self.error
        return TurnOutcome(
            text=self.text,
            validation_errors=self.validation_errors,
            turn_id=turn_id,
            turn_number=1,
            state="completed",
            accepted=True,
            persisted=True,
        )


def _turn_params(text: str) -> dict[str, object]:
    return {"text": text, "turnId": uuid.uuid4().hex, "retry": False}


async def _service(tmp_path: Path, session: _AnswerSession) -> DesktopService:
    service = DesktopService(
        original_cwd=tmp_path,
        environ={
            "CONDA_DEFAULT_ENV": "app",
            "CONDA_PREFIX": "/conda/envs/app",
        },
        config=AgentConfig(
            persist_dir=str(tmp_path / "store"),
            extension_dropin_dir=str(tmp_path / "dropin"),
            extension_state_dir=str(tmp_path / "extensions"),
        ),
    )
    preview = await service.dispatch("workspace.select", {"rootPath": str(tmp_path), "action": "inspect"})
    await service.dispatch("workspace.select", {
        "rootPath": str(tmp_path), "action": "initialize",
        "historyDirectory": preview["historyDirectory"],
        "expectedFingerprint": preview["researchFingerprint"],
    })
    service.session = session  # type: ignore[assignment]
    return service


def test_answer_is_delivered_only_by_the_final_terminal_result(tmp_path: Path) -> None:
    async def run() -> None:
        session = _AnswerSession("final answer")
        session.blocked = True
        service = await _service(tmp_path, session)
        events: list[tuple[str, dict]] = []

        task = asyncio.create_task(
            service.dispatch(
                "session.turn",
                submission(service, _turn_params("question")),
                event_sink=lambda name, data: events.append((name, data)),
            )
        )
        await session.started.wait()
        assert events == []

        session.release.set()
        result = await task

        assert events == []
        assert result["text"] == "final answer"

    asyncio.run(run())


def test_unicode_answer_is_returned_whole_without_answer_events(tmp_path: Path) -> None:
    text = "a" * 16_383 + "🙂" + "b" * 16_383 + "終"
    session = _AnswerSession(text)
    service = asyncio.run(_service(tmp_path, session))
    events: list[tuple[str, dict]] = []

    result = asyncio.run(
        service.dispatch(
            "session.turn",
            submission(service, _turn_params("question")),
            event_sink=lambda name, data: events.append((name, data)),
        )
    )

    assert events == []
    assert result["text"] == text


def test_answer_past_the_old_single_item_limit_is_returned_whole(
    tmp_path: Path,
) -> None:
    text = '中文🙂\n"quoted"\\path\n' + "x" * 2_100_000
    session = _AnswerSession(text)
    service = asyncio.run(_service(tmp_path, session))
    events: list[tuple[str, dict]] = []

    result = asyncio.run(
        service.dispatch(
            "session.turn",
            submission(service, _turn_params("question")),
            event_sink=lambda name, data: events.append((name, data)),
        )
    )

    assert result["text"] == text
    assert events == []


def test_failed_answer_emits_no_answer_events(tmp_path: Path) -> None:
    failing = _AnswerSession("unused")
    failing.error = RuntimeError("provider payload must stay private")
    failing_service = asyncio.run(_service(tmp_path, failing))
    failed_events: list[tuple[str, dict]] = []

    with pytest.raises(DesktopServiceError) as raised:
        asyncio.run(
            failing_service.dispatch(
                "session.turn",
                submission(failing_service, _turn_params("question")),
                event_sink=lambda name, data: failed_events.append((name, data)),
            )
        )
    assert raised.value.code == "INTERNAL_ERROR"
    assert failed_events == []
    assert "provider payload" not in str(raised.value)


@pytest.mark.parametrize(
    ("text", "validation_errors"),
    [
        ("x" * 2_097_152, []),
        ("\u0000" * 350_000, []),
        ("x" * 1_600_000, ["e" * 4_096] * 128),
    ],
)
def test_complete_success_preserves_escaped_text_and_bounded_metadata(
    tmp_path: Path,
    text: str,
    validation_errors: list[str],
) -> None:
    session = _AnswerSession(text)
    session.validation_errors = validation_errors
    service = asyncio.run(_service(tmp_path, session))
    events: list[tuple[str, dict]] = []

    result = asyncio.run(
        service.dispatch(
            "session.turn",
            submission(service, _turn_params("question")),
            event_sink=lambda name, data: events.append((name, data)),
        )
    )

    assert result["text"] == text
    assert result["validationErrors"] == validation_errors
    assert events == []


def test_answer_does_not_call_the_event_sink(
    tmp_path: Path,
) -> None:
    session = _AnswerSession("authoritative")
    service = asyncio.run(_service(tmp_path, session))
    calls = 0

    def broken_sink(_name: str, _data: dict) -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("closed event channel")

    result = asyncio.run(
        service.dispatch(
            "session.turn",
            submission(service, _turn_params("question")),
            event_sink=broken_sink,
        )
    )

    assert result["text"] == "authoritative"
    assert calls == 0


def test_cancelled_turn_emits_no_answer_events(tmp_path: Path) -> None:
    async def run() -> None:
        session = _AnswerSession("must stay hidden")
        session.blocked = True
        service = await _service(tmp_path, session)
        events: list[tuple[str, dict]] = []

        task = asyncio.create_task(
            service.dispatch(
                "session.turn",
                submission(service, _turn_params("question")),
                event_sink=lambda name, data: events.append((name, data)),
            )
        )
        await session.started.wait()
        task.cancel()
        with pytest.raises(DesktopServiceError) as raised:
            await task

        assert raised.value.code == "TURN_CANCELLED"
        assert raised.value.details["state"] is None
        assert raised.value.details["accepted"] is False
        assert raised.value.details["persisted"] is False
        assert events == []
        assert service._turn_active is False

    asyncio.run(run())


@pytest.mark.parametrize(
    ("status_code", "expected_code", "retryable"),
    [
        (429, "PROVIDER_RATE_LIMITED", True),
        (503, "PROVIDER_REQUEST_FAILED", True),
        (400, "PROVIDER_REQUEST_FAILED", False),
    ],
)
def test_provider_http_failures_are_safe_and_bounded(
    tmp_path: Path,
    status_code: int,
    expected_code: str,
    retryable: bool,
) -> None:
    class ProviderFailure(RuntimeError):
        model_provider = "fixture"

        def __init__(self) -> None:
            super().__init__("raw provider payload with private headers")
            self.status_code = status_code

    session = _AnswerSession("unused")
    session.error = ProviderFailure()
    service = asyncio.run(_service(tmp_path, session))
    events: list[tuple[str, dict]] = []

    with pytest.raises(DesktopServiceError) as raised:
        asyncio.run(
            service.dispatch(
                "session.turn",
                submission(service, _turn_params("preserve this draft")),
                event_sink=lambda name, data: events.append((name, data)),
            )
        )

    assert raised.value.code == expected_code
    assert raised.value.retryable is retryable
    assert "raw provider" not in str(raised.value)
    assert events == []


def test_unexpected_turn_failure_reports_a_logged_incident(
    tmp_path: Path, caplog,
) -> None:
    import logging
    import re

    from agent import diagnostics

    failing = _AnswerSession("unused")
    failing.error = AttributeError("private provider payload")
    service = asyncio.run(_service(tmp_path, failing))
    diagnostics.install_diagnostic_log(
        "desktop-backend", echo_stderr=False,
        env={"AGENT_LOG_DIR": str(tmp_path / "logs")},
    )
    try:
        with caplog.at_level(logging.ERROR, logger="agent.desktop.service"):
            with pytest.raises(DesktopServiceError) as raised:
                asyncio.run(service.dispatch(
                    "session.turn", submission(service, _turn_params("question")), event_sink=None,
                ))
        for handler in logging.getLogger().handlers:
            handler.flush()
        log_text = (tmp_path / "logs" / "desktop-backend.log").read_text("utf-8")
    finally:
        diagnostics.uninstall_diagnostic_log()

    message = str(raised.value)
    match = re.fullmatch(
        r"The desktop backend encountered an internal error\. "
        r"\(incident ([0-9a-f]{8}); AttributeError; details in (.+)\)",
        message,
    )
    assert match is not None
    assert match.group(2) == str(tmp_path / "logs" / "desktop-backend.log")
    assert "private provider payload" not in message
    assert raised.value.code == "INTERNAL_ERROR"
    assert f"incident {match.group(1)}" in log_text and "Traceback" in log_text


def test_desktop_reuses_an_incident_the_session_already_logged(
    tmp_path: Path, caplog,
) -> None:
    import logging

    from agent.diagnostics import attach_incident

    error = RuntimeError("already logged by the session")
    incident, _new = attach_incident(error)
    failing = _AnswerSession("unused")
    failing.error = error
    service = asyncio.run(_service(tmp_path, failing))

    with caplog.at_level(logging.WARNING, logger="agent.desktop.service"):
        with pytest.raises(DesktopServiceError) as raised:
            asyncio.run(service.dispatch(
                "session.turn", submission(service, _turn_params("question")), event_sink=None,
            ))

    assert f"(incident {incident}; RuntimeError)" in str(raised.value)
    records = [r for r in caplog.records if incident in r.getMessage()]
    assert len(records) == 1 and records[0].exc_info is None


def test_self_explanatory_failures_carry_no_incident(tmp_path: Path) -> None:
    failing = _AnswerSession("unused")
    failing.error = RuntimeError("OPENROUTER_API_KEY is not set")
    service = asyncio.run(_service(tmp_path, failing))

    with pytest.raises(DesktopServiceError) as raised:
        asyncio.run(service.dispatch(
            "session.turn", submission(service, _turn_params("question")), event_sink=None,
        ))

    assert raised.value.code == "OPENROUTER_NOT_CONFIGURED"
    assert str(raised.value) == "OpenRouter is not configured."


def test_a_finished_writing_turn_is_returned_again_without_running_or_proposing(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        desk = await _desk(tmp_path, monkeypatch)
        desk.model.script = [[("propose_requirements", {"stated": ["讀者是大學部學生"], "inferred": []})], "整理好了。"]
        context = await desk.context("整理", desk.a, action={"kind": "propose"})
        turn_id = uuid.uuid4().hex
        await desk.send("整理", context=context, turn_id=turn_id)
        first = desk.result
        assert first["writingProposal"] == {"stated": ["讀者是大學部學生"], "inferred": []}
        calls = len(desk.model.calls)
        await desk.send("整理", context=context, turn_id=turn_id, retry=True)
        assert len(desk.model.calls) == calls and len(desk.turns()) == 1
        # The answer is history now; the proposal belonged to the run that made it.
        assert desk.result["text"] == first["text"] and "writingProposal" not in desk.result

    asyncio.run(run())
