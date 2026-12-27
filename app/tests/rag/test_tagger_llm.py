"""Folder tagger provider selection and the request it sends."""

import json

import httpx
import pytest
from openai import OpenAI

from rag.config import RAGConfig
from rag.llm import GeminiLLM, OpenRouterLLM, get_llm
from rag.tagger.llm_tagger import LLMTagger


def test_default_tagger_calls_gemini_with_room_for_thinking(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    requests: list[httpx.Request] = []

    def handler(request):
        requests.append(request)
        content = '```json\n{"tags": ["notes", "scoring"], "summary": "Scoring notes."}\n```'
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 1, "model": "gemini-4-neon",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        })

    tagger = LLMTagger(RAGConfig(persist_dir=str(tmp_path)))
    assert isinstance(tagger.llm, GeminiLLM)
    tagger.llm.client = OpenAI(
        base_url=tagger.llm.base_url, api_key=tagger.llm.client.api_key,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    meta = tagger.tag("notes/scoring", ["a.md"], {"a.md": "rules"})

    assert meta.tags == ["notes", "scoring"] and meta.summary == "Scoring notes."
    assert str(requests[0].url) == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert requests[0].headers["authorization"] == "Bearer gemini-key"
    body = json.loads(requests[0].content)
    assert body["model"] == "gemini-4-neon" and body["reasoning_effort"] == "low"
    assert body["max_tokens"] >= 1024


def test_other_tagger_ids_still_use_openrouter(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "openrouter-key")
    llm = get_llm("z-ai/glm-5")
    assert isinstance(llm, OpenRouterLLM) and llm.model == "z-ai/glm-5"
    assert str(llm.client.base_url) == "https://openrouter.ai/api/v1/"


def test_a_missing_gemini_key_fails_before_any_request(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not set"):
        get_llm("gemini:gemini-4-neon")
