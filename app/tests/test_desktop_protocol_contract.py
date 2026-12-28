"""Python checks for the shared desktop protocol v1 contract and fixtures.

Python is the only schema validator (U1), so these tests are where the contract
is exercised. Every method has a valid and an invalid request among the
`messages` of `protocol/v1/fixtures.json`; `results` holds valid result data.
TS runs only the request cases; Rust runs only the process-event origin cases.
The order of messages is not checked here: `test_desktop_server.py` covers one
terminal result per request, `backend.rs` the event sequence.
"""

from __future__ import annotations

import copy
import json

import pytest

from agent.desktop.protocol import (
    CONTRACT,
    METHODS,
    PROTOCOL_DIR,
    ProtocolError,
    parse_line,
    validate_message,
    validate_process_event_origin,
    validate_result_data,
)


FIXTURES = json.loads((PROTOCOL_DIR / "fixtures.json").read_text(encoding="utf-8"))


def test_protocol_manifest_safety_invariants() -> None:
    assert CONTRACT["protocolVersion"] == 1
    assert set(CONTRACT["processEventOrigins"]) == set(CONTRACT["processEvents"])
    assert all(
        set(origins) <= {"python", "rust"}
        for origins in CONTRACT["processEventOrigins"].values()
    )
    assert len(METHODS) == len(CONTRACT["methods"])
    assert not {
        "run_slash_command",
        "run_shell",
        "read_arbitrary_file",
        "set_any_config_field",
    } & set(METHODS)


def test_normal_answers_use_only_the_final_terminal_result() -> None:
    assert "answer.chunk" not in CONTRACT["requestEvents"]
    assert "answer.chunk" not in CONTRACT["eventDataSchemas"]
    turn = CONTRACT["resultDataSchemas"]["session.turn"]
    # The retired streaming markers stay out of the wire result.
    assert "streamKind" not in turn and "chunkCount" not in turn
    assert "maxBytes" not in turn["text"]
    transcript_turn = CONTRACT["resultDataSchemas"]["session.transcript"][
        "items"
    ]["items"]
    assert "maxBytes" not in transcript_turn["userText"]
    assert "maxBytes" not in transcript_turn["assistantText"]


def _required_params(method: str) -> list[str]:
    return [name for name, rule in METHODS[method]["params"].items() if rule["required"]]


def test_session_turn_carries_canonical_lifecycle_identity_end_to_end() -> None:
    method = METHODS["session.turn"]
    assert _required_params("session.turn") == ["submittedContext", "text", "turnId", "retry"]
    assert method["params"]["turnId"] == {
        "type": "turnId",
        "required": True,
    }
    assert method["params"]["retry"] == {
        "type": "boolean",
        "required": True,
    }
    result = CONTRACT["resultDataSchemas"]["session.turn"]
    assert result["turnNumber"] == {
        "type": "integer",
        "required": True,
        "minimum": 1,
        "maximum": 4_096,
    }
    assert result["state"] == {
        "type": "string",
        "required": True,
        "enum": ["completed"],
    }
    assert result["accepted"] == {"type": "boolean", "required": True}
    assert result["persisted"] == {"type": "boolean", "required": True}


def test_extension_apply_is_a_durable_display_only_turn() -> None:
    method = METHODS["extensions.apply"]
    assert _required_params("extensions.apply") == [
        "previewId",
        "approvedBindingHashes",
        "turnId",
        "retry",
    ]
    assert method["params"]["turnId"] == {
        "type": "turnId",
        "required": True,
    }
    assert method["params"]["retry"] == {
        "type": "boolean",
        "required": True,
    }

    result = CONTRACT["resultDataSchemas"]["extensions.apply"]
    assert result["sessionId"] == {
        "type": "string",
        "required": True,
        "maxBytes": 256,
    }
    assert result["turnId"] == {"type": "turnId", "required": True}
    assert result["turnNumber"] == {
        "type": "integer",
        "required": True,
        "minimum": 1,
        "maximum": 4_096,
    }
    assert result["state"] == {
        "type": "string",
        "required": True,
        "enum": ["completed"],
    }
    assert result["accepted"] == {"type": "boolean", "required": True}
    assert result["persisted"] == {"type": "boolean", "required": True}
    assert result["displayInput"] == {
        "type": "string",
        "required": True,
        "maxBytes": 256,
    }
    assert result["text"] == {
        "type": "string",
        "required": True,
        "maxBytes": 65_536,
    }


