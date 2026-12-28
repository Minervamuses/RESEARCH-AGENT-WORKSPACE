"""An answer is replaced only when it is a leaked tool call; a cut-off answer says so."""

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent.config import AgentConfig
from agent.graph import build_graph
from agent.desktop.approvals import _parameters_summary
from agent.tools.bash import _run_bash
from agent.tools.policy_node import ApprovalNotOffered
from agent.tools.read_file import is_sensitive_path
from agent.turns.safety import find_tool_protocol_artifact, finish_problem
from agent.turns.trace import tool_status
from skills.citation.gate import check_citations

TOOLS = ("rag_search", "document_edit", "citation_workflow")

ANSWERS = {
    "chinese prose with a call": "你可以用 rag_search(query=\"...\") 查知識庫，再決定要不要引用。",
    "inline json": 'The model sends `{"name": "rag_search", "args": {"query": "x"}}` and waits.',
    "call in a fence": "範例：\n\n```python\nrag_search(query=\"x\")\n```\n\n執行後會回傳段落。",
    "fence at the end": "The call looks like this:\n\n```json\n{\"name\": \"rag_search\", \"args\": {}}\n```",
    "a fence at each end": "```bash\nls\n```\nThe agent would then call:\n```\nrag_search(query=\"x\")\n```",
    "quoted marker": "Some models print `<tool_call>` when a call leaks.",
    "marker mid-sentence": "A leaked reply contains <tool_call> before the JSON.",
    "numbered list": "1. rag_search(query=\"x\") finds passages.\n2. document_edit(action=\"replace\") edits.",
    "line starts with a call": "rag_search(query=\"x\") 會先查知識庫。\n\n接著整理結果。",
    "json then prose": '{"name": "rag_search", "args": {"query": "x"}}\n\n上面是一次呼叫的內容。',
    "other function": "print(model.fit(x=1))",
}

LEAKS = {
    "bare call": 'rag_search(query="attention", k=5)',
    "json argument": 'citation_workflow({"action":"sources","page":5})',
    "preamble then call": '我先查一下。\n\nrag_search(query="attention (2017)")',
    "two calls": 'rag_search(query="a")\nrag_search(query="b")',
    "gemini": 'print(default_api.rag_search(query="x"))',
    "gemini without print": 'default_api.rag_search(query="x")',
    "deepseek": "<｜tool▁calls▁begin｜>rag_search",
    "dsml": '<｜DSML｜function_calls>\n<｜DSML｜invoke name="rag_search">',
    "mistral": '[TOOL_CALLS][{"name": "rag_search", "arguments": {}}]',
    "preamble then tag": 'Let me look.\n<tool_call>\n{"name": "rag_search"}\n</tool_call>',
    "envelope": '{"name":"rag_search","args":{"query":"x"}}',
    "tool_use": '{"type":"tool_use","name":"rag_search","input":{"query":"x"}}',
    "arguments first": '{"arguments": {"query": "x"}, "name": "rag_search"}',
    "python dict": "{'name': 'rag_search', 'args': {'query': 'x'}}",
    "cut off": '{"name":"rag_search","args":{"query":"x',
    "one fence only": '```json\n{"name": "rag_search", "args": {"query": "x"}}\n```',
}


@pytest.mark.parametrize("text", ANSWERS.values(), ids=ANSWERS.keys())
def test_an_answer_about_tools_is_shown(text):
    assert find_tool_protocol_artifact(text, tool_names=TOOLS) is None


@pytest.mark.parametrize("text", LEAKS.values(), ids=LEAKS.keys())
def test_a_leaked_call_is_caught(text):
    assert find_tool_protocol_artifact(text, tool_names=TOOLS) is not None


@pytest.mark.parametrize("active", [True, False])
@pytest.mark.parametrize("text", [
    'df[["a", "b"]]', "[[wiki page]]", "if [[ -f x ]]; then", "[[tool.poetry.source]]", "x[[1]]",
    "~~~\n[[cite:src-x]]\n~~~",
])
def test_other_double_brackets_are_text(text, active):
    assert check_citations(text, verified_source_ids=set(), citation_active=active) == []


