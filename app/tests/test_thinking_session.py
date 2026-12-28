"""Integration tests for ChatSession extended-thinking fusion mode."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from conftest import QueuedModel
from conftest import answer_updates as _answer
from conftest import tool_then_answer_updates as _tool_then_answer

from agent.config import AgentConfig
from agent.session import ChatSession


# --- Fake graph factory + scripted graphs ---------------------------------

pytestmark = pytest.mark.usefixtures("project_has_index")


class _QueueGraph:
    def __init__(self, factory, model_id):
        self.factory = factory
        self.model_id = model_id

    async def astream(self, state, config=None, stream_mode="updates"):
        self.factory.calls.append({
            "model_id": self.model_id,
            "state": state,
        })
        queue = self.factory.scripts.get(self.model_id)
        updates = queue.pop(0) if queue else _answer(self.factory.default)
        for update in updates:
            yield update


class _Factory:
    """Stands in for agent.session.build_graph; one scripted graph per llm_model."""

    def __init__(self, scripts=None, default="draft answer"):
        self.scripts = {key: list(value) for key, value in (scripts or {}).items()}
        self.default = default
        self.built: list[dict] = []
        self.calls: list[dict] = []

    def __call__(self, cfg, extra_tools=None, skill_runtime_getter=None,
                 skill_tools=None, mcp_families=None,
                 global_mcp_families=None, bash_approval_handler=None,
                 bash_command_runner=None):
        self.built.append({
            "model_id": cfg.llm_model,
            "graph_recursion_limit": cfg.graph_recursion_limit,
            "getter_is_none": skill_runtime_getter is None,
            "extra_tool_names": [getattr(t, "name", str(t)) for t in (extra_tools or [])],
        })
        return _QueueGraph(self, cfg.llm_model)


def _review_json(decision="pass", findings=None, summary="ok"):
    return json.dumps({
        "decision": decision,
        "findings": findings or [],
        "summary_for_reviser": summary,
    })


def _finding(severity="major", needs_user_input=False):
    return {
        "severity": severity,
        "dimension": "claim-evidence alignment",
        "location": "paragraph 1",
        "problem": "claim outruns evidence",
        "evidence_from_draft": "unsupported claim",
        "revision_instruction": "Soften the claim.",
        "needs_user_input": needs_user_input,
    }


def _aggregate_json(draft="fused", selected=None, dropped=None, summary="merged", removed=None):
    return json.dumps({
        "draft": draft,
        "selected_candidate_ids": selected if selected is not None else ["candidate-1"],
        "dropped_candidate_ids": dropped or [],
        "summary_for_reviewer": summary,
        "removed_or_uncertain_points": removed or [],
    })


def _cfg(tmp_path, *, proposer_models, aggregator="aggregator-model", **overrides):
    data = dict(
        persist_dir=str(tmp_path),
        llm_model="session-writer",
        thinking_rewrite_model="rewrite-model",
        thinking_reviewer_model="reviewer-model",
        thinking_repair_model="repair-model",
        thinking_fusion_proposer_models=tuple(proposer_models),
        thinking_fusion_aggregator_model=aggregator,
    )
    data.update(overrides)
    return AgentConfig(**data)


def _make_session(monkeypatch, tmp_path, factory, *, models, cfg):
    monkeypatch.setattr("agent.session.build_graph", factory)
    monkeypatch.setattr(
        "agent.session.get_chat_model_for_role",
        lambda _cfg, *, role: models[role],
    )
    monkeypatch.setattr(
        "agent.session.get_fusion_aggregator_model",
        lambda _cfg: models["aggregator"],
    )
    monkeypatch.setattr("agent.session.find_app_root", lambda: tmp_path)
    session = ChatSession(cfg)
    session._prompt_master_skill_text_cache = "prompt-master skill"
    session.set_thinking_mode("extended")
    return session


def _default_models(**overrides):
    models = {
        "rewrite": QueuedModel(["rewritten prompt"]),
        "reviewer": QueuedModel([_review_json("pass")]),
        "repair": QueuedModel([]),
        "aggregator": QueuedModel([_aggregate_json(
            draft="fused", selected=["candidate-1", "candidate-2", "candidate-3"],
        )]),
    }
    models.update(overrides)
    return models


def _state_for(factory, model_id):
    return next(call["state"] for call in factory.calls if call["model_id"] == model_id)


# --- Flow tests ------------------------------------------------------------


def test_extended_builds_independent_proposer_graphs(monkeypatch, tmp_path):
    factory = _Factory(scripts={
        "p1": [_answer("a1")], "p2": [_answer("a2")], "p3": [_answer("a3")],
    })
    models = _default_models()
    cfg = _cfg(tmp_path, proposer_models=["p1", "p2", "p3"])
    session = _make_session(monkeypatch, tmp_path, factory, models=models, cfg=cfg)

    answer = asyncio.run(session.turn("question"))

    assert answer == "fused"
    proposer_builds = [b for b in factory.built if b["model_id"] in {"p1", "p2", "p3"}]
    assert {b["model_id"] for b in proposer_builds} == {"p1", "p2", "p3"}
    for build in proposer_builds:
        # Proposers switch model via a cloned config, not just AgentState.
        assert build["graph_recursion_limit"] == cfg.graph_recursion_limit
        assert build["getter_is_none"] is True
    assert len(models["rewrite"].calls) == 1


def test_proposers_use_proposer_graphs_not_session_graph(monkeypatch, tmp_path):
    factory = _Factory(scripts={
        "p1": [_answer("a1")], "p2": [_answer("a2")], "p3": [_answer("a3")],
    })
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=_default_models(), cfg=_cfg(tmp_path, proposer_models=["p1", "p2", "p3"]),
    )

    asyncio.run(session.turn("question"))

    proposer_calls = [c for c in factory.calls if c["model_id"] in {"p1", "p2", "p3"}]
    assert len(proposer_calls) == 3
    # Reviewer passed, so the session graph is never run for a writer/reviser turn.
    assert [c for c in factory.calls if c["model_id"] == "session-writer"] == []


def test_three_of_three_success_runs_full_panel(monkeypatch, tmp_path):
    factory = _Factory(scripts={
        "p1": [_answer("a1")], "p2": [_answer("a2")], "p3": [_answer("a3")],
    })
    models = _default_models()
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=models, cfg=_cfg(tmp_path, proposer_models=["p1", "p2", "p3"]),
    )

    outcome = asyncio.run(session.turn_outcome("question"))

    assert outcome.text == "fused"
    assert len(models["aggregator"].calls) == 1
    assert outcome.fusion["reliability_tier"] == "full_panel"


def test_two_of_three_success_runs_partial_panel(monkeypatch, tmp_path):
    factory = _Factory(scripts={
        "p1": [_answer("a1")], "p2": [_answer("")], "p3": [_answer("a3")],
    })
    models = _default_models(aggregator=QueuedModel([
        _aggregate_json(draft="fused", selected=["candidate-1", "candidate-3"]),
    ]))
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=models, cfg=_cfg(tmp_path, proposer_models=["p1", "p2", "p3"]),
    )

    outcome = asyncio.run(session.turn_outcome("question"))

    assert outcome.text == "fused"
    assert len(models["aggregator"].calls) == 1
    fusion = outcome.fusion
    assert fusion["reliability_tier"] == "partial_panel"
    assert fusion["candidate_statuses"] == {
        "candidate-1": "success", "candidate-2": "empty", "candidate-3": "success",
    }


def test_one_success_skips_aggregator_but_still_reviews(monkeypatch, tmp_path):
    factory = _Factory(scripts={
        "p1": [_answer("only answer")], "p2": [_answer("")], "p3": [_answer("")],
    })
    models = _default_models()
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=models, cfg=_cfg(tmp_path, proposer_models=["p1", "p2", "p3"]),
    )

    outcome = asyncio.run(session.turn_outcome("question"))

    assert outcome.text == "only answer"
    assert len(models["aggregator"].calls) == 0
    assert len(models["reviewer"].calls) == 1
    assert outcome.fusion["reliability_tier"] == "single_candidate"


def test_zero_success_runs_base_fallback_into_reviewer(monkeypatch, tmp_path):
    factory = _Factory(scripts={
        "p1": [_answer("")], "p2": [_answer("")], "p3": [_answer("")],
        "session-writer": [_answer("base fallback draft")],
    })
    models = _default_models()
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=models, cfg=_cfg(tmp_path, proposer_models=["p1", "p2", "p3"]),
    )

    outcome = asyncio.run(session.turn_outcome("question"))

    assert outcome.text == "base fallback draft"
    assert len(models["aggregator"].calls) == 0
    assert len(models["reviewer"].calls) == 1
    fusion = outcome.fusion
    assert fusion["reliability_tier"] == "fallback"
    assert fusion["aggregator_error"] == "no_successful_candidates_base_fallback"
    assert any(c["model_id"] == "session-writer" for c in factory.calls)


def test_aggregator_invalid_json_falls_back_then_reviews(monkeypatch, tmp_path):
    factory = _Factory(scripts={"p1": [_answer("a1")], "p2": [_answer("a2")]})
    models = _default_models(aggregator=QueuedModel(["not json at all"]))
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=models, cfg=_cfg(tmp_path, proposer_models=["p1", "p2"]),
    )

    outcome = asyncio.run(session.turn_outcome("question"))

    assert outcome.text == "a1"
    assert len(models["reviewer"].calls) == 1
    fusion = outcome.fusion
    assert fusion["reliability_tier"] == "fallback"
    assert "aggregator_failure" in fusion["aggregator_error"]


def test_aggregator_schema_invalid_falls_back_then_reviews(monkeypatch, tmp_path):
    factory = _Factory(scripts={"p1": [_answer("a1")], "p2": [_answer("a2")]})
    models = _default_models(aggregator=QueuedModel([
        _aggregate_json(draft="fused", selected=["candidate-99"]),
    ]))
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=models, cfg=_cfg(tmp_path, proposer_models=["p1", "p2"]),
    )

    outcome = asyncio.run(session.turn_outcome("question"))

    assert outcome.text == "a1"
    assert len(models["reviewer"].calls) == 1
    assert outcome.fusion["reliability_tier"] == "fallback"


def test_quorum_not_met_falls_back_then_reviews(monkeypatch, tmp_path):
    factory = _Factory(scripts={
        "p1": [_answer("a1")], "p2": [_answer("a2")], "p3": [_answer("")],
    })
    models = _default_models()
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=models,
        cfg=_cfg(tmp_path, proposer_models=["p1", "p2", "p3"], thinking_fusion_quorum=3),
    )

    outcome = asyncio.run(session.turn_outcome("question"))

    assert outcome.text == "a1"
    assert len(models["aggregator"].calls) == 0
    assert len(models["reviewer"].calls) == 1
    fusion = outcome.fusion
    assert fusion["reliability_tier"] == "fallback"
    assert fusion["aggregator_error"] == "quorum_not_met"


def test_no_draft_returns_extended_error(monkeypatch, tmp_path):
    factory = _Factory(scripts={
        "p1": [_answer("")], "p2": [_answer("")],
        "session-writer": [_answer("")],
    })
    models = _default_models()
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=models, cfg=_cfg(tmp_path, proposer_models=["p1", "p2"]),
    )

    outcome = asyncio.run(session.turn_outcome("question"))

    assert "Extended mode 無法安全完成" in outcome.text
    assert len(models["reviewer"].calls) == 0
    assert outcome.fusion["reliability_tier"] == "fallback"


def test_reviewer_revise_path_still_works(monkeypatch, tmp_path):
    factory = _Factory(scripts={
        "p1": [_answer("draft answer")],
        "session-writer": [_answer("DRAFT:\nrevised answer\n\nREBUTTAL:\n(none)")],
    })
    models = _default_models(reviewer=QueuedModel([
        _review_json("revise", [_finding()], "needs revision"),
        _review_json("pass"),
    ]))
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=models, cfg=_cfg(tmp_path, proposer_models=["p1"]),
    )

    answer = asyncio.run(session.turn("question"))

    assert answer == "revised answer"
    assert len(models["reviewer"].calls) == 2
    # exactly one session-graph run (the reviser), no aggregator
    assert sum(1 for c in factory.calls if c["model_id"] == "session-writer") == 1
    assert len(models["aggregator"].calls) == 0


def test_extended_clarification_skips_candidate_panel(monkeypatch, tmp_path):
    factory = _Factory(scripts={"p1": [_answer("should not run")]})
    models = _default_models(rewrite=QueuedModel(["<<CLARIFY>>\n- Which journal?"]))
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=models, cfg=_cfg(tmp_path, proposer_models=["p1"]),
    )

    outcome = asyncio.run(session.turn_outcome("question"))

    assert "Which journal?" in outcome.text
    assert factory.calls == []
    assert outcome.fusion is None


# --- Interface / invariant tests ------------------------------------------


def _two_tool_candidate_session(monkeypatch, tmp_path):
    factory = _Factory(scripts={
        "p1": [_tool_then_answer("rag_search", {"q": "x"}, "call-1", "RES1", "a1")],
        "p2": [_tool_then_answer("rag_search", {"q": "y"}, "call-1", "RES2", "a2")],
    })
    models = _default_models(aggregator=QueuedModel([
        _aggregate_json(draft="fused", selected=["candidate-1", "candidate-2"]),
    ]))
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=models, cfg=_cfg(tmp_path, proposer_models=["p1", "p2"]),
    )
    return session, factory, models


def test_turn_holds_flat_calls_metadata_and_segmented_traces(monkeypatch, tmp_path):
    session, _factory, _models = _two_tool_candidate_session(monkeypatch, tmp_path)

    outcome = asyncio.run(session.turn_outcome("question"))

    tool_calls = session.last_tool_calls
    assert outcome.tool_calls == tool_calls
    candidate_calls = [c for c in tool_calls if c.get("candidate_id")]
    assert {c["candidate_id"] for c in candidate_calls} == {"candidate-1", "candidate-2"}
    # aggregator LLM call is never a tool call; only the two candidate calls exist.
    assert len(tool_calls) == 2
    assert all(c["name"] == "rag_search" for c in tool_calls)

    fusion = outcome.fusion
    assert fusion["candidate_statuses"] == {"candidate-1": "success", "candidate-2": "success"}
    assert fusion["model_ids"] == {"candidate-1": "p1", "candidate-2": "p2"}
    trace_events = outcome.trace_events
    assert any(ev.get("type") == "fusion" for ev in trace_events)
    candidate_events = [ev for ev in trace_events if ev.get("candidate_id")]
    assert {ev["candidate_id"] for ev in candidate_events} == {"candidate-1", "candidate-2"}


def test_turn_outcome_preserves_eval_shape(monkeypatch, tmp_path):
    session, _factory, _models = _two_tool_candidate_session(monkeypatch, tmp_path)

    outcome = asyncio.run(session.turn_outcome("question"))

    assert outcome.text == "fused"
    assert isinstance(outcome.tool_calls, list)
    for call in outcome.tool_calls:
        assert "name" in call and "args" in call


def test_recent_turns_exclude_candidate_answers(monkeypatch, tmp_path):
    session, _factory, _models = _two_tool_candidate_session(monkeypatch, tmp_path)

    asyncio.run(session.turn("question"))

    record = session.recent_turns[-1]
    assert record.user_input == "question"
    assert record.assistant_output == "fused"
    assert "a1" not in record.assistant_output
    assert "a2" not in record.assistant_output


def test_extended_thinking_keeps_canonical_tool_summaries_and_candidate_scoped_trace(
    monkeypatch,
    tmp_path,
):
    session, _factory, _models = _two_tool_candidate_session(monkeypatch, tmp_path)

    outcome = asyncio.run(session.turn_outcome("question"))
    snapshot = session.conversation_repository.load(session.session_id)
    turn = snapshot.document.turns[-1]
    trace_events = outcome.trace_events
    candidate_events = {
        event["candidate_id"]: event
        for event in trace_events
        if event.get("candidate_id")
    }

    assert turn.state == "completed"
    assert turn.assistant_output == "fused"
    assert [
        (activity.name, activity.status, activity.summary)
        for activity in turn.tool_activities
    ] == [
        ("rag_search", "ok", "Tool execution completed."),
        ("rag_search", "ok", "Tool execution completed."),
    ]
    assert candidate_events["candidate-1"]["args"] == {"q": "x"}
    assert candidate_events["candidate-2"]["args"] == {"q": "y"}
    assert candidate_events["candidate-1"]["id"] == "call-1"
    assert candidate_events["candidate-2"]["id"] == "call-1"


def test_no_active_skill_proposer_is_read_only(monkeypatch, tmp_path):
    factory = _Factory(scripts={"p1": [_answer("a1")]})
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=_default_models(), cfg=_cfg(tmp_path, proposer_models=["p1"]),
    )

    asyncio.run(session.turn("question"))

    state = _state_for(factory, "p1")
    assert state["effective_tools"] == [
        "rag_explore", "rag_search", "rag_get_context", "read_file",
    ]
    assert "bash" not in state["effective_tools"]
    assert state["active_skill"] is None
    assert state["skill_instructions"] is None


def test_default_proposer_state_excludes_bash_extra_mcp(monkeypatch, tmp_path):
    factory = _Factory(scripts={"p1": [_answer("a1")]})
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=_default_models(), cfg=_cfg(tmp_path, proposer_models=["p1"]),
    )
    session.extra_tools = [SimpleNamespace(name="extratool")]
    session.mcp_families = {"extratool": "web_search"}

    asyncio.run(session.turn("question"))

    state = _state_for(factory, "p1")
    assert "extratool" not in state["effective_tools"]
    assert "bash" not in state["effective_tools"]


def test_proposer_prompt_availability_matches_bound_tools(monkeypatch, tmp_path):
    factory = _Factory(scripts={"p1": [_answer("a1")]})
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=_default_models(), cfg=_cfg(tmp_path, proposer_models=["p1"]),
    )

    asyncio.run(session.turn("question"))

    state = _state_for(factory, "p1")
    prompt_text = "\n".join(str(m.content) for m in state["messages"])
    assert "[Tool availability]" in prompt_text
    assert "available_tools: rag_explore" in prompt_text
    assert "unavailable_tools: bash" in prompt_text


def _skill_resolution(effective):
    from agent.tools.access import ToolAccessResolution

    effective = tuple(effective)
    return ToolAccessResolution(
        global_tools=effective,
        skill_tools=(),
        effective_tools=effective,
        missing_required=(),
        missing_optional=(),
    )


def test_active_skill_proposer_keeps_instructions_with_read_only_intersection(
    monkeypatch, tmp_path,
):
    factory = _Factory(scripts={"p1": [_answer("a1")]})
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=_default_models(),
        cfg=_cfg(tmp_path, proposer_models=["p1"]),
    )
    session.active_skill_runtime = SimpleNamespace(
        name="paper",
        root=tmp_path,
        instructions="# Paper instructions",
        pinned_references={},
        tool_access=_skill_resolution(["read_file", "bash"]),
        includes=lambda name: name == "paper",
        context_block=lambda: "[Active skill]\nname: paper",
    )

    asyncio.run(session.turn("question"))

    state = _state_for(factory, "p1")
    assert state["active_skill"] == "paper"
    assert state["skill_instructions"] == "# Paper instructions"
    # read-only allowlist intersected with the skill's effective tools.
    assert state["effective_tools"] == ["read_file"]


def test_active_skill_effective_tools_intersect_read_only(monkeypatch, tmp_path):
    factory = _Factory(scripts={"p1": [_answer("a1")]})
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=_default_models(),
        cfg=_cfg(tmp_path, proposer_models=["p1"]),
    )
    session.active_skill_runtime = SimpleNamespace(
        name="paper",
        root=tmp_path,
        instructions="# Paper",
        pinned_references={},
        tool_access=_skill_resolution([
            "rag_explore", "rag_search", "rag_get_context", "bash",
        ]),
        includes=lambda name: name == "paper",
        context_block=lambda: "[Active skill]\nname: paper",
    )

    asyncio.run(session.turn("question"))

    state = _state_for(factory, "p1")
    assert state["effective_tools"] == [
        "rag_explore", "rag_search", "rag_get_context",
    ]
    assert "read_file" not in state["effective_tools"]
    assert "bash" not in state["effective_tools"]


def test_extended_records_configuration_error(monkeypatch, tmp_path):
    factory = _Factory()
    session = _make_session(
        monkeypatch, tmp_path, factory,
        models=_default_models(),
        cfg=_cfg(
            tmp_path,
            proposer_models=["p1"],
            thinking_rewrite_model="",
            thinking_reviewer_model="",
            thinking_repair_model="",
        ),
    )

    answer = asyncio.run(session.turn("question"))

    assert "thinking_rewrite_model" in answer
    assert factory.calls == []


@pytest.mark.parametrize("stage", ["rewrite", "aggregator", "reviewer", "repair"])
def test_extended_model_wait_cancels_and_persists_interrupted(monkeypatch, tmp_path, stage):
    class WaitingModel:
        def __init__(self):
            self.started = asyncio.Event()
            self.cleaned = asyncio.Event()

        def invoke(self, _messages):
            raise AssertionError("extended mode must not start a synchronous provider")

        async def ainvoke(self, _messages):
            self.started.set()
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0)
                self.cleaned.set()

    async def run():
        waiting = WaitingModel()
        factory = _Factory(scripts={
            "p1": [_answer("a1")], "p2": [_answer("a2")], "p3": [_answer("a3")],
            "session-writer": [_answer("Unmarked revised answer")],
        })
        models = _default_models()
        if stage == "repair":
            models["reviewer"] = QueuedModel([_review_json("revise", [_finding()])])
        models[stage] = waiting
        session = _make_session(
            monkeypatch, tmp_path, factory, models=models,
            cfg=_cfg(tmp_path, proposer_models=["p1", "p2", "p3"]),
        )
        task = asyncio.create_task(session.turn("Keep this user request."))
        await asyncio.wait_for(waiting.started.wait(), timeout=2)
        calls_before_cancel = len(factory.calls)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert waiting.cleaned.is_set()
        assert len(factory.calls) == calls_before_cancel
        saved = session.conversation_repository.load(session.session_id).document.turns[-1]
        assert saved.display_input == "Keep this user request."
        assert saved.state == "interrupted"
        assert saved.failure.code == "cancelled"
        assert saved.assistant_output is None

    asyncio.run(run())
