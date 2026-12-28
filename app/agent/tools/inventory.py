"""Single source of truth for the agent's local base tool inventory.

This module owns three things so prompts, graph binding, and skill policy
cannot drift apart:

1. the declarative metadata for the local base tools (knowledge-base search,
   file reading, shell);
2. the ordered tool-name list consumed by the graph and session;
3. the prompt block describing those tools, their selection policy, and the
   base workflow.

Only :func:`build_base_tools` instantiates tools. :func:`base_tool_names` and
:func:`render_base_tool_prompt` read static metadata only, so importing this
module or rendering the prompt never touches Chroma or any external service.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from agent.adapters.langchain.rag_tools import create_rag_tools
from agent.config import AgentConfig
from agent.tools.bash import create_bash_tool
from agent.tools.read_file import create_read_file_tool


@dataclass(frozen=True)
class BaseToolDoc:
    """Static description of one local base tool."""

    name: str
    family: str
    section: str
    description: str


# Declarative metadata: the ordered local base tools. Order here is the single
# source for graph binding order, name lists, and the rendered prompt.
BASE_TOOL_DOCS: tuple[BaseToolDoc, ...] = (
    BaseToolDoc(
        name="rag_explore",
        family="rag",
        section="Tools for this project's search index:",
        description=(
            "List what the index holds: folders with summaries, categories, tags, "
            "date range.\n"
            "   Use this first when you're unsure what the project contains."
        ),
    ),
    BaseToolDoc(
        name="rag_search",
        family="rag",
        section="Tools for this project's search index:",
        description=(
            "Semantic search with optional filters (folder_prefix, category, "
            "file_type, date range).\n"
            "   Use specific queries. You can search multiple times with "
            "different queries or filters."
        ),
    ),
    BaseToolDoc(
        name="rag_get_context",
        family="rag",
        section="Tools for this project's search index:",
        description=(
            "Expand a search result by retrieving surrounding chunks from the "
            "same file.\n"
            "   Use when a result looks relevant but you need more context."
        ),
    ),
    BaseToolDoc(
        name="read_file",
        family="file",
        section="Local file-reading tool (always available):",
        description=(
            "Read a local UTF-8 text file from an absolute or cwd-relative path.\n"
            "   Use this for local drafts, notes, reviewer comments, journal "
            "guidelines, and other local text files."
        ),
    ),
    BaseToolDoc(
        name="bash",
        family="shell",
        section="Shell tool (always available, but governed by runtime permission policy):",
        description=(
            "Execute a shell command. Governed by the active runtime permission policy\n"
            "   (prompting for approval when required); the user reads the `description` you supply to decide\n"
            "   whether to allow it.\n"
            "   Use only when no narrower tool fits — for example, listing or "
            "finding files when the\n"
            "   path is unknown (`ls`, `find`), quick disk inspection (`wc`, "
            "`du`, `head`), or one-off\n"
            "   pipelines the user explicitly asked for. Prefer `read_file` when it\n"
            "   applies. Always include a one-sentence `description` explaining "
            "your intent — vague\n"
            "   descriptions will be rejected by the user. If a call returns "
            "`approved: false`, do\n"
            "   not retry the same command; ask the user for a more specific "
            "path or alternative."
        ),
    ),
)

_BASE_TOOL_NAMES: tuple[str, ...] = tuple(doc.name for doc in BASE_TOOL_DOCS)

_TOOL_SELECTION_POLICY = """Tool selection policy:
- Questions about local files → prefer `read_file`.
- Filesystem enumeration or shell ops the user explicitly asked for → use `bash` (always with a clear description).
- Questions needing live external information → prefer Web Search MCP.
- If a tool family is not listed in the bound tools for this session, treat it as unavailable and fall back to what you have."""

_BASE_WORKFLOW = """Workflow:
- Use read_file when the answer depends on a local file.
- Stop searching and synthesize as soon as the available results provide enough relevant evidence. Don't keep searching for perfection.
- Give up gracefully: if results are empty, repetitive, or unrelated to the question, stop and state plainly that the evidence is not enough to answer.
- Do NOT make up information. Only answer based on tool results or your conversation with the user."""

_INDEX_WORKFLOW = """- For questions about the project's documents or notes, prefer these tools. When the question is vague, start with rag_explore, then use rag_search with filters based on what it lists.
- Use rag_get_context only when a result is clearly relevant but you need more of its surrounding text.
- The index holds the files as they were when the user last ran /index. Read a file with read_file when its current wording matters."""

INDEX_TOOL_NAMES: tuple[str, ...] = tuple(doc.name for doc in BASE_TOOL_DOCS if doc.family == "rag")


def tool_name(tool: Any) -> str:
    """Return a bound tool's name, falling back to its string form."""
    return getattr(tool, "name", str(tool))


def dedupe(names: Iterable[str]) -> list[str]:
    """Order-preserving de-duplication of non-empty tool names."""
    return list(dict.fromkeys(name for name in names if name))


def base_tool_names(extra_tools: list | None = None) -> list[str]:
    """Return the ordered local base tool names plus any extra tool names.

    Local base tools always win on name collisions: a same-named extra tool is
    dropped so the bound graph and prompt agree.
    """
    return dedupe([*_BASE_TOOL_NAMES, *(tool_name(tool) for tool in extra_tools or [])])

def build_base_tools(
    config: AgentConfig,
    extra_tools: list | None = None,
    *,
    bash_approval_handler=None,
    bash_command_runner=None,
    conversation_root: str | None = None,
) -> list:
    """Instantiate the local base tools, then append de-duplicated extra tools.

    The returned tool list is ordered to match :func:`base_tool_names`. Local
    base tools win on name collisions, so a same-named extra tool is ignored
    rather than bound twice.
    """
    bash_kwargs = {}
    if bash_approval_handler is not None:
        bash_kwargs["approval_handler"] = bash_approval_handler
    if bash_command_runner is not None:
        bash_kwargs["command_runner"] = bash_command_runner

    tools = [
        *create_rag_tools(config),
        create_read_file_tool(config, **({"conversation_root": conversation_root} if conversation_root is not None else {})),
        create_bash_tool(config, **bash_kwargs),
    ]
    seen = {tool_name(tool) for tool in tools}
    for extra in extra_tools or []:
        name = tool_name(extra)
        if name in seen:
            continue
        seen.add(name)
        tools.append(extra)
    return tools


def _render_docs(docs: Iterable[BaseToolDoc]) -> str:
    blocks: list[str] = []
    last_section: str | None = None
    for index, doc in enumerate(docs, start=1):
        if doc.section != last_section:
            blocks.append(doc.section)
            last_section = doc.section
        blocks.append(f"{index}. **{doc.name}** — {doc.description}")
    return "\n\n".join(blocks)


def render_base_tool_prompt() -> str:
    """Render the tools every session has, their selection policy, and the workflow.

    Reads only static text. It does not call :func:`build_base_tools` or read any store.
    """
    docs = (doc for doc in BASE_TOOL_DOCS if doc.name not in INDEX_TOOL_NAMES)
    return "\n\n".join([_render_docs(docs), _TOOL_SELECTION_POLICY, _BASE_WORKFLOW])


def render_index_tool_prompt() -> str:
    """Render the search tools, for a session whose project has an index."""
    docs = (doc for doc in BASE_TOOL_DOCS if doc.name in INDEX_TOOL_NAMES)
    return "\n\n".join(["[Project index]", _render_docs(docs), _INDEX_WORKFLOW])