@pytest.mark.parametrize("metadata,expected", [
    ({"finish_reason": "MAX_TOKENS"}, "truncated"),
    ({"finish_reason": "length"}, "truncated"),
    ({"finish_reason": "RECITATION"}, "blocked:recitation"),
    ({"finish_reason": "content_filter"}, "blocked:content_filter"),
    ({"prompt_feedback": {"block_reason": "SAFETY"}}, "blocked:safety"),
    ({"prompt_feedback": {"block_reason": 0}, "finish_reason": "STOP"}, None),
    ({"finish_reason": "stop"}, None),
    ({"finish_reason": "something_new"}, None),
    ({}, None),
])
def test_finish_reasons(metadata, expected):
    assert finish_problem(AIMessage(content="x", response_metadata=metadata)) == expected


@pytest.mark.parametrize("reply,calls,shown", [
    (AIMessage(content="前半段", response_metadata={"finish_reason": "MAX_TOKENS"}), 1, "前半段\n\n〔這則回答達到輸出長度上限"),
    (AIMessage(content="", response_metadata={"finish_reason": "MAX_TOKENS"}), 1, "沒有回答"),
    (AIMessage(content="", response_metadata={"finish_reason": "RECITATION"}), 1, "RECITATION"),
    (AIMessage(content="", response_metadata={"finish_reason": "STOP"}), 3, "連續回傳空回應"),
    (AIMessage(content="完整", response_metadata={"finish_reason": "STOP"}), 1, "完整"),
])
def test_an_incomplete_reply_is_named_and_not_requested_again(monkeypatch, tmp_path, reply, calls, shown):
    sent = []

    class Model:
        def bind_tools(self, _tools):
            return self

        def invoke(self, messages):
            sent.append(messages)
            return reply.model_copy()

    monkeypatch.setattr("agent.graph.get_chat_model", lambda _config: Model())
    graph = build_graph(AgentConfig(persist_dir=str(tmp_path)))
    result = graph.invoke({"messages": [HumanMessage(content="請說明")]})
    assert len(sent) == calls
    assert shown in result["messages"][-1].content


@pytest.mark.parametrize("content,status,expected", [
    (json.dumps({"approved": False, "error": "x"}), "success", "denied"),
    (json.dumps({"approved": True, "exit_code": 1}), "success", "ok"),
    ("Tool error: operation denied by user: skill_install", "error", "denied"),
    ("Tool error: tool not available in the current mode: bash", "error", "denied"),
    ("Tool error: operation approval failed: bash", "error", "failed"),
    ("plain text", "success", "ok"),
])
def test_one_status_for_the_live_event_and_the_saved_turn(content, status, expected):
    assert tool_status(ToolMessage(content=content, tool_call_id="c", status=status)) == expected


@pytest.mark.parametrize("name,blocked", [
    ("tokenization.md", False), ("token-economy.tex", False), ("secretary-notes.md", False),
    ("token.json", True), ("secrets.prod.json", True), ("credentials", True), (".env", True),
])
def test_only_credential_file_names_are_blocked(tmp_path, name, blocked):
    assert is_sensitive_path(tmp_path / name) is blocked


def test_a_long_list_is_counted_in_the_approval_instead_of_being_refused():
    works = [{"path": f"notes/{'x' * 90}-{index}.md"} for index in range(300)]
    summary = _parameters_summary({"remove": works})
    assert len(summary.encode("utf-8")) <= 8192
    assert "300 in total" in summary and works[0]["path"] in summary
    assert json.loads(_parameters_summary({"a": 1})) == {"a": 1}


def test_a_command_that_was_never_offered_is_not_called_a_user_denial():
    def handler(*_args):
        raise ApprovalNotOffered("approval was not requested")

    result = json.loads(_run_bash("echo hi", "say hi", 5, approval_handler=handler))
    assert result["approved"] is False
    assert result["error"] == "approval was not requested"
