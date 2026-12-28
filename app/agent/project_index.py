"""The opened project's search index: where it lives, what it may read, and /index."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage
from rag import IndexPlan, IndexResult, apply_index, plan_index

from agent.config import AgentConfig
from agent.llm import get_chat_model
from agent.llm.text import invoke_text_messages
from agent.local_work import run_local_work
from agent.tools.read_file import is_sensitive_path

# One folder summary is a short request; it must not hold /index for the ten
# minutes a long answer may take. Thinking counts toward the token limit.
_SUMMARY_TIMEOUT_MS = 120_000
_SUMMARY_MAX_TOKENS = 8_192

_SHOWN_PATHS = 10


def project_index_directory(history_directory: str | Path) -> str:
    return str(Path(history_directory) / "index")


def cli_index_directory(state_dir: str, root: Path) -> str:
    """The chat CLI has no project; each folder it is started for has its own index."""
    digest = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:16]
    return str(Path(state_dir).expanduser() / "index" / f"{root.resolve().name or 'root'}-{digest}")


async def plan_project_index(root: Path, config: AgentConfig, *, private: Iterable[str | Path]) -> IndexPlan:
    """Compare the project with its index; *private* folders are never read."""
    roots = [Path(path).expanduser().resolve() for path in (*private, config.persist_dir)]

    def exclude(path: Path) -> bool:
        return is_sensitive_path(path) or any(path == root or path.is_relative_to(root) for root in roots)

    return await run_local_work(plan_index, root.resolve(), config, exclude=exclude)


async def apply_project_index(
    plan: IndexPlan, config: AgentConfig, *, progress: Callable[[int, int], None] | None = None,
) -> IndexResult:
    model = get_chat_model(replace(
        config, llm_request_timeout_ms=_SUMMARY_TIMEOUT_MS, llm_max_tokens=_SUMMARY_MAX_TOKENS,
    )) if plan.summarize else None
    return await run_local_work(
        apply_index, plan, config, progress=progress,
        complete=lambda prompt: invoke_text_messages(model, [HumanMessage(content=prompt)]),
    )


def plan_details(plan: IndexPlan, config: AgentConfig) -> dict[str, Any]:
    """What an approval has to show, including what leaves this computer."""
    details: dict[str, Any] = {
        "add": list(plan.added), "update": list(plan.changed), "remove": list(plan.removed),
    }
    if plan.summarize:
        details["foldersToSummarize"] = [folder or "(project root)" for folder in plan.summarize]
        details["sentToModel"] = f"file names and first lines of these folders, to {config.llm_model} (paid)"
    if plan.rebuild:
        details["note"] = "The index settings changed, so the whole index is written again."
    if plan.too_large:
        details["skippedOver1MB"] = list(plan.too_large)
    return details


def describe_plan(plan: IndexPlan) -> str:
    """One line for the approval and the reply."""
    return (
        f"{len(plan.added)} new, {len(plan.changed)} changed and {len(plan.removed)} removed file(s); "
        f"{len(plan.summarize)} folder summary request(s)"
    )


def render_plan(plan: IndexPlan, config: AgentConfig) -> str:
    """The plan as text for the terminal."""
    lines = [describe_plan(plan)]
    for label, value in plan_details(plan, config).items():
        if isinstance(value, str):
            lines.append(f"  {label}: {value}")
        elif value:
            shown = value[:_SHOWN_PATHS]
            more = [f"… {len(value) - len(shown)} more"] if len(value) > len(shown) else []
            lines += [f"  {label} ({len(value)}):", *(f"    {path}" for path in [*shown, *more])]
    return "\n".join(lines)


def up_to_date(plan: IndexPlan) -> str:
    skipped = f" {len(plan.too_large)} file(s) over 1 MB are left out." if plan.too_large else ""
    if not plan.texts:
        return "There is nothing to index: the project has no readable text files." + skipped
    return f"The index is up to date ({len(plan.texts)} files).{skipped}"


def render_result(plan: IndexPlan, result: IndexResult) -> str:
    return (
        f"Index updated: {result.files} file(s) written ({result.chunks} passages), "
        f"{len(plan.removed)} removed. {len(plan.texts)} files are searchable."
    )
