"""Shared fakes for app tests.

One canonical copy of the stubs that used to be duplicated per test file:
queued chat model, scripted astream graphs, and the CLI-level ChatSession
stand-in. Divergent behavior between the old copies is kept as explicit
parameters (record_repr, ...), never silently dropped.
"""

import hashlib
import math
import re
import uuid
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, ToolMessage

import rag.cli.ingest as rag_ingest_module
import rag.store.cache as rag_cache_module
import rag.store.chroma_store as rag_chroma_store_module
from rag.config import RAGConfig
from rag.tagger.llm_tagger import FolderMeta


@pytest.fixture(autouse=True)
def _forget_discovered_mcp_tools(monkeypatch):
    monkeypatch.setattr("agent.startup._discovered", None)


class QueuedModel:
    """Chat-model stub whose invoke pops the next scripted text response."""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls: list[list] = []

    def invoke(self, messages):
        self.calls.append(messages)
        return AIMessage(content=self.outputs.pop(0))

    async def ainvoke(self, messages):
        return self.invoke(messages)


def answer_updates(text):
    """One agent update carrying a plain assistant answer."""
    return [{"agent": {"messages": [AIMessage(content=text)]}}]


def tool_then_answer_updates(name, args, call_id, result, text):
    """Agent tool call -> tool result -> final answer, as three updates."""
    return [
        {"agent": {"messages": [AIMessage(
            content="",
            tool_calls=[{"name": name, "args": args, "id": call_id}],
        )]}},
        {"tools": {"messages": [ToolMessage(
            content=result, name=name, tool_call_id=call_id,
        )]}},
        {"agent": {"messages": [AIMessage(content=text)]}},
    ]


class AstreamGraph:
    """Compiled-LangGraph stand-in: astream records state and replays updates."""

    def __init__(self, updates, *, on_state=None):
        self.updates = list(updates)
        self.on_state = on_state
        self.states: list[dict] = []

    async def astream(self, state, config=None, stream_mode="updates"):
        self.states.append(state)
        if self.on_state is not None:
            self.on_state(state)
        for update in self.updates:
            yield update


def make_astream_graph(updates=None, *, answer="ok", on_state=None) -> AstreamGraph:
    """Graph stub yielding the given updates (default: one plain answer)."""
    if updates is None:
        updates = answer_updates(answer)
    return AstreamGraph(updates, on_state=on_state)


class FakeChatSession:
    """ChatSession stand-in for CLI-level tests that records turns."""

    def __init__(self, *, turn_result="ok", turn_error=None, record_repr=False,
                 status=None, config=None):
        self.calls: list[str] = []
        self.config = config
        self._turn_result = turn_result
        self._turn_error = turn_error
        self._record_repr = record_repr
        self._status = status
        self.turn_requests: list[dict[str, object]] = []

    async def turn(
        self,
        user_input: str,
        *,
        display_input: str | None = None,
        turn_id: str | None = None,
        skill_name: str | None = None,
    ) -> str:
        parsed_turn_id = uuid.UUID(hex=str(turn_id))
        assert parsed_turn_id.version == 4
        assert parsed_turn_id.hex == turn_id
        self.turn_requests.append({
            "user_input": user_input,
            "display_input": display_input,
            "turn_id": turn_id,
            "skill_name": skill_name,
        })
        skill_suffix = f" skill:{skill_name}" if skill_name is not None else ""
        self.calls.append(
            (
                f"turn:{user_input!r}{skill_suffix}"
                if self._record_repr
                else f"turn:{user_input}{skill_suffix}"
            )
        )
        if self._turn_error is not None:
            raise self._turn_error
        return self._turn_result

    async def run_display_only_turn(
        self,
        _display_input,
        action,
        render_result,
        *,
        turn_id,
        retry=False,
        failure_retryable=True,
    ):
        del retry, failure_retryable
        result = await action()
        return result, SimpleNamespace(
            text=render_result(result),
            turn_id=turn_id,
            turn_number=1,
            state="completed",
            accepted=True,
            persisted=True,
        )

    def status_snapshot(self) -> dict:
        return dict(self._status or {})

_RAG_TOKEN_PATTERN = re.compile(r"[\w-]+", re.UNICODE)
_RAG_VECTOR_SIZE = 128


class _DeterministicEmbeddings:
    """Stable token-feature embeddings for offline Chroma queries."""

    @staticmethod
    def _embed(text: str) -> list[float]:
        vector = [0.0] * _RAG_VECTOR_SIZE
        for token in _RAG_TOKEN_PATTERN.findall(text.casefold()):
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:2], "big") % _RAG_VECTOR_SIZE
            vector[index] += 1.0
        norm = math.sqrt(sum(value * value for value in vector))
        if not norm:
            vector[0] = 1.0
            return vector
        return [value / norm for value in vector]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


class _DeterministicFolderTagger:
    """Replace only the external LLM call while preserving tagging flow."""

    def __init__(self, _config: RAGConfig):
        pass

    def tag(
        self,
        folder_path: str,
        file_names: list[str],
        _file_previews: dict[str, str],
    ) -> FolderMeta:
        return FolderMeta(
            tags=["documentation", "offline-fixture"],
            summary=f"{folder_path}: {', '.join(sorted(file_names))}",
        )


@pytest.fixture
def offline_rag_config(monkeypatch):
    """Patch external model boundaries and return temp-store configs."""
    rag_cache_module._store_cache.clear()
    rag_cache_module._json_store_cache.clear()
    monkeypatch.setenv("ANONYMIZED_TELEMETRY", "FALSE")
    monkeypatch.setattr(
        rag_chroma_store_module,
        "OllamaEmbedder",
        lambda _config: _DeterministicEmbeddings(),
    )
    monkeypatch.setattr(
        rag_ingest_module,
        "LLMTagger",
        _DeterministicFolderTagger,
    )

    def make_config(persist_dir, **overrides) -> RAGConfig:
        return RAGConfig(persist_dir=str(persist_dir), **overrides)

    yield make_config

    rag_cache_module._store_cache.clear()
    rag_cache_module._json_store_cache.clear()


@pytest.fixture(autouse=True)
def _isolated_user_records(monkeypatch, tmp_path):
    """Keep conversations and indexes written by tests or child backends out of the
    real state directory and ``app/store``."""
    monkeypatch.setenv("RESEARCH_AGENT_STATE_DIR", str(tmp_path / "user-state"))
    monkeypatch.setenv("KMS_STORE_DIR", str(tmp_path / "store"))


@pytest.fixture(autouse=True)
def _isolated_diagnostic_log_dir(monkeypatch, tmp_path_factory):
    """Keep diagnostic logs written by entry points or child backends out of
    the real user state directory."""
    monkeypatch.setenv(
        "AGENT_LOG_DIR", str(tmp_path_factory.getbasetemp() / "agent-logs")
    )


@pytest.fixture(autouse=True)
def _isolated_mcp_log_cache(monkeypatch, tmp_path_factory):
    """Keep MCP stderr logs prepared by tests or child backends out of the
    real user cache directory."""
    monkeypatch.setenv(
        "XDG_CACHE_HOME", str(tmp_path_factory.getbasetemp() / "xdg-cache")
    )


@pytest.fixture
def no_citation_backoff(monkeypatch):
    """Skip real retry backoff sleeps in citation provider calls."""
    from skills.citation.providers import net

    slept: list[float] = []

    async def no_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(net, "_retry_sleep", no_sleep)
    return slept
