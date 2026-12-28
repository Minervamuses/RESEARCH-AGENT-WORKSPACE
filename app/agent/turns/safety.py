"""Final-response safety helpers shared by turn consumers."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable

from langchain_core.messages import HumanMessage, ToolMessage

from agent.llm.text import normalize_content


# Provider-internal markers of a tool call that arrived as text. They count only
# where a leak puts them: at the start of a line.
_SENTINEL_RE = re.compile(
    r"^[ \t]*(?:"
    r"<\s*[|｜]?\s*tool[\s_▁-]*calls?[\s_▁-]*(?:begin|end)\s*[|｜]?\s*>"
    r"|<\s*/?\s*tool_call\s*>"
    r"|<\s*[|｜]\s*DSML\s*[|｜]"
    r"|\[\s*/?\s*tool_calls?\s*\]"
    r"|tool[_▁-]+calls?[_▁-]+(?:begin|end)\b"
    r")",
    re.IGNORECASE | re.MULTILINE,
)
_CODE_RE = re.compile(r"^([ \t]*)(`{3,}|~{3,}).*?(?:^[ \t]*\2[`~]*[ \t]*$|\Z)|`[^`\n]+`", re.DOTALL | re.MULTILINE)
_ONLY_FENCE_RE = re.compile(r"\s*(`{3,}|~{3,})[^\n]*\n(.*?)\n?[ \t]*\1\s*\Z", re.DOTALL)


def content_text(content) -> str:
    """Flatten model content without discarding unknown content parts."""
    return normalize_content(content, drop_unknown_parts=False)


def find_content_tool_protocol_artifact(
    content,
    *,
    tool_names: Iterable[str] = (),
) -> str | None:
    """Detect structured tool-use blocks before content is flattened to text."""
    if not isinstance(content, list):
        return None

    names = {name.casefold() for name in tool_names if name}
    if not names:
        return None

    for part in content:
        if not isinstance(part, dict):
            continue
        part_type = str(part.get("type", "")).casefold()
        name = str(part.get("name", "")).casefold()
        if (
            part_type in {"tool_use", "tool_call", "function_call"}
            and name in names
            and any(key in part for key in ("input", "args", "arguments"))
        ):
            return "structured_tool_content"

        function = part.get("function")
        if not isinstance(function, dict):
            continue
        function_name = str(function.get("name", "")).casefold()
        if (
            part_type in {"tool_use", "tool_call", "function_call"}
            and function_name in names
            and any(key in function for key in ("input", "args", "arguments"))
        ):
            return "structured_tool_content"
    return None


def _call_end(text: str, start: int) -> int:
    """Index after the ``)`` closing the ``(`` at *start*; the text's end when it never closes."""
    depth, quote, position = 0, "", start
    while position < len(text):
        character = text[position]
        if quote:
            if character == "\\":
                position += 1
            elif character == quote:
                quote = ""
        elif character in "\"'":
            quote = character
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                return position + 1
        position += 1
    return len(text)


def find_tool_protocol_artifact(
    text: str,
    *,
    tool_names: Iterable[str] = (),
) -> str | None:
    """Return the kind of a tool call that leaked as text, or ``None`` for an answer.

    An answer may explain tools and show calls or JSON. Only a provider marker
    that starts a line, or a call or call envelope of a known tool that starts
    a line and runs to the end of the reply, is a leak. Code is ignored,
    unless the whole reply is one code block.
    """
    if not text:
        return None
    only = _ONLY_FENCE_RE.match(text)
    if only and re.search(rf"^[ \t]*{only[1]}[`~]*[ \t]*$", only[2], re.MULTILINE):
        only = None  # The first block ends earlier; this reply has several.
    text = only[2] if only else _CODE_RE.sub(lambda match: re.sub(r"[^\n]", " ", match[0]), text)
    text = text.rstrip()
    if _SENTINEL_RE.search(text):
        return "tool_protocol_sentinel"

    names = sorted({name for name in tool_names if name}, key=len, reverse=True)
    if not names:
        return None
    alternation = "|".join(re.escape(name) for name in names)
    call = re.compile(
        rf"[ \t]*(?:print\(\s*)?(?:default_api\.)?(?:{alternation})\s*(\()"
        rf"\s*(?=\)|\{{|[^\n)]{{0,300}}\b\w+\s*=)",
        re.IGNORECASE,
    )
    envelope = re.compile(
        rf"[\"']name[\"']\s*:\s*[\"'](?:{alternation})[\"']", re.IGNORECASE,
    )
    payload = re.compile(r"[\"'](?:args|arguments|input|parameters)[\"']\s*:", re.IGNORECASE)
    for line in re.finditer(r"^", text, re.MULTILINE):
        start = line.start()
        # One call after another, up to the end of the reply.
        position = start
        while (match := call.match(text, position)) is not None:
            position = _call_end(text, match.start(1))
            position += len(text[position:]) - len(text[position:].lstrip(" \t\r\n);,"))
            if position >= len(text):
                return "call_like_tool_protocol"
        rest = text[start:].lstrip(" \t")
        if rest[:1] in {"{", "["} and envelope.search(rest) and payload.search(rest):
            try:
                _value, end = json.JSONDecoder().raw_decode(rest)
            except ValueError:
                # Cut off, or written as a Python dict.
                end = len(rest)
            if not rest[end:].strip():
                return "serialized_tool_call"
    return None


# Why the provider ended the reply, as LangChain reports it (lower case).
_TRUNCATED_REASONS = frozenset({"max_tokens", "length"})
_BLOCKED_REASONS = frozenset({
    "safety", "recitation", "prohibited_content", "blocklist", "spii", "content_filter",
})


def finish_problem(message) -> str | None:
    """``truncated`` or ``blocked:<reason>`` when the provider did not finish the reply."""
    metadata = getattr(message, "response_metadata", None) or {}

    def reason(value) -> str:
        return str(getattr(value, "name", value) or "").rsplit(".", 1)[-1].casefold()

    blocked = reason((metadata.get("prompt_feedback") or {}).get("block_reason"))
    if blocked and blocked not in {"0", "block_reason_unspecified", "blocked_reason_unspecified"}:
        return f"blocked:{blocked}"
    finished = reason(metadata.get("finish_reason"))
    if finished in _TRUNCATED_REASONS:
        return "truncated"
    return f"blocked:{finished}" if finished in _BLOCKED_REASONS else None


def build_finish_notice(problem: str, *, user_input: str, has_text: bool) -> str:
    """Tell the author that this reply is not complete, and why."""
    chinese = _is_chinese(user_input)
    if problem == "truncated":
        if has_text:
            return "〔這則回答達到輸出長度上限，內容在此中斷，並不完整。〕" if chinese else (
                "[This answer reached the output length limit and stops here; it is incomplete.]")
        return "模型在產生回答之前就用完了輸出長度上限，沒有回答。請縮小問題範圍後重試。" if chinese else (
            "The model used up its output length limit before it wrote an answer. Please narrow the request and retry.")
    reason = problem.partition(":")[2].upper()
    if has_text:
        return f"〔模型服務中止了這則回答（{reason}），內容可能不完整。〕" if chinese else (
            f"[The model provider stopped this answer ({reason}); it may be incomplete.]")
    return f"模型服務拒絕產生這則回答（{reason}）。原樣重送通常會得到相同結果，請調整內容後再試。" if chinese else (
        f"The model provider refused to produce this answer ({reason}). Sending it again unchanged will "
        "usually give the same result; please change the request.")


def final_response_problem(
    text: str,
    *,
    tool_names: Iterable[str] = (),
    dropped_tool_calls: bool = False,
) -> str | None:
    """Classify an invalid user-visible response."""
    if not text.strip():
        return "empty_final_answer"
    artifact = find_tool_protocol_artifact(text, tool_names=tool_names)
    if artifact is not None:
        return artifact
    if dropped_tool_calls:
        return "dropped_tool_calls"
    return None


def last_user_text(messages: Iterable[object]) -> str:
    for message in reversed(list(messages)):
        if isinstance(message, HumanMessage):
            return content_text(message.content)
    return ""


def has_tool_results(messages: Iterable[object]) -> bool:
    return any(isinstance(message, ToolMessage) for message in messages)


def _is_chinese(text: str) -> bool:
    return bool(re.search(r"[\u3400-\u9fff]", text))


def build_recovery_message(*, user_input: str, had_tool_results: bool) -> str:
    """Return a deterministic Traditional-Chinese or English fallback."""
    if _is_chinese(user_input):
        if had_tool_results:
            return (
                "工具結果已取得，但本回合未能完成總結；已停止後續工具操作。"
                "請重試，或縮小問題範圍。"
            )
        return (
            "本回合未能產生可顯示的最終回答；已停止未完成的工具操作。"
            "請重試，或縮小問題範圍。"
        )
    if had_tool_results:
        return (
            "Tool results were received, but this turn could not produce a final "
            "summary. Further tool operations were stopped. Please retry or "
            "narrow the request."
        )
    return (
        "This turn could not produce a displayable final answer. Incomplete "
        "tool operations were stopped. Please retry or narrow the request."
    )


def build_empty_upstream_message(*, user_input: str, had_tool_results: bool) -> str:
    """Honest notice that the upstream model kept returning empty responses.

    Shown only after the in-turn retries are exhausted. It must state what
    actually happened — empty upstream replies, nothing new executed — and
    must never be produced by another model call, which could invent results.
    """
    if _is_chinese(user_input):
        if had_tool_results:
            return (
                "上游模型連續回傳空回應（重試後仍為空），本回合無法產生總結。"
                "先前已完成的工具結果不受影響，但沒有執行任何新的操作。"
                "這通常是模型服務暫時不穩定，請稍後重試。"
            )
        return (
            "上游模型連續回傳空回應（重試後仍為空），本回合沒有產生任何回答，"
            "也沒有執行任何工具操作。這通常是模型服務暫時不穩定，請稍後重試。"
        )
    if had_tool_results:
        return (
            "The upstream model returned empty responses repeatedly (still empty "
            "after retries), so this turn has no summary. Tool results already "
            "completed are unaffected, but no new operation was performed. This "
            "is usually transient provider instability; please retry."
        )
    return (
        "The upstream model returned empty responses repeatedly (still empty "
        "after retries), so this turn produced no answer and performed no tool "
        "operation. This is usually transient provider instability; please retry."
    )
