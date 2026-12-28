"""NDJSON server concurrency and stdout-discipline tests."""

from __future__ import annotations

import asyncio
import io
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from desktop_support import submitted_context
from agent.conversations.packing import pack_context
from agent.desktop.protocol import PROTOCOL_VERSION, ProtocolError, parse_line
from agent.desktop.server import DesktopServer, ProtocolWriter
from agent.desktop.service import DesktopService


def _request(request_id: str, method: str, params: dict[str, Any]) -> bytes:
    return (
        json.dumps(
            {
                "protocolVersion": PROTOCOL_VERSION,
                "messageType": "request",
                "requestId": request_id,
                "method": method,
                "params": params,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


async def _serve(service: Any, *lines: bytes) -> list[dict[str, Any]]:
    """Run the server until every request has its result, then close stdin as the app does."""
    output = io.StringIO()
    reader = asyncio.StreamReader()
    running = asyncio.create_task(DesktopServer(service, ProtocolWriter(output)).run(reader))
    for line in lines:
        reader.feed_data(line)
    wanted = {json.loads(line)["requestId"] for line in lines if b'"requestId"' in line}
    async with asyncio.timeout(10):
        while not wanted <= {
            message.get("requestId") for message in map(json.loads, output.getvalue().splitlines())
            if message["messageType"] == "result"
        }:
            await asyncio.sleep(0.001)
        reader.feed_eof()
        assert await running == 0
    return _messages(output)


class _Service:
    def begin_close(self) -> None:
        pass

    async def close(self) -> None:
        pass


def _turn_params(text: str, request_id: str) -> dict[str, Any]:
    """Build a protocol-valid logical turn identifier for a fixture request."""
    return {
        "text": text,
        "turnId": request_id.replace("-", ""),
        "retry": False,
        "submittedContext": pack_context(submitted_context()),
    }


def _messages(output: io.StringIO) -> list[dict[str, Any]]:
    """Every line must parse alone."""
    lines = output.getvalue().splitlines()
    assert lines
    return [parse_line(line) for line in lines]


def test_malformed_input_does_not_stop_later_requests(
    tmp_path: Path,
) -> None:
    async def run() -> list[dict[str, Any]]:
        service = DesktopService(
            original_cwd=tmp_path,
            environ={
                "CONDA_DEFAULT_ENV": "app",
                "CONDA_PREFIX": "/conda/envs/app",
            },
        )
        return await _serve(
            service,
            b"{not-json}\n",
            _request(
                "00000000-0000-4000-8000-000000000201",
                "runtime.diagnostics",
                {},
            ),
        )

    messages = asyncio.run(run())

    assert messages[0]["event"] == "backend.ready"
    assert any(
        message.get("event") == "backend.protocol_error" for message in messages
    )
    diagnostics = next(
        message
        for message in messages
        if message.get("requestId")
        == "00000000-0000-4000-8000-000000000201"
        and message["messageType"] == "result"
    )
    assert diagnostics["ok"] is True
    assert diagnostics["data"]["openRouterConfigured"] is False


class _ConcurrentService(_Service):
    def __init__(self) -> None:
        self.turn_started = asyncio.Event()
        self.release_turn = asyncio.Event()

    async def dispatch(self, method, params, *, event_sink=None):
        if method == "session.turn":
            self.turn_started.set()
            if event_sink is not None:
                event_sink("stage.changed", {"stage": "agent"})
            await self.release_turn.wait()
            return {
                "sessionId": "session-1",
                "turnId": params["turnId"],
                "turnNumber": 1,
                "state": "completed",
                "accepted": True,
                "persisted": True,
                "text": "多行\nUnicode 回答：" + "界" * 20_000,
                "validationErrors": [],
                "toolSummaries": [],
            }
        if method == "session.set_thinking":
            assert self.turn_started.is_set()
            self.release_turn.set()
            return {"ready": True}
        raise AssertionError(method)


def test_reader_accepts_status_while_turn_is_active_and_lines_never_interleave() -> None:
    async def run() -> list[dict[str, Any]]:
        service = _ConcurrentService()
        return await _serve(
            service,
            _request(
                "00000000-0000-4000-8000-000000000203",
                "session.turn",
                _turn_params(
                    "請回答", "00000000-0000-4000-8000-000000000203"
                ),
            ),
            _request(
                "00000000-0000-4000-8000-000000000204",
                "session.set_thinking",
                {"mode": "normal"},
            ),
        )

    messages = asyncio.run(run())

    turn_result = next(
        message
        for message in messages
        if message.get("requestId")
        == "00000000-0000-4000-8000-000000000203"
        and message["messageType"] == "result"
    )
    status_result = next(
        message
        for message in messages
        if message.get("requestId")
        == "00000000-0000-4000-8000-000000000204"
        and message["messageType"] == "result"
    )
    assert messages.index(status_result) < messages.index(turn_result)
    assert turn_result["data"]["text"].startswith("多行\nUnicode")
    assert "界" * 100 in turn_result["data"]["text"]
    for request_id in {message["requestId"] for message in messages if "requestId" in message}:
        sequences = [
            message["sequence"] for message in messages
            if message.get("requestId") == request_id and message["messageType"] == "event"
        ]
        assert sequences == list(range(1, len(sequences) + 1)) and sequences


class _ApprovalRelayService(_Service):
    def __init__(self) -> None:
        self.staged = asyncio.Event()
        self.released = asyncio.Event()

    async def dispatch(self, method, params, *, event_sink=None):
        if method == "session.turn":
            assert event_sink is not None
            parent_request_id = event_sink.request_id
            turn_id = params["turnId"]
            event_sink("approval.required", {
                "approvalId": "approval-server-1",
                "parentRequestId": parent_request_id,
                "turnId": turn_id,
                "command": "printf fixture",
                "description": "Exercise the bounded relay.",
                "executionTimeoutSeconds": 5,
                "createdAt": "2026-08-28T04:00:00.000Z",
                "expiresAt": "2026-08-28T04:01:00.000Z",
            })
            self.staged.set()
            await self.released.wait()
            return {
                "sessionId": "session-1",
                "turnId": turn_id,
                "state": "completed",
                "accepted": True,
                "persisted": True,
                "text": "approved through relay",
                "validationErrors": [],
                "toolSummaries": [],
            }
        if method == "approval.resolve":
            await self.staged.wait()
            assert params == {
                "approvalId": "approval-server-1",
                "parentRequestId": "00000000-0000-4000-8000-000000000212",
                "turnId": "00000000000040008000000000000212",
                "approved": True,
            }
            self.released.set()
            return {"approvalId": "approval-server-1", "approved": True}
        raise AssertionError(method)


def test_server_correlates_and_relays_approval_while_parent_turn_is_pending() -> None:
    turn_id = "00000000-0000-4000-8000-000000000212"
    resolve_id = "00000000-0000-4000-8000-000000000213"

    async def run() -> list[dict[str, Any]]:
        return await _serve(
            _ApprovalRelayService(),
            _request(turn_id, "session.turn", _turn_params("approve", turn_id)),
            _request(resolve_id, "approval.resolve", {
                "approvalId": "approval-server-1",
                "parentRequestId": turn_id,
                "turnId": "00000000000040008000000000000212",
                "approved": True,
            }),
        )

    messages = asyncio.run(run())
    approval_event = next(
        message
        for message in messages
        if message.get("event") == "approval.required"
    )
    resolve_result = next(
        message
        for message in messages
        if message.get("requestId") == resolve_id
        and message.get("messageType") == "result"
    )
    turn_result = next(
        message
        for message in messages
        if message.get("requestId") == turn_id
        and message.get("messageType") == "result"
    )
    assert approval_event["requestId"] == turn_id
    assert approval_event["data"]["parentRequestId"] == turn_id
    assert messages.index(approval_event) < messages.index(resolve_result)
    assert messages.index(resolve_result) < messages.index(turn_result)
    assert resolve_result["data"] == {
        "approvalId": "approval-server-1",
        "approved": True,
    }


class _DurableLocalCommandService(_Service):
    def __init__(self) -> None:
        self.turn_calls = 0

    async def dispatch(self, method, params, *, event_sink=None):
        if method == "session.turn":
            self.turn_calls += 1
            assert params["retry"] is False
            return {
                "sessionId": "session-1",
                "turnId": params["turnId"],
                "turnNumber": 1,
                "state": "completed",
                "accepted": True,
                "persisted": True,
                "text": "Available commands: /help",
                "validationErrors": [],
                "toolSummaries": [],
                "responseKind": "command",
            }
        raise AssertionError(method)


def test_local_command_result_is_a_durable_completed_turn() -> None:
    request_id = "00000000-0000-4000-8000-000000000215"

    async def run() -> tuple[_DurableLocalCommandService, list[dict[str, Any]]]:
        service = _DurableLocalCommandService()
        messages = await _serve(
            service,
            _request(
                request_id,
                "session.turn",
                _turn_params("/help", request_id),
            )
        )
        return service, messages

    service, messages = asyncio.run(run())
    result = next(
        message
        for message in messages
        if message.get("requestId") == request_id
        and message.get("messageType") == "result"
    )
    assert service.turn_calls == 1
    assert result["ok"] is True
    assert result["data"] == {
        "sessionId": "session-1",
        "turnId": "00000000000040008000000000000215",
        "turnNumber": 1,
        "state": "completed",
        "accepted": True,
        "persisted": True,
        "text": "Available commands: /help",
        "validationErrors": [],
        "toolSummaries": [],
        "responseKind": "command",
    }


class _LifecycleFailureService(_Service):
    async def dispatch(self, method, params, *, event_sink=None):
        if method == "session.turn":
            raise ProtocolError(
                "PROVIDER_REQUEST_FAILED",
                "Provider request failed.",
                retryable=True,
                details={
                    "turnId": params["turnId"],
                    "state": "failed",
                    "accepted": True,
                    "persisted": True,
                },
            )
        raise AssertionError(method)


def test_session_turn_failure_preserves_exact_durable_lifecycle_details() -> None:
    request_id = "00000000-0000-4000-8000-000000000216"

    async def run() -> list[dict[str, Any]]:
        return await _serve(
            _LifecycleFailureService(),
            _request(
                request_id,
                "session.turn",
                _turn_params("fail", request_id),
            )
        )

    messages = asyncio.run(run())
    result = next(
        message
        for message in messages
        if message.get("requestId") == request_id
        and message.get("messageType") == "result"
    )
    assert result == {
        "protocolVersion": 1,
        "messageType": "result",
        "requestId": request_id,
        "ok": False,
        "error": {
            "code": "PROVIDER_REQUEST_FAILED",
            "message": "Provider request failed.",
            "retryable": True,
            "details": {
                "turnId": "00000000000040008000000000000216",
                "state": "failed",
                "accepted": True,
                "persisted": True,
            },
        },
    }


def test_duplicate_request_id_reports_process_error_without_second_result(
    tmp_path: Path,
) -> None:
    request_id = "00000000-0000-4000-8000-000000000206"

    async def run() -> list[dict[str, Any]]:
        output = io.StringIO()
        service = DesktopService(original_cwd=tmp_path)
        return await _serve(
            service,
            _request(request_id, "runtime.diagnostics", {}),
            _request(request_id, "runtime.diagnostics", {}),
        )

    messages = asyncio.run(run())

    results = [
        message
        for message in messages
        if message.get("requestId") == request_id
        and message["messageType"] == "result"
    ]
    assert len(results) == 1
    assert any(
        message.get("event") == "backend.protocol_error"
        and "Duplicate requestId" in message["data"]["message"]
        for message in messages
    )


class _InvalidResultService(_Service):
    async def dispatch(self, method, _params, *, event_sink=None):
        if method == "runtime.diagnostics":
            return {}
        if method == "session.turn":
            return {
                "sessionId": "session-1",
                "turnId": _params["turnId"],
                "state": "completed",
                "accepted": True,
                "persisted": True,
                "text": "shape-invalid result",
                "validationErrors": [],
                "toolSummaries": [],
            }
        raise AssertionError(method)


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("runtime.diagnostics", {}),
        (
            "session.turn",
            _turn_params(
                "oversized answer", "00000000-0000-4000-8000-000000000208"
            ),
        ),
    ],
)
def test_invalid_success_payload_becomes_exactly_one_failure_result(
    method: str, params: dict[str, Any]
) -> None:
    request_id = "00000000-0000-4000-8000-000000000208"

    async def run() -> list[dict[str, Any]]:
        return await _serve(_InvalidResultService(), _request(request_id, method, params))

    messages = asyncio.run(run())
    results = [
        message
        for message in messages
        if message.get("requestId") == request_id
        and message.get("messageType") == "result"
    ]
    assert len(results) == 1
    assert results[0]["ok"] is False
    assert results[0]["error"]["code"] == "PROTOCOL_INVALID"


class _LargeAnswerService(_Service):
    def __init__(self, answer: str) -> None:
        self.answer = answer

    async def dispatch(self, method, params, *, event_sink=None):
        if method == "session.turn":
            return {
                "sessionId": "session-1",
                "turnId": params["turnId"],
                "turnNumber": 1,
                "state": "completed",
                "accepted": True,
                "persisted": True,
                "text": self.answer,
                "validationErrors": [],
                "toolSummaries": [],
            }
        if method == "session.transcript":
            return {
                "projectId": params["projectId"],
                "sessionId": params["sessionId"],
                "status": "ready",
                "issue": None,
                "items": [{
                    "turnId": "00000000000040008000000000000218",
                    "turnNumber": 1,
                    "kind": "conversational",
                    "state": "completed",
                    "timestamp": "2026-09-05T00:00:00Z",
                    "userText": "question",
                    "assistantText": self.answer,
                    "failureCode": None,
                    "failureMessage": None,
                    "failureRetryable": None,
                    "toolActivities": [],
                }],
                "total": 1,
                "offset": params.get("offset", 0),
                "limit": params.get("limit", 20),
                "hasMore": False,
            }
        raise AssertionError(method)


def test_large_complete_answer_is_written_as_one_result() -> None:
    request_id = "00000000-0000-4000-8000-000000000218"
    answer = "完整 Unicode 回答🙂\n" + "界" * 750_000

    async def run() -> list[dict[str, Any]]:
        return await _serve(
            _LargeAnswerService(answer),
            _request(
                request_id,
                "session.turn",
                _turn_params("large answer", request_id),
            )
        )

    messages = asyncio.run(run())
    result = next(
        message
        for message in messages
        if message.get("requestId") == request_id
        and message.get("messageType") == "result"
    )
    assert result["ok"] is True
    assert result["data"]["text"] == answer


def test_large_transcript_answer_is_written_whole() -> None:
    request_id = "00000000-0000-4000-8000-000000000219"
    session_id = "28b222e0cc6543aa8d7bbdc423de99a7"
    answer = 'BEGIN 中文🙂\n"quoted"\\path\n' + "界" * 750_000 + "\nEND"

    async def run() -> list[dict[str, Any]]:
        return await _serve(_LargeAnswerService(answer), _request(
            request_id,
            "session.transcript",
            {
                "projectId": "p1",
                "sessionId": session_id,
                "offset": 0,
                "limit": 20,
            },
        ))

    messages = asyncio.run(run())
    result = next(
        message
        for message in messages
        if message.get("requestId") == request_id
        and message.get("messageType") == "result"
    )
    assert result["ok"] is True
    assert result["data"]["items"][0]["assistantText"] == answer


def test_overlong_physical_line_cannot_execute_json_tail(tmp_path: Path) -> None:
    request_id = "00000000-0000-4000-8000-000000000209"

    async def run() -> tuple[int, list[dict[str, Any]]]:
        output = io.StringIO()
        reader = asyncio.StreamReader(limit=64)
        reader.feed_data(b"x" * 65 + _request(request_id, "runtime.diagnostics", {}))
        reader.feed_eof()
        service = DesktopService(original_cwd=tmp_path)
        server = DesktopServer(service, ProtocolWriter(output))
        exit_code = await server.run(reader)
        return exit_code, _messages(output)

    exit_code, messages = asyncio.run(run())
    assert exit_code == 2
    assert any(message.get("event") == "backend.protocol_error" for message in messages)
    assert not any(message.get("requestId") == request_id for message in messages)


class _StuckTurnService(_Service):
    def __init__(self) -> None:
        self.turn_started = asyncio.Event()
        self.cancelled = False

    async def dispatch(self, method, _params, *, event_sink=None):
        if method == "session.turn":
            self.turn_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True
        raise AssertionError(method)

    def begin_close(self) -> None:
        assert not self.cancelled

    async def close(self) -> None:
        self.closed_after_cancel = self.cancelled


def test_closing_stdin_cancels_a_running_request_at_once() -> None:
    request_id = "00000000-0000-4000-8000-000000000210"

    async def run() -> tuple[_StuckTurnService, list[dict[str, Any]]]:
        output = io.StringIO()
        service = _StuckTurnService()
        reader = asyncio.StreamReader()
        reader.feed_data(_request(request_id, "session.turn", _turn_params("wait", request_id)))
        running = asyncio.create_task(DesktopServer(service, ProtocolWriter(output)).run(reader))
        await service.turn_started.wait()
        reader.feed_eof()
        assert await asyncio.wait_for(running, timeout=1) == 0
        return service, _messages(output)

    service, messages = asyncio.run(run())
    assert service.cancelled is True
    assert service.closed_after_cancel is True
    terminal = [
        message for message in messages
        if message.get("requestId") == request_id
        and message.get("messageType") == "result"
    ]
    assert len(terminal) == 1
    assert terminal[0]["error"]["code"] == "TURN_CANCELLED"


class _LateProgressService(_Service):
    def __init__(self) -> None:
        self.late_error: ProtocolError | None = None
        self.late_task: asyncio.Task[None] | None = None

    async def dispatch(self, method, _params, *, event_sink=None):
        if method == "session.set_thinking":
            assert event_sink is not None

            async def emit_late_progress() -> None:
                await asyncio.sleep(0)
                try:
                    event_sink("stage.changed", {"stage": "late"})
                except ProtocolError as exc:
                    self.late_error = exc

            self.late_task = asyncio.create_task(emit_late_progress())
            return {"ready": False, "lifecycle": "ready"}
        raise AssertionError(method)


def test_late_progress_cannot_follow_terminal_result() -> None:
    request_id = "00000000-0000-4000-8000-000000000211"

    async def run() -> tuple[_LateProgressService, list[dict[str, Any]]]:
        service = _LateProgressService()
        messages = await _serve(
            service, _request(request_id, "session.set_thinking", {"mode": "normal"})
        )
        assert service.late_task is not None
        await service.late_task
        return service, messages

    service, messages = asyncio.run(run())
    result_index = next(
        index
        for index, message in enumerate(messages)
        if message.get("requestId") == request_id
        and message.get("messageType") == "result"
    )
    assert service.late_error is not None
    assert all(
        not (
            index > result_index
            and message.get("requestId") == request_id
            and message.get("messageType") == "event"
        )
        for index, message in enumerate(messages)
    )


def test_bootstrap_failure_is_recorded_in_the_diagnostic_log(
    monkeypatch, tmp_path, capsys,
):
    from agent import diagnostics
    from agent.desktop import server

    monkeypatch.setenv("AGENT_LOG_DIR", str(tmp_path))

    def broken_runtime(_name):
        raise RuntimeError("bootstrap exploded")

    monkeypatch.setattr(server, "require_conda_runtime", broken_runtime)
    try:
        with pytest.raises(SystemExit) as exc_info:
            server.main()
        for handler in logging.getLogger().handlers:
            handler.flush()
        text = (tmp_path / "desktop-backend.log").read_text(encoding="utf-8")
    finally:
        diagnostics.uninstall_diagnostic_log()

    assert exc_info.value.code == 1
    assert "Desktop backend bootstrap failed" in text
    assert "RuntimeError: bootstrap exploded" in text
    [shown] = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert shown["data"]["code"] == "INTERNAL_ERROR"
    assert "bootstrap exploded" in shown["data"]["message"]
    assert str(tmp_path / "desktop-backend.log") in shown["data"]["message"]


def test_dynamic_service_error_redacts_credentials_and_truncates_safely(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent import diagnostics
    from agent.desktop.documents import DocumentError
    from desktop_support import _open_test_project

    diagnostics.install_diagnostic_log(
        "desktop-backend",
        echo_stderr=False,
        env={
            "AGENT_LOG_DIR": str(tmp_path / "logs"),
            "CUSTOM_PROVIDER_SECRET": "env_secret_value_9999",
        },
    )
    try:
        service = DesktopService(
            original_cwd=tmp_path,
            environ={
                "CONDA_DEFAULT_ENV": "app",
                "CONDA_PREFIX": "/conda/envs/app",
            },
        )
        asyncio.run(_open_test_project(service, tmp_path / "project"))

        # The two requests run as concurrent tasks, so the message is chosen by
        # path rather than by call order.
        def fail_open(path: str) -> dict[str, Any]:
            if path.endswith("draft.md"):
                raise DocumentError(
                    "Document token sync failed for https://alice:urlpass123@host.example/doc.md "
                    "using sk-or-v1-dynamicsecret123456, Authorization: Bearer hdr_tok_987654, "
                    "and custom env_secret_value_9999"
                )
            # Place a standalone credential across the 4096-byte
            # errorMessageMaxBytes boundary (the key starts at byte 4088).
            raise DocumentError("x" * 4087 + " sk-or-v1-boundarysecret1234567890")

        monkeypatch.setattr(service._documents, "open", fail_open)

        req1 = "00000000-0000-4000-8000-000000000251"
        req2 = "00000000-0000-4000-8000-000000000252"

        messages = asyncio.run(_serve(
            service,
            _request(req1, "document.open", {"path": "draft.md"}),
            _request(req2, "document.open", {"path": "boundary.md"}),
        ))
    finally:
        diagnostics.uninstall_diagnostic_log()

    res1 = next(m for m in messages if m.get("requestId") == req1 and m["messageType"] == "result")
    msg1 = res1["error"]["message"]
    assert res1["ok"] is False
    assert res1["error"]["code"] == "PROTOCOL_INVALID"
    for leaked in (
        "urlpass123",
        "sk-or-v1-dynamicsecret123456",
        "hdr_tok_987654",
        "env_secret_value_9999",
    ):
        assert leaked not in msg1
    assert "Document token sync failed for https://[redacted]@host.example/doc.md" in msg1
    assert "Authorization: Bearer [redacted]" in msg1

    res2 = next(m for m in messages if m.get("requestId") == req2 and m["messageType"] == "result")
    msg2 = res2["error"]["message"]
    assert len(msg2.encode("utf-8")) <= 4096
    assert "sk-or-" not in msg2
    assert "boundarysecret" not in msg2


def test_server_framework_errors_redact_credentials_at_protocol_exit() -> None:
    async def run() -> list[dict[str, Any]]:
        output = io.StringIO()
        writer = ProtocolWriter(output)
        writer.start()
        await DesktopServer(_Service(), writer)._protocol_failure(
            ProtocolError(
                "PROTOCOL_INVALID",
                "Frame error at https://bob:framepass@host.example/rpc with sk-or-v1-framesecret123456",
            ),
            None,
        )
        await writer.stop()
        return _messages(output)

    [error] = asyncio.run(run())
    assert error["data"]["message"] == "Frame error at https://[redacted]@host.example/rpc with [redacted]"