def test_session_turn_failure_lifecycle_details_are_exact_and_bounded() -> None:
    assert CONTRACT["turnErrorDetailsSchema"] == {
        "turnId": {"type": "turnId", "required": True},
        "state": {
            "type": "nullableString",
            "required": True,
            "enum": ["pending", "completed", "failed", "interrupted"],
        },
        "accepted": {"type": "boolean", "required": True},
        "persisted": {"type": "boolean", "required": True},
    }


def test_extension_apply_returns_a_durable_result() -> None:
    result_data = {
        "sessionId": "0123456789abcdef0123456789abcdef",
        "turnId": "000000000000400080000000000000a1",
        "turnNumber": 1,
        "state": "completed",
        "accepted": True,
        "persisted": True,
        "displayInput": "One-shot local action: apply reviewed extension changes [hash]",
        "text": "Extension Management applied revision 0 -> 1\ndiagnostics: 0\nrestart_required: false",
        "previousRevision": 0,
        "appliedRevision": 1,
        "restartRequired": False,
        "items": [],
        "diagnostics": [],
    }
    validate_result_data("extensions.apply", result_data)

    incomplete = {**result_data, "state": "pending"}
    with pytest.raises(ProtocolError, match="unknown enum value"):
        validate_result_data("extensions.apply", incomplete)


def test_session_summary_and_transcript_expose_complete_durable_lifecycle() -> None:
    summary = CONTRACT["resultDataSchemas"]["session.list"]["items"]["items"]
    assert summary["createdAt"] == {
        "type": "nullableString",
        "required": True,
        "maxBytes": 64,
    }

    turn = CONTRACT["resultDataSchemas"]["session.transcript"]["items"]["items"]
    assert set(turn) == {
        "turnId",
        "turnNumber",
        "kind",
        "state",
        "timestamp",
        "userText",
        "submittedContext",
        "assistantText",
        "failureCode",
        "failureMessage",
        "failureRetryable",
        "toolActivities",
    }
    assert turn["turnId"] == {"type": "turnId", "required": True}
    assert turn["kind"] == {
        "type": "string",
        "required": True,
        "enum": ["conversational", "display-only"],
    }
    assert turn["state"] == {
        "type": "string",
        "required": True,
        "enum": ["pending", "completed", "failed", "interrupted"],
    }
    assert turn["userText"] == {"type": "string", "required": True, "allowEmpty": True}
    assert turn["assistantText"] == {
        "type": "nullableString",
        "required": True,
    }
    assert turn["failureCode"] == {
        "type": "nullableString",
        "required": True,
        "maxBytes": 256,
        "enum": [
            "execution_failed",
            "persistence_failed",
            "interrupted",
            "cancelled",
        ],
    }
    assert turn["failureMessage"] == {
        "type": "nullableString",
        "required": True,
        "maxBytes": 4_096,
    }
    assert turn["failureRetryable"] == {
        "type": "nullableBoolean",
        "required": True,
    }


@pytest.mark.parametrize(
    ("state", "assistant_text", "failure_code", "failure_message", "retryable"),
    [
        ("pending", None, None, None, None),
        ("completed", "done", None, None, None),
        ("failed", None, "execution_failed", "request failed", True),
        ("interrupted", None, "interrupted", "turn interrupted", True),
    ],
)
def test_transcript_schema_accepts_each_durable_lifecycle_state(
    state: str,
    assistant_text: str | None,
    failure_code: str | None,
    failure_message: str | None,
    retryable: bool | None,
) -> None:
    validate_result_data(
        "session.transcript",
        {
            "projectId": "local",
            "sessionId": "0123456789abcdef0123456789abcdef",
            "status": "ready",
            "issue": None,
            "items": [
                {
                    "turnId": "00000000000040008000000000000094",
                    "turnNumber": 1,
                    "kind": "conversational",
                    "state": state,
                    "timestamp": "2026-09-04T12:00:00Z",
                    "userText": "fixture prompt",
                    "assistantText": assistant_text,
                    "failureCode": failure_code,
                    "failureMessage": failure_message,
                    "failureRetryable": retryable,
                    "toolActivities": [],
                }
            ],
            "total": 1,
            "offset": 0,
            "limit": 20,
            "hasMore": False,
        },
    )


def test_transcript_tool_activity_schema_is_bounded_and_parser_derived() -> None:
    turn = CONTRACT["resultDataSchemas"]["session.transcript"]["items"]["items"]
    activities = turn["toolActivities"]
    assert activities["required"] is True
    assert activities["maxItems"] == 128
    assert activities["items"] == {
        "callId": {"type": "nullableString", "required": True, "maxBytes": 256},
        "name": {"type": "string", "required": True, "maxBytes": 256},
        "arguments": {"type": "string", "required": True, "maxBytes": 32_768},
        "result": {"type": "string", "required": True, "maxBytes": 65_536},
        "status": {
            "type": "string",
            "required": True,
            "enum": ["ok", "failed", "denied", "incomplete"],
        },
        "promptEligible": {"type": "boolean", "required": True},
    }


