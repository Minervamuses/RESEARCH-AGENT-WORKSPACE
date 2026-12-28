"""Backend child for the crash tests: the real server, session, tools and storage.

Only the chat model is scripted. ``CRASH_TEST_CHECKPOINT`` names the one place
where this process stops and waits for its parent to kill it.
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from langchain_core.messages import AIMessage, ToolMessage

import agent.graph
from agent.conversations import ConversationRepository
from agent.desktop import server
from agent.skills.citation.session_policy import CitationSessionPolicy

ROOT = Path(os.environ["CRASH_TEST_ROOT"])


def checkpoint(name: str) -> None:
    if name == os.environ.get("CRASH_TEST_CHECKPOINT"):
        (ROOT / "reached").touch()
        threading.Event().wait()


class ScriptedModel:
    def bind_tools(self, *_args, **_kwargs):
        return self

    async def ainvoke(self, messages, *_args, **_kwargs):
        checkpoint("before_provider")
        with (ROOT / "effects").open("a") as handle:
            handle.write("provider\n")
        prompt = "\n".join(str(message.content) for message in messages if message.type == "human")
        if "run the tool" in prompt and not isinstance(messages[-1], ToolMessage):
            return AIMessage("", tool_calls=[{"id": "call-1", "name": "bash", "args": {
                "command": f"echo tool >> '{ROOT}/effects'; sleep 3", "description": "Record one effect.",
            }}])
        if "forge a citation" in prompt:
            return AIMessage("A claim [[cite:forged-source]].")
        return AIMessage("Scripted answer.")


def after(owner: type, name: str, hook) -> None:
    """Call ``hook(result, *args)`` when the real method returns."""
    original = getattr(owner, name)

    def wrapped(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        hook(result, *args)
        return result

    setattr(owner, name, wrapped)


def before_prompt(original):
    def wrapped(self, payload, document):
        if document.turns and document.turns[-1].state == "pending":
            checkpoint("before_prompt_temp")
        return original(self, payload, document)
    return wrapped


if __name__ == "__main__":
    agent.graph.get_chat_model = lambda _config=None: ScriptedModel()
    ConversationRepository._write_validated_temp = before_prompt(ConversationRepository._write_validated_temp)
    after(ConversationRepository, "_write_validated_temp", lambda _path, _payload, document: (
        document.turns and document.turns[-1].state == "completed" and checkpoint("completed_temp_written")
    ))
    after(ConversationRepository, "complete_turn", lambda *_: checkpoint("after_completed_commit"))
    after(CitationSessionPolicy, "finalize_answer", lambda result, *_: (
        result[1] and checkpoint("after_citation_rejection")
    ))
    sys.exit(server.main())
