"""Gemini API provider: routing by model id, the real SDK offline, and wire errors."""

import asyncio
import json
import logging
import socket
import time
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openrouter import ChatOpenRouter

from agent.config import AgentConfig
from agent.desktop.errors import _ErrorMapping
from agent.llm import get_chat_model, retry
from agent.llm.gemini import bounded_genai_client
from agent.turns.safety import content_text


@tool
def lookup(key: str) -> str:
    """Return the value stored under a key."""
    return key


def _reply(*parts: dict) -> httpx.Response:
    return httpx.Response(200, json={
        "candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1, "totalTokenCount": 4},
        "modelVersion": "gemini-4-neon",
    })


def _failure(status: int) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": status, "message": "fixture", "status": "FIXTURE"}})


@pytest.fixture
def offline_gemini(monkeypatch, tmp_path):
    """Real factory, integration and SDK over an httpx MockTransport; nothing waits."""
    monkeypatch.setenv("GEMINI_API_KEY", "paid-gemini-key")
    monkeypatch.setenv("GOOGLE_API_KEY", "other-google-key")
    sleeps: list[float] = []

    async def async_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(retry, "_sleep", sleeps.append)
    monkeypatch.setattr(retry, "_async_sleep", async_sleep)
    requests: list[httpx.Request] = []

    def build(responses, **overrides):
        def handler(request):
            requests.append(request)
            return responses(request) if callable(responses) else responses[len(requests) - 1]

        cfg = AgentConfig(persist_dir=str(tmp_path), **overrides)
        model = get_chat_model(cfg)
        transport = httpx.MockTransport(handler)
        model.client = bounded_genai_client(cfg, transport=transport, async_transport=transport)
        return model

    return SimpleNamespace(build=build, requests=requests, sleeps=sleeps)


def test_model_id_prefix_selects_the_provider(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "openrouter-key")

    gemini = get_chat_model(AgentConfig(persist_dir=str(tmp_path), llm_model="gemini:gemini-4-neon"))
    routed = get_chat_model(AgentConfig(persist_dir=str(tmp_path), llm_model="google/gemini-3.8-flash"))

    assert isinstance(gemini, ChatGoogleGenerativeAI) and gemini.model.endswith("gemini-4-neon")
    assert gemini.max_output_tokens == 65_536
    assert isinstance(routed, ChatOpenRouter) and routed.model_name == "google/gemini-3.8-flash"