@pytest.mark.parametrize("case", FIXTURES["messages"], ids=lambda case: case["name"])
def test_shared_message_fixture(case: dict) -> None:
    if case["valid"]:
        validate_message(case["message"])
    else:
        with pytest.raises(ProtocolError) as raised:
            validate_message(case["message"])
        assert raised.value.code == case["errorCode"]


@pytest.mark.parametrize("case", FIXTURES["rawLines"], ids=lambda case: case["name"])
def test_shared_raw_line_fixture(case: dict) -> None:
    if case["valid"]:
        parse_line(case["line"])
    else:
        with pytest.raises(ProtocolError) as raised:
            parse_line(case["line"])
        assert raised.value.code == case["errorCode"]


@pytest.mark.parametrize(
    "case", FIXTURES["originCases"], ids=lambda case: case["name"]
)
def test_shared_process_event_origin_fixture(case: dict) -> None:
    if case["valid"]:
        validate_process_event_origin(case["event"], case["origin"])
    else:
        with pytest.raises(ProtocolError) as raised:
            validate_process_event_origin(case["event"], case["origin"])
        assert raised.value.code == case["errorCode"]


def test_every_method_has_a_valid_and_an_invalid_request() -> None:
    requests = {
        (case["message"].get("method"), case["valid"])
        for case in FIXTURES["messages"] if case["message"].get("messageType") == "request"
    }
    assert {(name, valid) for name in METHODS for valid in (True, False)} <= requests


@pytest.mark.parametrize("case", FIXTURES["results"], ids=lambda case: case["name"])
def test_a_result_sample_is_accepted_and_unlisted_data_is_not(case: dict) -> None:
    validate_result_data(case["method"], case["data"])
    if case["method"] == "session.set_thinking":
        return  # Its result is a line of text.
    with pytest.raises(ProtocolError, match="unknown field: providerState"):
        validate_result_data(case["method"], {**case["data"], "providerState": {}})


_MISSING = object()


@pytest.mark.parametrize(("name", "path", "value", "message"), [
    ("session-transcript", ("items", 0, "toolActivities", 0, "status"), "running", "status contains an unknown enum"),
    ("session-create", ("slashCommands",), _MISSING, "slashCommands is required"),
    ("session-create", ("slashCommands",), True, "slashCommands must be an array"),
    ("session-create", ("slashCommands",), [{"name": "status", "description": "d", "handler": "private"}], "unknown field: handler"),
    ("session-create", ("slashCommands",), [{"name": "x" * 65, "description": "d"}], "name is too large"),
    ("session-create", ("slashCommands",), [{"name": "status", "description": "界" * 400}], "description is too large"),
    ("turn-completed-with-a-proposal", ("writingProposal", "inferred"), _MISSING, "inferred is required"),
    ("turn-completed-with-an-analysis", ("writingAnalysis", "observations", 0, "evidence"), _MISSING, "evidence is required"),
    ("turn-completed-with-a-new-document", ("writingDocument", "text"), _MISSING, "text is required"),
    ("turn-completed-with-a-suggested-requirement", ("writingSuggestion", "path"), _MISSING, "path is required"),
    ("document-writing-changed", ("status",), "adopted", "status contains an unknown enum"),
    ("document-save-empty", ("rangeStartUtf16",), 1, "requires both UTF-16 range endpoints"),
    ("session-stop-after-durable-cancellation", ("state",), "pending", "state contains an unknown enum"),
    ("session-stop-after-durable-cancellation", ("persisted",), False, "must match its durable state"),
    ("document-create", ("document",), _MISSING, "document is required"),
    ("bibliography-inspect", ("libraryStatus",), "broken", "libraryStatus contains an unknown enum"),
    ("bibliography-inspect", ("libraryFingerprint",), "not-a-hash", "libraryFingerprint has an invalid format"),
    ("bibliography-inspect", ("entries", 0, "verification"), "verified", "unknown field: verification"),
    ("bibliography-render", ("segments", 0, "text"), "", "text must be a non-empty string"),
    ("bibliography-add", ("status",), "saved", "status contains an unknown enum"),
    ("bibliography-export-docx", ("format",), "bib", "format contains an unknown enum"),
    ("bibliography-export-docx", ("format",), "bime_docx", "returns audit exactly for bime_docx"),
    ("bibliography-export-bime-docx", ("format",), "docx", "returns audit exactly for bime_docx"),
    ("bibliography-export-bime-docx", ("audit", "errors"), -1, "errors is below its minimum"),
    ("bibliography-export-bime-docx", ("audit", "stderr"), "raw", "unknown field: stderr"),
    ("bibliography-export-bime-docx", ("audit", "layoutVerified"), "no", "layoutVerified must be a boolean"),
])
def test_a_damaged_result_is_refused(name: str, path: tuple, value: object, message: str) -> None:
    case = next(case for case in FIXTURES["results"] if case["name"] == name)
    data = copy.deepcopy(case["data"])
    *parents, key = path
    part = data
    for step in parents:
        part = part[step]
    if value is _MISSING:
        del part[key]
    else:
        part[key] = value
    with pytest.raises(ProtocolError, match=message):
        validate_result_data(case["method"], data)


def test_protocol_line_limit_is_measured_in_utf8_bytes(monkeypatch) -> None:
    monkeypatch.setattr("agent.desktop.protocol.MAX_PROTOCOL_LINE_BYTES", 3_000)
    oversized = json.dumps(
        {"padding": "界" * 1_000},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    with pytest.raises(ProtocolError, match="too large"):
        parse_line(oversized)


def test_deeply_nested_json_is_a_bounded_protocol_failure() -> None:
    nested_params = '{"nested":' * 1_100 + "null" + "}" * 1_100
    line = (
        '{"protocolVersion":1,"messageType":"request",'
        '"requestId":"00000000-0000-4000-8000-000000000099",'
        '"method":"runtime.diagnostics","params":'
        + nested_params
        + "}"
    )

    with pytest.raises(ProtocolError) as raised:
        parse_line(line)

    assert raised.value.code == "PROTOCOL_INVALID"


def test_permission_mode_protocol_contract() -> None:
    method = METHODS["session.set_permission"]
    assert _required_params("session.set_permission") == ["permissionMode"]
    assert method["params"]["permissionMode"] == {
        "type": "string",
        "required": True,
        "enum": ["ask", "bypass"],
    }

    validate_result_data("session.set_permission", {
        "sessionId": "0123456789abcdef0123456789abcdef",
        "permissionMode": "bypass",
    })

    with pytest.raises(ProtocolError):
        validate_result_data("session.set_permission", {
            "sessionId": "0123456789abcdef0123456789abcdef",
            "permissionMode": "bypass",
            "extraKey": "forbidden",
        })

    with pytest.raises(ProtocolError):
        validate_result_data("session.set_permission", {
            "sessionId": "0123456789abcdef0123456789abcdef",
            "permissionMode": "invalid",
        })

    assert CONTRACT["resultDataSchemas"]["session.create"]["permissionMode"] == {
        "type": "string",
        "required": True,
        "enum": ["ask", "bypass"],
    }
    assert CONTRACT["resultDataSchemas"]["session.select"]["permissionMode"] == {
        "type": "string",
        "required": True,
        "enum": ["ask", "bypass"],
    }
    for method in ("session.create", "session.select"):
        assert CONTRACT["resultDataSchemas"][method]["thinkingMode"]["enum"] == ["normal", "extended"]


def test_bibliography_export_formats_exclude_bibtex() -> None:
    method = next(item for item in CONTRACT["methods"] if item["name"] == "bibliography.export")
    assert method["params"]["format"]["enum"] == ["docx", "bime_docx", "markdown"]
    assert CONTRACT["resultDataSchemas"]["bibliography.export"]["format"]["enum"] == ["docx", "bime_docx", "markdown"]


def test_bibliography_export_audit_belongs_only_to_bime_docx() -> None:
    audit = {"errors": 1, "warnings": 0, "manualChecks": 11, "reportPath": "/p/a.bime.audit.md", "layoutVerified": False}
    validate_result_data("bibliography.export", {"format": "bime_docx", "path": "/p/a.bime.docx", "audit": audit})
    validate_result_data("bibliography.export", {"format": "docx", "path": "/p/a.apa.docx"})
    validate_result_data("bibliography.export", {"format": "markdown", "path": "/p/a.apa.md"})
    for data in (
        {"format": "bime_docx", "path": "/p/a.bime.docx"},
        {"format": "docx", "path": "/p/a.apa.docx", "audit": audit},
        {"format": "bime_docx", "path": "/p/a.bime.docx", "audit": {**audit, "errors": 1_000_001}},
        {"format": "bime_docx", "path": "/p/a.bime.docx", "audit": {k: v for k, v in audit.items() if k != "reportPath"}},
        {"format": "bime_docx", "path": "/p/a.bime.docx", "audit": {**audit, "layoutVerified": 0}},
    ):
        with pytest.raises(ProtocolError):
            validate_result_data("bibliography.export", data)