def test_default_main_model_needs_only_the_gemini_key(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    # A key for another Google project must not be used silently.
    monkeypatch.setenv("GOOGLE_API_KEY", "other-google-key")
    cfg = AgentConfig(persist_dir=str(tmp_path))
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not set"):
        get_chat_model(cfg)

    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    assert isinstance(get_chat_model(cfg), ChatGoogleGenerativeAI)


@pytest.mark.parametrize("path", ["async", "sync"])
def test_request_uses_the_gemini_key_model_and_limits(offline_gemini, path):
    model = offline_gemini.build([_reply({"text": "ok"})], llm_max_tokens=1234)
    messages = [HumanMessage(content="hi")]
    message = asyncio.run(model.ainvoke(messages)) if path == "async" else model.invoke(messages)

    assert content_text(message.content) == "ok"
    assert message.usage_metadata["input_tokens"] == 3
    request = offline_gemini.requests[0]
    assert request.url.host == "generativelanguage.googleapis.com"
    assert request.url.path.endswith("/models/gemini-4-neon:generateContent")
    assert request.headers["x-goog-api-key"] == "paid-gemini-key"
    assert request.extensions["timeout"]["read"] == 600.0
    assert request.extensions["timeout"]["connect"] == 10.0
    assert json.loads(request.content)["generationConfig"]["maxOutputTokens"] == 1234


def test_tool_loop_returns_thought_signatures_and_keeps_late_instructions(offline_gemini):
    """Gemini rejects a second tool step whose first call lost its thought signature."""
    signature = "c2lnbmF0dXJl"
    model = offline_gemini.build([
        _reply({"functionCall": {"name": "lookup", "args": {"key": "a"}}, "thoughtSignature": signature}),
        _reply({"text": "done"}),
    ])
    history = [SystemMessage(content="base rules"), HumanMessage(content="look up a")]
    first = asyncio.run(model.bind_tools([lookup]).ainvoke(history))
    assert [(call["name"], call["args"]) for call in first.tool_calls] == [("lookup", {"key": "a"})]

    # The graph's repair and limit instructions follow the tool results.
    asyncio.run(model.ainvoke([
        *history, first, ToolMessage("value", tool_call_id=first.tool_calls[0]["id"], name="lookup"),
        SystemMessage(content="repair instruction"),
    ]))
    body = json.loads(offline_gemini.requests[1].content)
    replayed = next(part for item in body["contents"] for part in item["parts"] if "functionCall" in part)
    assert replayed["thoughtSignature"] == signature
    assert "functionResponse" in body["contents"][-1]["parts"][0]
    assert [part["text"] for part in body["systemInstruction"]["parts"]] == ["base rules", "repair instruction"]


@pytest.mark.parametrize("path", ["async", "sync"])
def test_persistent_503_stops_after_the_counted_retries(offline_gemini, path, caplog):
    model = offline_gemini.build(lambda _request: _failure(503))
    with caplog.at_level("INFO", logger="agent.llm.retry"), pytest.raises(Exception) as failure:
        if path == "async":
            asyncio.run(model.ainvoke([HumanMessage(content="hi")]))
        else:
            model.invoke([HumanMessage(content="hi")])

    assert _ErrorMapping._exception_http_status(failure.value) == 503
    assert len(offline_gemini.requests) == 3 and offline_gemini.sleeps == [1.0, 2.0]
    logged = [record.getMessage() for record in caplog.records if record.name == "agent.llm.retry"]
    assert logged == [
        "gemini request retry 1/2 after HTTP 503 in 1.0s",
        "gemini request retry 2/2 after HTTP 503 in 2.0s",
    ]


def test_a_timeout_is_not_sent_again(offline_gemini):
    def timed_out(request):
        raise httpx.ReadTimeout("fixture read timeout", request=request)

    model = offline_gemini.build(timed_out)
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(model.ainvoke([HumanMessage(content="hi")]))
    assert len(offline_gemini.requests) == 1 and offline_gemini.sleeps == []


@pytest.mark.parametrize(("status", "code", "retryable"), [
    (429, "PROVIDER_RATE_LIMITED", True),
    (503, "PROVIDER_REQUEST_FAILED", True),
    (400, "PROVIDER_REQUEST_FAILED", False),
])
def test_gemini_failures_map_to_desktop_errors(offline_gemini, status, code, retryable):
    model = offline_gemini.build(lambda _request: _failure(status), llm_max_retries=0)
    with pytest.raises(Exception) as failure:
        asyncio.run(model.ainvoke([HumanMessage(content="hi")]))

    mapped = _ErrorMapping()._map_exception("session.turn", failure.value)
    assert (mapped.code, mapped.retryable) == (code, retryable)
    assert len(offline_gemini.requests) == 1


_ALL_METHODS = ["session.turn", "research.status", "knowledge.ingest_folder", "extensions.preview"]


@pytest.mark.parametrize("path", ["async", "sync"])
def test_an_unreachable_provider_is_reported_by_name_everywhere(monkeypatch, tmp_path, path):
    """2026-12-28: a refused network path held the app for ten minutes, then said "internal error"."""
    monkeypatch.setenv("GEMINI_API_KEY", "paid-gemini-key")
    monkeypatch.setattr(retry, "CONNECT_TIMEOUT_SECONDS", 0.1)
    model = get_chat_model(AgentConfig(persist_dir=str(tmp_path), llm_max_retries=0))
    # A full backlog accepts no handshake, which is what an unreachable host looks like.
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(0)
    port = listener.getsockname()[1]
    fillers = []
    try:
        for _ in range(4):
            filler = socket.socket()
            filler.setblocking(False)
            filler.connect_ex(("127.0.0.1", port))
            fillers.append(filler)
        client = model.client._api_client
        client._http_options.base_url = f"http://127.0.0.1:{port}"
        started = time.monotonic()
        with pytest.raises(httpx.ConnectTimeout) as failure:
            if path == "async":
                asyncio.run(model.ainvoke([HumanMessage(content="hi")]))
            else:
                model.invoke([HumanMessage(content="hi")])
        assert time.monotonic() - started < 5
    finally:
        for item in (*fillers, listener):
            item.close()

    for method in _ALL_METHODS:
        mapped = _ErrorMapping()._map_exception(method, failure.value)
        assert (mapped.code, mapped.retryable) == ("PROVIDER_REQUEST_FAILED", True), method


def test_a_provider_404_during_ingest_is_not_blamed_on_ollama(offline_gemini):
    model = offline_gemini.build(lambda _request: _failure(404))
    with pytest.raises(Exception) as failure:
        asyncio.run(model.ainvoke([HumanMessage(content="hi")]))
    assert _ErrorMapping()._map_exception("knowledge.ingest_folder", failure.value).code == "PROVIDER_REQUEST_FAILED"


def test_other_http_traffic_is_not_reported_as_the_model_provider():
    citation_lookup = httpx.ConnectTimeout("doi.org did not answer")
    assert _ErrorMapping()._map_exception("bibliography.add", citation_lookup).code == "INTERNAL_ERROR"


def test_a_missing_gemini_key_is_named_in_the_desktop_error():
    mapped = _ErrorMapping()._map_exception("session.create", RuntimeError("GEMINI_API_KEY is not set"))
    assert mapped.code == "GEMINI_NOT_CONFIGURED"
    assert "GEMINI_API_KEY" in str(mapped)


def test_final_text_parts_with_a_signature_become_plain_text():
    message = AIMessage(content=[{"type": "text", "text": "answer", "extras": {"signature": "c2ln"}}])
    assert content_text(message.content) == "answer"


def test_only_the_repeated_schema_notice_is_silenced(caplog):
    log = logging.getLogger("langchain_google_genai._function_utils")
    log.warning("Key '$schema' is not supported in schema, ignoring")
    log.warning("something else")
    assert [record.getMessage() for record in caplog.records] == ["something else"]
