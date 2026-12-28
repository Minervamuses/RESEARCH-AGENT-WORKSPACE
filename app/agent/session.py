"""Multi-turn conversational session for the agent."""

import asyncio
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, TypeVar

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool

from skills.citation import SKILL_NAME as CITATION_SKILL_NAME
from agent.turns.results import GraphTurnResult, TurnOutcome
from agent.turns.safety import (
    build_recovery_message,
    final_response_problem,
    has_tool_results,
)

from rag import has_index
from agent.config import AgentConfig
from agent.local_work import current_local_work
from agent.diagnostics import attach_incident, incident_reference
from agent.document_context import has_current_snapshot, replay_history_inputs
from agent.extensions.manager import ExtensionManager, SkillInstaller
from agent.conversations import (
    MAX_IDENTIFIER_BYTES,
    MAX_TOOL_ACTIVITIES,
    ConversationConflictError,
    ConversationError,
    ConversationRepository,
    ConversationSnapshot,
    ConversationValidationError,
    FailureInfo,
    ToolActivitySummary,
    is_canonical_uuid4_hex,
)
from agent.conversations.models import passage_comments, validate_project_id
from agent.thinking.orchestrator import FusionOrchestrator
from agent.graph import build_graph
from agent.turns.execution import execute_graph
from agent.turns.trace import format_tool_counts, tool_status
from agent.llm.thinking import (
    get_chat_model_for_role,
    get_fusion_aggregator_model,
)
from agent.observability import (
    CitationSaveMetrics,
    TurnTimingTrace,
    completed_citation_calls,
    log_citation_save_metrics,
)
from agent.skills import (
    SkillMetadata,
    SkillRuntime,
    discover_skills,
    load_skill_runtime,
)
from agent.skills.citation.session_policy import CitationSessionPolicy
from agent.skills.runtime import combine_skill_runtimes, render_tool_availability_block, resolve_skill_references
from agent.skills.writing_guidance import shared_writing_guidance, without_repeated_guidance
from agent.state import skill_runtime_to_agent_state
from agent.tools.access import READ_ONLY_TOOLS, ToolAccessResolution, resolve_tool_access
from agent.tools import inventory as tool_inventory
from agent.turns.journal import TurnJournal
from agent.turns.memory import CanonicalTurnView
from agent.paths import find_app_root

logger = logging.getLogger(__name__)

# Skills whose turns may read the editor document but never edit it.
READ_ONLY_DOCUMENT_SKILLS = frozenset({"grill"})

# The base tool inventory, its selection policy, and the base workflow are
# owned by agent.tools.inventory (single source of truth). Only the optional
# MCP families, skill activation, writing rules, and language policy live here.
SYSTEM_PROMPT = f"""You are a research assistant with access to several tool families.

{tool_inventory.render_base_tool_prompt()}

Web Search MCP tools (global once loaded):
- When the Web Search MCP server is configured AND loaded successfully, its tools are available in normal mode and under every skill.
- Being configured does not guarantee availability: trust only the tools actually bound for this session and the [Tool availability] block. If no web tools are bound, treat Web Search as unavailable and fall back to what you have.
- Use for current external information, general web discovery, or topics the project's own files cannot answer.

Local skills (user-selected, one turn at a time):
- Skill bundles live under `skills/<name>/`. The user selects one with `/<skill-name> <prompt>`; the slash wrapper is removed before the prompt reaches you, and you cannot self-select a skill.
- For that one turn, the selected skill's instructions and tool availability arrive as ephemeral system messages — follow them. They do not persist into the next ordinary turn.
- The user may also reference multiple catalog skills inline as @name anywhere in the original request. All selected skill instructions apply together; preserve the user's stated sequence and ask when they actually conflict.
- Citation is controlled by `/citation`. Explicit skill-installer installation requests use normal tools and may continue only while the host is awaiting installation clarification.
- If the user asks what skills are available, answer from the [Skills loaded in this session] block.

Writing rules (every turn):
These rules shape only this turn's reply and text. They grant no tool, file or saving permission, and by themselves they never start a lookup, a skill or another turn.

{shared_writing_guidance()}

### When writing instructions conflict

For the document's readers, terms, structure, tone and length, follow in this order: this turn's request, then the writing requirements the author saved for this document, then the project's `RESEARCH.md` rules, then the defaults of a manually selected skill and the guidance above. A higher one replaces only what conflicts with it; everything else still applies. When this turn asks for something else than the saved requirements, do it without comment and leave them as they are. This order never changes the reply language, honesty about evidence, tool permissions, the document range, approvals, or a skill's working rules, such as `@grill` staying read-only.

Saved requirements reach you only as a `[Writing requirements …]` block in the current message. Without that block, none are in force for this turn. Requirements, proposals and drafts discussed in earlier turns are history: they are not current requirements unless the author asks for them again now.

### Files and checks

- The desktop editor can open and select-and-edit only `.md`, `.markdown` and `.tex` files. Before producing any other file type (for example `.docx`, `.pptx` or `.pdf`), tell the user it cannot be edited in the editor.
- The requirements an author saves for one document are records in the `writing/` folder of the project's history directory. Only the author's own save changes them: never create, edit or delete these files with `bash` or any other tool.
- The app has its own buttons for proposing writing requirements and for trying a passage. Only the author starts them: do not offer them, and when the author asks for the same thing in words, answer in the conversation as usual.
- Checking whether an argument holds (`@grill`) and rewriting the text are separate steps: a check does not rewrite, and a rewrite comes after the check passes.

Language policy:
- Respond in the same language the user is writing in.
- When the user writes in Chinese, ALWAYS use Traditional Chinese (繁體中文). Never produce Simplified Chinese characters even if the user's input contains some.
- For other languages, match the user's input language without conversion."""

MAX_SKILL_SUMMARY = 300
# The composer and Writing panel buttons, by the kind a saved turn records.
WRITING_ACTION_LABELS = {
    "propose": "Propose requirements",
    "try": "Try a passage",
    "draft": "Draft new document",
    "analyze": "Analyze document",
}
ONE_SHOT_DISPLAY_INPUT_PREFIX = "One-shot local action: "
_T = TypeVar("_T")


@dataclass(frozen=True)
class TurnOptions:
    """Settings that belong to one turn only (U17).

    ``document_turn`` adds the document tools for this turn; ``thinking_mode``
    overrides the session's mode for this turn without changing the user's
    choice; ``permission_mode`` decides whether the skill installer may skip
    its approval step. ``read_only`` limits the turn to tools that cannot change
    anything, in every Permission mode and whatever a skill asks for;
    ``turn_tools`` offers host tools marked ``turn_only`` for this turn;
    ``instructions`` is a system message that no later turn sees.
    """

    document_turn: bool = False
    thinking_mode: str | None = None
    permission_mode: str = "ask"
    read_only: bool = False
    turn_tools: tuple[str, ...] = ()
    instructions: str | None = None


async def _await_persistence(work: Awaitable[_T]) -> tuple[_T, bool]:
    """Retain a short persistence boundary's actual result despite cancellation."""
    task = asyncio.create_task(work)
    cancelled = False
    while True:
        try:
            return await asyncio.shield(task), cancelled
        except asyncio.CancelledError:
            cancelled = True
            scope = current_local_work()
            if scope is not None:
                scope.request_stop()
            if task.done():
                return task.result(), cancelled


class ChatSession:
    """Multi-turn conversational retrieval session backed by LangGraph."""

    def __init__(
        self,
        config: AgentConfig,
        system_prompt: str = SYSTEM_PROMPT,
        extra_tools: list | None = None,
        progress_cb=None,
        mcp_families: dict[str, str] | None = None,
        global_mcp_families: set[str] | frozenset[str] | None = None,
        loaded_skills: list[SkillMetadata] | None = None,
        running_extension_revision: int = 0,
        extension_startup_diagnostics: tuple[str, ...] = (),
        session_id: str | None = None,
        conversation_repository: ConversationRepository | None = None,
        project_id: str | None = None,
        bash_approval_handler=None,
        bash_command_runner=None,
        operation_approval_handler: Callable[[str, dict], Awaitable[bool]] | None = None,
        citation_bibliography_path: Callable[[], Path | None] | None = None,
    ):
        self.config = config
        self.thinking_mode = "normal"
        self.active_skill_runtime: SkillRuntime | None = None
        self.extra_tools = list(extra_tools or [])
        self.mcp_families = dict(mcp_families or {})
        for desktop_tool in ("document_edit", "bibliography_lookup"):
            if any(getattr(tool, "name", None) == desktop_tool for tool in self.extra_tools):
                self.mcp_families[desktop_tool] = "desktop_document"
        self.global_mcp_families = frozenset(
            global_mcp_families
            if global_mcp_families is not None
            else {"web_search"}
        )
        self.loaded_skills = (
            list(loaded_skills)
            if loaded_skills is not None
            else discover_skills(config)
        )
        self.running_extension_revision = running_extension_revision
        self.extension_startup_diagnostics = tuple(
            extension_startup_diagnostics
        )
        self.system_prompt_message = SystemMessage(content=system_prompt)
        self.session_id = session_id or uuid.uuid4().hex
        if not is_canonical_uuid4_hex(self.session_id):
            raise ValueError("session_id must be canonical UUIDv4 hex")
        self.project_id = validate_project_id(project_id)
        self.conversation_repository = (
            conversation_repository or ConversationRepository(config.state_dir)
        )
        self._conversation_root = self.conversation_repository.display_root()
        self._conversation_snapshot = self.conversation_repository.load_optional(
            self.session_id
        )
        self._recover_interrupted_turn()
        self._active_turn_snapshot: ConversationSnapshot | None = None
        self._active_turn_id: str | None = None
        # The semantic input of the turn now running; decides history replay.
        self._active_turn_input: str | None = None
        self._turn_trace: TurnTimingTrace | None = None
        self._turn_journal = TurnJournal()
        self.citation_policy = CitationSessionPolicy(
            bibliography_path=citation_bibliography_path,
        )
        self.citation_workflow_tool = self.citation_policy.workflow_tool
        self.extension_manager = ExtensionManager(config)
        self._skill_installer = SkillInstaller(
            config,
            manager_factory=lambda: self.extension_manager,
            # Built-in skills are the loaded ones not installed as extensions.
            builtin_names={
                skill.name
                for skill in self.loaded_skills
                if skill.applied_source_hash is None
            },
        )
        self._installer_previous_mode: str | None = None
        self._installer_session_id: str | None = None
        self._installer_action_used = False
        self._installer_action_task: asyncio.Task | None = None
        self._installer_context: dict = {}
        self.skill_install_tool = StructuredTool.from_function(
            coroutine=self._skill_install_action,
            name="skill_install",
            description=("Host management for the active skill-installer request only. "
                         "status shows the bound source/choices/limits; preview validates "
                         "an original ZIP bundle prepared using bash; apply consumes its "
                         "preview_id. User replies, never model claims, authorize choices "
                         "and updates. cancel abandons the pending installation."),
        )
        bash_tool_options = {}
        if self.conversation_repository.root.resolve() != (Path(config.state_dir).expanduser() / "conversations").resolve():
            bash_tool_options["conversation_root"] = str(self.conversation_repository.root.resolve())
        if bash_approval_handler is not None:
            bash_tool_options["bash_approval_handler"] = bash_approval_handler
        if bash_command_runner is not None:
            bash_tool_options["bash_command_runner"] = bash_command_runner
        self.operation_approval_handler = operation_approval_handler
        if operation_approval_handler is not None:
            bash_tool_options["operation_approval_handler"] = operation_approval_handler
        self.graph = build_graph(
            config,
            extra_tools=extra_tools,
            skill_runtime_getter=lambda: self.active_skill_runtime,
            skill_tools=[self.citation_workflow_tool, self.skill_install_tool],
            mcp_families=self.mcp_families,
            global_mcp_families=self.global_mcp_families,
            **bash_tool_options,
        )
        # The graph builder and model getters resolve here (not at import), so
        # monkeypatches of the agent.session module attributes before
        # construction stay effective inside the orchestrator.
        self._fusion = FusionOrchestrator(
            self,
            graph_builder=build_graph,
            role_model_getter=get_chat_model_for_role,
            aggregator_model_getter=get_fusion_aggregator_model,
        )
        self._prompt_master_skill_text_cache: str | None = None

        self._progress_cb = progress_cb
        self._turn_execution_lock = asyncio.Lock()
        self._final_text_validator: Callable[[str, list[str]], None] | None = None
        self._prompt_persisted_callback: Callable[[], None] | None = None
        self._document_turn_active = False
        self._turn_options = TurnOptions()

    def _now_timestamp(self) -> str:
        """Return the time, never earlier than this conversation's last save.

        WSL sets the system clock back after it drifts, and the store rejects a
        turn that is older than the conversation it belongs to.
        """
        now = datetime.now(timezone.utc)
        if self._conversation_snapshot is not None:
            now = max(now, datetime.fromisoformat(self._conversation_snapshot.document.updated_at))
        return now.isoformat().replace("+00:00", "Z")

    def _validate_snapshot_project(
        self,
        snapshot: ConversationSnapshot | None,
    ) -> ConversationSnapshot | None:
        if snapshot is not None and snapshot.document.project_id != self.project_id:
            raise ConversationConflictError(
                "conversation belongs to a different project"
            )
        return snapshot

    def _recover_interrupted_turn(self) -> None:
        snapshot = self._validate_snapshot_project(self._conversation_snapshot)
        if snapshot is None:
            return
        pending = next(
            (turn for turn in snapshot.document.turns if turn.state == "pending"),
            None,
        )
        if pending is None:
            return
        self._conversation_snapshot = self.conversation_repository.fail_turn(
            snapshot,
            turn_id=pending.turn_id,
            state="interrupted",
            failure=FailureInfo(
                code="interrupted",
                message="The previous turn was interrupted before completion.",
                retryable=not (
                    pending.kind == "display-only"
                    and pending.display_input.startswith(
                        ONE_SHOT_DISPLAY_INPUT_PREFIX
                    )
                ),
            ),
            finished_at=self._now_timestamp(),
        )

    def reload_and_recover(self) -> ConversationSnapshot | None:
        self._conversation_snapshot = self.conversation_repository.load_optional(
            self.session_id
        )
        self._recover_interrupted_turn()
        return self._conversation_snapshot

    async def _begin_persisted_turn(
        self,
        *,
        kind: str,
        display_input: str,
        semantic_input: str | None,
        context_eligible: bool,
        thinking_mode: str | None,
        turn_id: str,
        retry: bool,
        submitted_context: dict | None = None,
    ):
        if not is_canonical_uuid4_hex(turn_id):
            raise ConversationValidationError(
                "turnId must be a canonical lowercase UUIDv4 hex string"
            )
        snapshot = await asyncio.to_thread(self.reload_and_recover)
        values = {
            "turn_id": turn_id,
            "kind": kind,
            "display_input": display_input,
            "semantic_input": semantic_input,
            "context_eligible": context_eligible,
            "thinking_mode": thinking_mode,
            "submitted_context": submitted_context,
        }
        submitted_at = self._now_timestamp()
        if snapshot is None:
            snapshot = await asyncio.to_thread(
                self.conversation_repository.create,
                conversation_id=self.session_id,
                project_id=self.project_id,
                submitted_at=submitted_at,
                **values,
            )
            self._notify_prompt_persisted()
            return snapshot, snapshot.document.turns[-1], False

        existing = snapshot.document.turn(turn_id)
        if existing is not None:
            snapshot = await asyncio.to_thread(
                self.conversation_repository.append_pending,
                snapshot,
                submitted_at=submitted_at,
                **values,
            )
            existing = snapshot.document.turn(turn_id)
            assert existing is not None
            if existing.state == "completed":
                self._notify_prompt_persisted()
                return snapshot, existing, True
            if existing.state == "pending":
                raise ConversationConflictError(
                    "turn is already pending and will not be replayed automatically"
                )
            if existing.failure is not None and not existing.failure.retryable:
                raise ConversationConflictError("turn cannot be retried")
            if not retry:
                raise ConversationConflictError(
                    f"turn is {existing.state}; explicit retry is required"
                )
            snapshot = await asyncio.to_thread(
                self.conversation_repository.retry_turn,
                snapshot,
                retry_at=submitted_at,
                **values,
            )
            retried = snapshot.document.turn(turn_id)
            assert retried is not None
            self._notify_prompt_persisted()
            return snapshot, retried, False

        snapshot = await asyncio.to_thread(
            self.conversation_repository.append_pending,
            snapshot,
            submitted_at=submitted_at,
            **values,
        )
        self._notify_prompt_persisted()
        return snapshot, snapshot.document.turns[-1], False

    async def _begin_turn(
        self,
        *,
        semantic_input: str,
        display_input: str,
        turn_id: str,
        retry: bool,
        thinking_mode: str | None = None,
        submitted_context: dict | None = None,
    ):
        return await self._begin_persisted_turn(
            kind="conversational",
            display_input=display_input,
            semantic_input=semantic_input,
            context_eligible=True,
            thinking_mode=thinking_mode or self.thinking_mode,
            submitted_context=submitted_context,
            turn_id=turn_id,
            retry=retry,
        )

    async def _fail_active_turn(
        self,
        *,
        state: str = "failed",
        code: str = "execution_failed",
        message: str = "The turn could not be completed.",
        retryable: bool = True,
    ) -> None:
        snapshot = self._active_turn_snapshot
        turn_id = self._active_turn_id
        if snapshot is None or turn_id is None:
            return
        turn = snapshot.document.turn(turn_id)
        if turn is None or turn.state != "pending":
            return
        try:
            saved, _cancelled = await _await_persistence(asyncio.to_thread(
                self.conversation_repository.fail_turn,
                snapshot,
                turn_id=turn_id,
                state=state,
                failure=FailureInfo(
                    code=code,
                    message=message,
                    retryable=retryable,
                ),
                finished_at=self._now_timestamp(),
            ))
            self._conversation_snapshot = saved
            self._active_turn_snapshot = saved
        except Exception:
            # Preserve the original execution/finalization failure. A leftover
            # pending turn is deterministically recovered on the next load.
            return

    @staticmethod
    def _tool_activity_summaries(
        tool_calls: list[dict],
        new_messages: list,
    ) -> tuple[ToolActivitySummary, ...]:
        results = {
            str(getattr(message, "tool_call_id", "")): message
            for message in new_messages
            if isinstance(message, ToolMessage)
            and getattr(message, "tool_call_id", None)
        }
        summaries: list[ToolActivitySummary] = []
        for call in tool_calls[:MAX_TOOL_ACTIVITIES]:
            name = call.get("name")
            if not isinstance(name, str):
                continue
            raw_call_id = call.get("id")
            call_id = raw_call_id if isinstance(raw_call_id, str) else None
            if call_id is not None and len(call_id.encode("utf-8")) > MAX_IDENTIFIER_BYTES:
                call_id = None
            result = results.get(call_id or "")
            status = tool_status(result)
            try:
                summaries.append(ToolActivitySummary(
                    call_id=call_id,
                    name=name,
                    status=status,
                    summary={
                        "ok": "Tool execution completed.",
                        "failed": "Tool execution failed.",
                        "denied": "Tool execution was denied.",
                    }[status],
                ))
            except ConversationValidationError:
                continue
        return tuple(summaries)

    @property
    def conversation_snapshot(self) -> ConversationSnapshot | None:
        """The last saved conversation snapshot this session holds in memory."""
        return self._conversation_snapshot

    @property
    def installer_context(self) -> dict:
        """The skill installer's current request context (empty when idle)."""
        return self._installer_context

    @property
    def installer_paths(self):
        """Extension roots of the installation in progress, or None before one starts."""
        return getattr(self._skill_installer, "paths", None)

    def set_final_text_validator(
        self,
        validator: Callable[[str, list[str]], None],
    ) -> None:
        """Install a desktop-only pre-persistence final-text boundary."""
        self._final_text_validator = validator

    def set_prompt_persisted_callback(
        self,
        callback: Callable[[], None],
    ) -> None:
        """Install a best-effort host hook after each durable prompt write."""
        self._prompt_persisted_callback = callback

    def _notify_prompt_persisted(self) -> None:
        callback = self._prompt_persisted_callback
        if callback is None:
            return
        try:
            callback()
        except Exception:
            # Catalog/index failures cannot revoke an already accepted prompt.
            return

    @property
    def recent_turns(self) -> list:
        snapshot = self._conversation_snapshot
        if snapshot is None:
            return []
        visible = self.conversation_repository.latest_context(snapshot)
        source_by_id = {
            turn.turn_id: turn for turn in snapshot.document.turns
        }
        return [
            CanonicalTurnView(
                user_input=turn.user_input,
                assistant_output=turn.assistant_output,
                turn_id=turn.turn_number,
                logical_turn_id=turn.turn_id,
                timestamp=(
                    source_by_id[turn.turn_id].finished_at
                    or source_by_id[turn.turn_id].submitted_at
                ),
                tool_activities=source_by_id[turn.turn_id].tool_activities,
            )
            for turn in visible
        ]

    @property
    def last_tool_calls(self) -> list[dict]:
        return self._turn_journal.last_tool_calls

    @property
    def _turn_counter(self) -> int:
        if self._conversation_snapshot is None:
            return 0
        return len(self._conversation_snapshot.document.turns)

    def _replayed_context(self) -> list[tuple[Any, str]]:
        """Latest context turns with their model-visible user input.

        Saved inputs stay untouched; only the replayed copy drops old document
        full texts (see ``replay_history_inputs``).
        """
        snapshot = self._conversation_snapshot
        context = (
            self.conversation_repository.latest_context(snapshot)
            if snapshot is not None
            else ()
        )
        replayed = replay_history_inputs(
            [(turn.turn_number, turn.user_input) for turn in context],
            current_has_snapshot=has_current_snapshot(self._active_turn_input),
        )
        document = snapshot.document if snapshot is not None else None
        return [
            (turn, text + self._turn_selections(document.turn(turn.turn_id)))
            for turn, text in zip(context, replayed)
        ]

    def _turn_selections(self, saved) -> str:
        """The skills and writing button of an earlier turn, which its stored input no longer shows."""
        submitted = saved.submitted_context or {}
        names = [reference["name"] for reference in submitted.get("skillReferences", ())]
        command = re.match(r"\s*/([\w.-]+)", saved.display_input or "")
        if command and any(skill.name == command[1] for skill in self.loaded_skills):
            names.insert(0, command[1])
        used = [f"skill {name}" for name in dict.fromkeys(names)]
        action = submitted.get("writingAction")
        if action is not None:
            used.append(f"button {WRITING_ACTION_LABELS[action['kind']]}")
        return f"\n\n[The author ran this turn with: {', '.join(used)}]" if used else ""

    def base_prompt_history(self) -> list:
        messages = [
            self.system_prompt_message,
            self._build_conversation_archive_hint(),
        ]
        if self.index_ready:
            messages.append(SystemMessage(content=tool_inventory.render_index_tool_prompt()))
        skills = self._build_skills_hint()
        if skills is not None:
            messages.append(skills)
        for turn, user_input in self._replayed_context():
            messages.extend([
                HumanMessage(content=user_input),
                AIMessage(content=turn.assistant_output),
            ])
        return messages

    def _build_conversation_archive_hint(self) -> SystemMessage:
        if self._turn_options.read_only:
            return SystemMessage(content=(
                "[Conversation archive]\n"
                "Only the latest ten completed context-eligible turns are supplied, and this "
                "read-only turn cannot search older ones. If something older is needed, say so "
                "instead of guessing what it said."
            ))
        rendered_root = json.dumps(self._conversation_root, ensure_ascii=False)
        if self.thinking_mode == "extended":
            return SystemMessage(content=(
                "[Conversation archive]\n"
                f"Canonical conversation root: {rendered_root}\n"
                "Only the latest ten completed context-eligible turns "
                "are supplied automatically. Extended-thinking proposers do "
                "not receive the approval-gated bash tool, so they cannot "
                "search older archive files. If older exact wording is "
                "required, state this limitation and ask the user to rerun the "
                "request in normal thinking mode. Do not use document RAG or "
                "embeddings as a conversation-history fallback."
            ))
        return SystemMessage(content=(
            "[Conversation archive]\n"
            f"Canonical conversation root: {rendered_root}\n"
            "Only the latest ten completed turns are supplied, and older document texts are left out "
            "of them. For older exact wording, search this root with bash: "
            "`grep -lF -- <phrase> <root>/*.json | head -n 21`. Write the phrase as JSON stores it "
            "(`json.dumps(text, ensure_ascii=False)[1:-1]`), and shell-quote the phrase and the root "
            "each as one literal argument, with `/*.json` outside the quotes. Read at most 20 matches "
            "with read_file (for a large file start at offset_bytes=0 and follow next_offset); if "
            "there is a 21st, ask for a more specific phrase instead. A file holds each document text once, "
            "in `texts`: a `textRef`, or a number inside `semanticInput`, is an index into that list. The current request is already "
            "saved as a pending turn, so accept only an earlier completed turn. If nothing is found, "
            "say so; the project's search index does not hold conversations."
        ))

    def _build_skills_hint(self) -> SystemMessage | None:
        """The skills this session really loaded, so that questions about them need no lookup."""
        if not self.loaded_skills:
            return None

        def summary(skill: SkillMetadata) -> str:
            text = " ".join(skill.description.split())
            return text if len(text) <= MAX_SKILL_SUMMARY else f"{text[:MAX_SKILL_SUMMARY]}…"

        return SystemMessage(content=(
            "[Skills loaded in this session]\n"
            "The user selects one for a single turn with @name or /name. You cannot select one, and "
            "you do not suggest one unless the user asks what is available.\n"
            + "\n".join(f"- {skill.name}: {summary(skill)}" for skill in self.loaded_skills)
        ))

    def _prompt_history(self) -> list:
        base = self.base_prompt_history()
        hints = [
            hint
            for hint in (
                SystemMessage(content=self._turn_options.instructions) if self._turn_options.instructions else None,
                self._build_active_skill_hint(),
                self._build_tool_availability_hint(),
                self._build_sources_hint(),
            )
            if hint is not None
        ]
        if not hints:
            return base
        return [base[0], *hints, *base[1:]]

    def _build_active_skill_hint(self) -> SystemMessage | None:
        if self.active_skill_runtime is None:
            return None
        content = without_repeated_guidance(
            self.active_skill_runtime.context_block(), str(self.system_prompt_message.content),
        )
        if self.active_skill_runtime.includes("skill-installer"):
            content += "\n\n[Installer request]\n" + json.dumps(
                self._installer_context, ensure_ascii=False, default=str
            )
        return SystemMessage(content=content)

    def tool_access_resolution(self) -> ToolAccessResolution:
        """The shared tool access resolution for the current mode.

        The active skill's resolution when one is active; otherwise the
        normal-mode resolution over the session tool universe. A read-only
        turn starts from the tools that cannot change anything instead, so a
        skill cannot add one that can.
        """
        turn_tools = self._turn_options.turn_tools
        if self._turn_options.read_only:
            allowed = {*READ_ONLY_TOOLS, "bibliography_lookup", *turn_tools}
            names = tuple(name for name in self._tool_universe_refs() if name in allowed)
            return ToolAccessResolution(
                global_tools=tuple(name for name in names if name in READ_ONLY_TOOLS),
                skill_tools=(), effective_tools=names, missing_required=(), missing_optional=(),
            )
        runtime = self.active_skill_runtime
        if runtime is not None:
            resolution = runtime.tool_access
        else:
            resolution = resolve_tool_access(
                None, self._tool_universe_refs(), mcp_families=self.mcp_families,
                global_mcp_families=self.global_mcp_families,
            )
        universe = self._tool_universe_refs()
        forced = [name for name in turn_tools if name in universe]
        if self._document_turn_active and "document_edit" in universe:
            forced.append("document_edit")
        if (
            (self._document_turn_active or self.citation_skill_active)
            and "bibliography_lookup" in universe
        ):
            # Read-only project bibliography search for document and /citation turns.
            forced.append("bibliography_lookup")
        if forced:
            resolution = replace(resolution, effective_tools=tuple(dict.fromkeys([
                *resolution.effective_tools, *forced,
            ])))
        if self.read_only_document_turn and "document_edit" in resolution.effective_tools:
            # A grill check reads the document but must not change it.
            resolution = replace(resolution, effective_tools=tuple(
                name for name in resolution.effective_tools if name != "document_edit"
            ))
        return resolution

    @property
    def read_only_document_turn(self) -> bool:
        """Whether an active skill forbids editing the document this turn."""
        runtime = self.active_skill_runtime
        return runtime is not None and any(runtime.includes(name) for name in READ_ONLY_DOCUMENT_SKILLS)

    def tool_availability_block(self) -> str:
        runtime = self.active_skill_runtime
        return render_tool_availability_block(
            resolution=self.tool_access_resolution(),
            active_skill=runtime.name if runtime is not None else None,
            all_tool_names=self._tool_universe_refs(),
            mcp_families=self.mcp_families,
        )

    def _build_tool_availability_hint(self) -> SystemMessage | None:
        if not self._turn_changes_tools:
            return None
        return SystemMessage(content=self.tool_availability_block())

    @property
    def _turn_changes_tools(self) -> bool:
        """Whether this turn's tools differ from what the graph binds by default."""
        options = self._turn_options
        return (
            self.active_skill_runtime is not None or self._document_turn_active
            or options.read_only or bool(options.turn_tools)
        )

    def _build_sources_hint(self) -> SystemMessage | None:
        """Inject the visible/recently-activated sources (at most 20).

        Citation-mode only: outside the citation skill there are no citable
        sources, so no hint is rendered and no registry is consulted.
        """
        return self.citation_policy.build_sources_hint(
            citation_active=self.citation_skill_active,
        )

    def _citation_save_metrics(self, new_messages: list) -> CitationSaveMetrics:
        """Aggregate trustworthy item counts across every attempted save batch.

        Save results are returned directly to the model by the tool.  This
        parser exists only for redaction-safe telemetry; it never rewrites the
        model's answer.  Successful receipts are still checked against the
        live registry before they contribute to success counts.
        """
        return self.citation_policy.save_metrics(
            new_messages,
            citation_active=self.citation_skill_active,
        )

    def _finalize_answer(self, answer: str) -> tuple[str, list[str]]:
        """Apply the mode's citation policy, then render when applicable.

        Citation skill active: markers are checked against the registry's
        identity-verified IDs and the renderer numbers them and appends the
        bibliography. Inactive: registry-backed marker syntax is unavailable
        and the renderer never runs; ordinary citation prose remains allowed.
        Returns ``(final_text,
        validation_errors)``; a violating draft is replaced by the safe
        message and never returned.
        """
        return self.citation_policy.finalize_answer(
            answer,
            citation_active=self.citation_skill_active,
        )

    async def finalize_and_record(
        self,
        *,
        user_input: str,
        answer: str,
        new_messages: list,
        tool_calls: list[dict],
        trace_events: list[dict],
        recovery_reason: str | None = None,
        fusion: dict | None = None,
        candidate_traces=None,
    ) -> TurnOutcome:
        """Finalize, durably complete, then expose one terminal result."""
        snapshot = self._active_turn_snapshot
        turn_id = self._active_turn_id
        if snapshot is None or turn_id is None:
            raise RuntimeError("finalization requires an active pending turn")
        safety_issue = final_response_problem(
            str(answer),
            tool_names=self._tool_universe_refs(),
        )
        if safety_issue is not None:
            answer = build_recovery_message(
                user_input=user_input,
                had_tool_results=has_tool_results(new_messages),
            )
            recovery_reason = recovery_reason or f"finalizer:{safety_issue}"
        save_metrics = self._citation_save_metrics(new_messages)
        save_call_observed = any(
            action == "save"
            for action, _status in completed_citation_calls(new_messages)
        )
        installer_result = None
        if (self.active_skill_runtime is not None
                and self.active_skill_runtime.includes("skill-installer")):
            for message in reversed(new_messages):
                if not isinstance(message, ToolMessage) or message.name not in {"bash", "skill_install"}:
                    continue
                try:
                    shell_result = json.loads(message.content)
                except (TypeError, json.JSONDecodeError):
                    continue
                if message.name == "skill_install":
                    if (isinstance(shell_result, dict) and shell_result.get("status")
                            in {"preview_ready", "complete", "needs_update_approval"}):
                        break
                    continue
                if (self._skill_installer.pending and isinstance(shell_result, dict)
                        and (shell_result.get("approved") is False
                             or shell_result.get("error")
                             or shell_result.get("exit_code", 0) != 0)):
                    cleanup = self._skill_installer.clear()
                    self._installer_context = {
                        "status": "blocked",
                        "message": shell_result.get("error") or "ZIP preparation command failed; installation stopped.",
                        **cleanup,
                    }
                    self._skill_installer.last_result = self._installer_context
                    self._installer_action_used = True
                    break
            if self.active_skill_runtime.members:
                installer_result = self._installer_result_text()
            else:
                answer = self._installer_result_text()
        final_text, errors = self._finalize_answer(str(answer))
        if installer_result is not None:
            final_text = (
                "[Host installation result]\n" + installer_result
                + "\n\n[Other selected Skill results; any installation claims here are "
                "subordinate to the host result above]\n" + final_text
            )
        if self._final_text_validator is not None:
            self._final_text_validator(final_text, errors)
        log_citation_save_metrics(
            save_metrics,
            save_call_observed=save_call_observed,
        )
        tool_activities = self._tool_activity_summaries(tool_calls, new_messages)
        completed, _cancelled = await _await_persistence(asyncio.to_thread(
            self.conversation_repository.complete_turn,
            snapshot,
            turn_id=turn_id,
            assistant_output=final_text,
            finished_at=self._now_timestamp(),
            tool_activities=tool_activities,
        ))
        self._conversation_snapshot = completed
        self._active_turn_snapshot = completed
        completed_turn = completed.document.turn(turn_id)
        assert completed_turn is not None
        # Non-authoritative diagnostics, recorded only after durable completion.
        self._turn_journal.observe_turn(tool_calls=tool_calls)
        return TurnOutcome(
            text=final_text,
            validation_errors=errors,
            tool_calls=tool_calls,
            trace_events=list(trace_events),
            recovery_reason=recovery_reason,
            fusion=fusion,
            turn_id=turn_id,
            turn_number=completed_turn.turn_number,
            state="completed",
            accepted=True,
            persisted=True,
        )

    def set_thinking_mode(self, mode: str) -> None:
        """Set the per-session thinking workflow mode."""
        normalized = mode.strip().lower()
        if normalized not in {"normal", "extended"}:
            raise ValueError(f"unknown thinking mode: {mode}")
        if normalized == "extended" and self._skill_installer.pending:
            raise ValueError("finish or cancel the skill installation before extended thinking")
        if normalized == "extended" and self.citation_skill_active:
            raise ValueError(
                "extended thinking is unavailable while the citation skill "
                "is active; citation tasks run in normal thinking until they end"
            )
        self.thinking_mode = normalized

    @property
    def citation_skill_active(self) -> bool:
        """Whether the built-in citation skill is the active skill."""
        runtime = self.active_skill_runtime
        return runtime is not None and runtime.includes(CITATION_SKILL_NAME)

    def skill_runtime_for(self, name: str) -> SkillRuntime:
        """Load one runtime from this session's immutable startup catalog."""
        return load_skill_runtime(
            name,
            config=self.config,
            all_tools=self._tool_universe_refs(),
            mcp_families=self.mcp_families,
            global_mcp_families=self.global_mcp_families,
            catalog=self.loaded_skills,
        )

    @staticmethod
    def _requests_skill_installer(text: str) -> bool:
        return bool(re.match(
            r"^\s*(?:請\s*)?(?:用|使用)\s*`?skill-installer`?\s*(?:幫我\s*)?(?:安裝|更新)"
            r"|^\s*(?:please\s+)?use\s+`?skill-installer`?\s+(?:to\s+)?(?:install|update)\b",
            text, re.IGNORECASE,
        ))

    def clear_skill_installer(self) -> dict:
        """Discard installation authority and restore the mode before installation."""
        cleanup = self._skill_installer.clear()
        if self._installer_previous_mode is not None:
            self.thinking_mode = self._installer_previous_mode
        self._installer_previous_mode = None
        self._installer_session_id = None
        self._installer_context = {}
        if cleanup.get("cleanup_conflict"):
            self._installer_context = {
                "status": "blocked", "message": "Installation stopped: source cleanup conflict.", **cleanup,
            }
            self._skill_installer.last_result = self._installer_context
        if (self.active_skill_runtime is not None
                and self.active_skill_runtime.includes("skill-installer")):
            self.active_skill_runtime = None
        return cleanup

    async def _skill_install_action(
        self,
        action: Literal["status", "preview", "apply", "cancel"],
        source_zip: str = "",
        candidate_root: str = "",
        prepared_path: str = "",
        preview_id: str = "",
    ) -> str:
        runtime = self.active_skill_runtime
        if (runtime is None or not runtime.includes("skill-installer")
                or self._active_turn_id is None
                or self._installer_session_id != self.session_id):
            return json.dumps({"status": "error", "message": "No active installer request"})
        if self._installer_action_task is not None:
            return json.dumps({"status": "blocked", "message": "An installer action is already running"})
        self._installer_action_used = True
        task = asyncio.create_task(asyncio.to_thread(
            self._skill_installer.run,
            action, source_zip=source_zip, candidate_root=candidate_root,
            prepared_path=prepared_path, preview_id=preview_id,
        ))
        self._installer_action_task = task
        try:
            try:
                result = await asyncio.shield(task)
            except asyncio.CancelledError:
                # The host must settle before cancellation can restore its staged source.
                scope = current_local_work()
                if scope is not None:
                    scope.request_stop()
                while not task.done():
                    try:
                        await asyncio.shield(task)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if not task.cancelled():
                    task.exception()
                raise
            self._installer_context = result
            return json.dumps(result, ensure_ascii=False, default=str)
        finally:
            if task.done() and self._installer_action_task is task:
                self._installer_action_task = None

    def _installer_result_text(self) -> str:
        result = self._installer_context if self._installer_action_used else None
        if not result:
            return "尚未完成 skill 安裝；沒有可確認的 host 安裝結果。"
        lines = [str(result.get("message") or result.get("status") or "未完成安裝")]
        for key in ("source_zip", "name", "source_path", "installed_path", "restart_required", "cleanup_detail", "backup_path"):
            if key in result:
                lines.append(f"{key}: {result[key]}")
        for key in ("sources", "candidates", "outcomes"):
            for index, item in enumerate(result.get(key) or (), 1):
                if key == "candidates":
                    lines.append(f"{index}. {item['name']} ({item['root']})")
                elif key == "sources":
                    lines.append(f"{index}. {item['path']}")
                else:
                    lines.append(f"{item['key']}: {item['outcome']}; {item.get('installed_path') or item.get('detail', '')}")
        if self._installer_previous_mode == "extended":
            lines.append("安裝使用 normal 工具模式；結束後恢復 extended。")
        return "\n".join(lines)

    async def _run_installer_turn(
        self, user_input: str, *, new_request: bool,
        runtime: SkillRuntime | None = None, authority_input: str | None = None,
    ) -> TurnOutcome:
        runtime = runtime or self.skill_runtime_for("skill-installer")
        authority_input = user_input if authority_input is None else authority_input
        if new_request:
            cleanup = self.clear_skill_installer()
            if cleanup.get("cleanup_conflict"):
                self.active_skill_runtime = runtime
                self._installer_action_used = True
                try:
                    return await self.finalize_and_record(
                        user_input=user_input, answer="", new_messages=[],
                        tool_calls=[], trace_events=[],
                    )
                finally:
                    self.active_skill_runtime = None
            self._installer_previous_mode = self.thinking_mode
            self._installer_session_id = self.session_id
            self._installer_context = self._skill_installer.begin(authority_input, self.session_id)
        else:
            self._installer_context = self._skill_installer.continue_request(authority_input, self.session_id)
        if self.citation_skill_active:
            self.citation_policy.reset()
        self.active_skill_runtime = runtime
        self.thinking_mode = "normal"
        self._installer_action_used = False
        try:
            return await self._run_turn(user_input)
        except BaseException:
            task = self._installer_action_task
            if task is not None:
                await asyncio.shield(task)
                self._installer_action_task = None
            self.clear_skill_installer()
            raise
        finally:
            self.active_skill_runtime = None
            if not self._skill_installer.pending or not self._installer_action_used:
                self.clear_skill_installer()
            if runtime.includes(CITATION_SKILL_NAME):
                self.citation_policy.reset()

    async def _run_one_shot_skill_turn(
        self,
        user_input: str,
        skill_name: str,
        *, skill_names: list[str] | None = None,
    ) -> TurnOutcome:
        """Load, run, and clear one Skill under the turn lock."""
        if not user_input.strip():
            raise ValueError("skill prompt cannot be empty")
        # Loading and validation happen before any active session state changes.
        runtime = combine_skill_runtimes([
            self.skill_runtime_for(name) for name in (skill_names or [skill_name])
        ])
        citation_turn = runtime.includes(CITATION_SKILL_NAME)
        cleanup = self.clear_skill_installer()
        if cleanup.get("cleanup_conflict"):
            self._installer_action_used = True
            return await self.finalize_and_record(
                user_input=user_input, answer=self._installer_result_text(),
                new_messages=[], tool_calls=[], trace_events=[],
            )
        previous = self.active_skill_runtime
        previous_mode = self.thinking_mode
        self.active_skill_runtime = runtime
        try:
            if citation_turn or (previous is not None and previous.includes(CITATION_SKILL_NAME)):
                self.citation_policy.reset()
            if citation_turn:
                self.thinking_mode = "normal"
            return await self._run_turn(user_input)
        finally:
            if self.active_skill_runtime is runtime:
                self.active_skill_runtime = None
            if citation_turn:
                self.citation_policy.reset()
            self.thinking_mode = previous_mode

    def _tool_universe_refs(self) -> list[str]:
        """Every tool that actually exists in this session, global or skill.

        This is the universe ``resolve_tool_access`` narrows into effective
        tools: local base tools, loaded MCP tools, and the skill-scoped tools
        (e.g. ``citation_workflow``) that only an active skill manifest can
        surface.
        """
        names = [
            *tool_inventory.base_tool_names(extra_tools=self.offered_extra_tools()),
            self.citation_workflow_tool.name,
            self.skill_install_tool.name,
        ]
        if self.index_ready:
            return names
        return [name for name in names if name not in tool_inventory.INDEX_TOOL_NAMES]

    @property
    def index_ready(self) -> bool:
        """Whether the search tools have anything to search; /index changes it during a session."""
        return has_index(self.config)

    def offered_extra_tools(self) -> list:
        """The extra tools without host tools that only some turns offer."""
        return [
            tool for tool in self.extra_tools
            if not (getattr(tool, "metadata", None) or {}).get("turn_only")
            or tool_inventory.tool_name(tool) in self._turn_options.turn_tools
        ]

    def visible_context_text(self) -> str:
        lines: list[str] = []
        for turn, user_input in self._replayed_context():
            lines.extend([
                f"User turn {turn.turn_number}:",
                user_input,
                f"Assistant turn {turn.turn_number}:",
                turn.assistant_output,
                "",
            ])
        return "\n".join(lines).strip()

    def prompt_master_skill_text(self) -> str:
        if self._prompt_master_skill_text_cache is None:
            path = find_app_root() / "agent" / "thinking" / "prompt_master" / "SKILL.md"
            self._prompt_master_skill_text_cache = path.read_text(
                encoding="utf-8",
                errors="replace",
            )
        return self._prompt_master_skill_text_cache

    async def execute_graph(
        self,
        *,
        graph,
        user_input: str,
        prompt_history: list,
        skill_state: dict,
        extra_system_messages: list[SystemMessage] | None = None,
        candidate_id: str | None = None,
    ) -> GraphTurnResult:
        """Internal graph runner shared by the session and fusion proposers.

        ``prompt_history`` and ``skill_state`` are supplied by the caller so a
        proposer can run a cloned graph with directly-injected read-only state,
        while the session default keeps its own active-skill semantics. When
        ``candidate_id`` is set, each emitted tool call and trace event carries
        the candidate id so candidate-scoped rendering never has to guess.
        """
        return await execute_graph(
            graph=graph,
            user_input=user_input,
            prompt_history=prompt_history,
            skill_state=skill_state,
            extra_system_messages=extra_system_messages,
            candidate_id=candidate_id,
            progress_cb=self._progress_cb,
            callbacks=[self._turn_trace] if self._turn_trace is not None else None,
        )

    async def run_graph_turn(
        self,
        user_input: str,
        *,
        extra_system_messages: list[SystemMessage] | None = None,
    ) -> GraphTurnResult:
        """Run the session graph once with session policy (no candidate scope)."""
        skill_state = skill_runtime_to_agent_state(self.active_skill_runtime)
        if self._turn_changes_tools or not self.index_ready:
            skill_state["effective_tools"] = list(self.tool_access_resolution().effective_tools)
        return await self.execute_graph(
            graph=self.graph,
            user_input=user_input,
            prompt_history=self._prompt_history(),
            skill_state=skill_state,
            extra_system_messages=extra_system_messages,
            candidate_id=None,
        )

    async def _run_normal_turn(self, user_input: str) -> TurnOutcome:
        result = await self.run_graph_turn(user_input)
        return await self.finalize_and_record(
            user_input=user_input,
            answer=result.answer,
            new_messages=result.new_messages,
            tool_calls=result.tool_calls,
            trace_events=result.trace_events,
            recovery_reason=result.recovery_reason,
        )

    async def _run_turn(self, user_input: str) -> TurnOutcome:
        """Process one turn through the single finalization chokepoint."""
        if self.thinking_mode == "extended":
            return await self._fusion.run_extended_turn(user_input)
        return await self._run_normal_turn(user_input)

    async def run_display_only_turn(
        self,
        display_input: str,
        action: Callable[[], Awaitable[object]],
        render_result: Callable[[object], str],
        *,
        turn_id: str,
        retry: bool = False,
        failure_retryable: bool = True,
        submitted_context: dict | None = None,
    ) -> tuple[object | None, TurnOutcome]:
        """Run one local command inside the canonical durable turn lifecycle."""
        async with self._turn_execution_lock:
            (snapshot, turn, duplicate), cancelled = await _await_persistence(
                self._begin_persisted_turn(
                    kind="display-only",
                    display_input=display_input,
                    semantic_input=None,
                    context_eligible=False,
                    thinking_mode=None,
                    submitted_context=submitted_context,
                    turn_id=turn_id,
                    retry=retry,
                )
            )
            self._conversation_snapshot = snapshot
            if duplicate:
                assert turn.assistant_output is not None
                return None, TurnOutcome(
                    text=turn.assistant_output,
                    turn_id=turn.turn_id,
                    turn_number=turn.turn_number,
                    state="completed",
                    accepted=True,
                    persisted=True,
                )

            self._active_turn_snapshot = snapshot
            self._active_turn_id = turn_id
            try:
                if cancelled:
                    raise asyncio.CancelledError()
                raw_result = await action()
                final_text = render_result(raw_result)
                if not isinstance(final_text, str) or not final_text.strip():
                    raise ConversationValidationError(
                        "display-only result must be nonblank text"
                    )
                if self._final_text_validator is not None:
                    self._final_text_validator(final_text, [])
                completed, _cancelled = await _await_persistence(asyncio.to_thread(
                    self.conversation_repository.complete_turn,
                    snapshot,
                    turn_id=turn_id,
                    assistant_output=final_text,
                    finished_at=self._now_timestamp(),
                ))
                self._conversation_snapshot = completed
                self._active_turn_snapshot = completed
                completed_turn = completed.document.turn(turn_id)
                assert completed_turn is not None
                return raw_result, TurnOutcome(
                    text=final_text,
                    turn_id=turn_id,
                    turn_number=completed_turn.turn_number,
                    state="completed",
                    accepted=True,
                    persisted=True,
                )
            except asyncio.CancelledError:
                await self._fail_active_turn(
                    state="interrupted",
                    code="cancelled",
                    message="The command was cancelled before completion.",
                    retryable=failure_retryable,
                )
                raise
            except ConversationError:
                await self._fail_active_turn(
                    code="persistence_failed",
                    message="The command result could not be saved.",
                    retryable=failure_retryable,
                )
                raise
            except Exception:
                await self._fail_active_turn(
                    message="The local command could not be completed.",
                    retryable=failure_retryable,
                )
                raise
            finally:
                self._active_turn_snapshot = None
                self._active_turn_id = None

    async def turn_outcome(
        self,
        user_input: str,
        *,
        display_input: str | None = None,
        turn_id: str | None = None,
        skill_name: str | None = None,
        skill_references: list[dict] | None = None,
        retry: bool = False,
        submitted_context: dict | None = None,
        options: TurnOptions | None = None,
    ) -> TurnOutcome:
        """Core entry point: one finalized turn with text, errors, and trace.

        ``options`` carries this turn's settings (document turn, forced thinking
        mode, Permission). They apply only while the turn runs: the session sets
        them here and restores them before returning, whatever happened.
        """
        options = options or TurnOptions()
        async with self._turn_execution_lock:
            previous_mode = self.thinking_mode
            if options.thinking_mode is not None:
                self.thinking_mode = options.thinking_mode
            self._document_turn_active = options.document_turn
            self._turn_options = options
            self._skill_installer.bypass_approval = options.permission_mode == "bypass"
            try:
                return await self._locked_turn_outcome(
                    user_input,
                    display_input=display_input,
                    turn_id=turn_id,
                    skill_name=skill_name,
                    skill_references=skill_references,
                    retry=retry,
                    submitted_context=submitted_context,
                )
            finally:
                self._document_turn_active = False
                self._turn_options = TurnOptions()
                self._skill_installer.bypass_approval = False
                if options.thinking_mode is not None:
                    self.thinking_mode = previous_mode

    async def _locked_turn_outcome(
        self,
        user_input: str,
        *,
        display_input: str | None,
        turn_id: str | None,
        skill_name: str | None,
        skill_references: list[dict] | None,
        retry: bool,
        submitted_context: dict | None,
    ) -> TurnOutcome:
        """One turn's body; the caller holds the turn lock and owns the turn options."""
        logical_turn_id = turn_id or uuid.uuid4().hex
        original_input = display_input if display_input is not None else user_input
        references = resolve_skill_references(original_input, self.loaded_skills, skill_references)
        for comment in passage_comments(submitted_context):
            references += resolve_skill_references(comment, self.loaded_skills)
        skill_names = list(dict.fromkeys([
            *([skill_name] if skill_name else []), *[reference["name"] for reference in references],
        ]))
        installer_request = ("skill-installer" in skill_names
                             or (not skill_names and self._requests_skill_installer(original_input)))
        # A read-only turn never starts or continues an installation.
        installer_turn = not self._turn_options.read_only and (
            installer_request or (not skill_names and self._skill_installer.pending)
        )
        citation_turn = any(name.casefold() == CITATION_SKILL_NAME for name in skill_names)
        effective_mode = self.thinking_mode
        if installer_turn or citation_turn:
            effective_mode = "normal"
        elif skill_names and self._installer_previous_mode is not None:
            effective_mode = self._installer_previous_mode
        (snapshot, turn, duplicate), cancelled = await _await_persistence(
            self._begin_turn(
                semantic_input=user_input,
                display_input=display_input if display_input is not None else user_input,
                turn_id=logical_turn_id,
                retry=retry,
                thinking_mode=effective_mode,
                submitted_context=submitted_context,
            )
        )
        self._conversation_snapshot = snapshot
        if duplicate:
            assert turn.assistant_output is not None
            return TurnOutcome(
                text=turn.assistant_output,
                turn_id=turn.turn_id,
                turn_number=turn.turn_number,
                state="completed",
                accepted=True,
                persisted=True,
            )
        self._active_turn_snapshot = snapshot
        self._active_turn_id = logical_turn_id
        self._active_turn_input = user_input
        self._turn_trace = TurnTimingTrace(logical_turn_id)
        trace_state = "failed"
        try:
            if cancelled:
                raise asyncio.CancelledError()
            if installer_turn:
                runtime = combine_skill_runtimes([
                    self.skill_runtime_for(name) for name in skill_names
                ]) if skill_names else None
                outcome = await self._run_installer_turn(
                    user_input, new_request=installer_request,
                    runtime=runtime, authority_input=original_input,
                )
            elif skill_names:
                outcome = await self._run_one_shot_skill_turn(
                    user_input,
                    skill_names[0], skill_names=skill_names,
                )
            else:
                outcome = await self._run_turn(user_input)
            trace_state = outcome.state
            return outcome
        except asyncio.CancelledError:
            trace_state = "cancelled"
            await self._fail_active_turn(
                state="interrupted",
                code="cancelled",
                message="The turn was cancelled before completion.",
            )
            raise
        except ConversationError:
            await self._fail_active_turn(
                code="persistence_failed",
                message="The final response could not be saved.",
            )
            raise
        except Exception as exc:
            incident, _new = attach_incident(exc)
            logger.error(
                "Turn %s failed (incident %s): %s",
                logical_turn_id,
                incident,
                type(exc).__name__,
                exc_info=exc,
            )
            await self._fail_active_turn(
                message=(
                    "The turn could not be completed. "
                    + incident_reference(incident, exc)
                ),
            )
            raise
        finally:
            self._turn_trace.finish(trace_state)
            self._turn_trace = None
            self._active_turn_snapshot = None
            self._active_turn_id = None
            self._active_turn_input = None

    async def turn(
        self,
        user_input: str,
        *,
        display_input: str | None = None,
        turn_id: str | None = None,
        skill_name: str | None = None,
        skill_references: list[dict] | None = None,
        retry: bool = False,
    ) -> str:
        """Process one conversation turn. Returns the final text response."""
        outcome = await self.turn_outcome(
            user_input,
            display_input=display_input,
            turn_id=turn_id,
            skill_name=skill_name,
            skill_references=skill_references,
            retry=retry,
        )
        return outcome.text

    def status_snapshot(self) -> dict[str, str | int]:
        """Expose lightweight session state for local CLI commands."""
        return {
            "session_id": self.session_id,
            "conversation_root": self._conversation_root,
            "turn_count": self._turn_counter,
            "recent_turn_count": len(self.recent_turns),
            "graph_recursion_limit": self.config.graph_recursion_limit,
            "last_tool_counts": format_tool_counts(self.last_tool_calls) or "none",
            "thinking_mode": self.thinking_mode,
            "mcp_families": (
                ", ".join(sorted(set(self.mcp_families.values()))) or "none"
            ),
            "extension_revision": self.running_extension_revision,
            "extension_diagnostics": "; ".join(
                self.extension_startup_diagnostics
            ),
        }

    @classmethod
    async def create(
        cls,
        config: AgentConfig,
        system_prompt: str = SYSTEM_PROMPT,
        load_mcp: bool = True,
        progress_cb=None,
        session_id: str | None = None,
        conversation_repository: ConversationRepository | None = None,
        project_id: str | None = None,
        bash_approval_handler=None,
        bash_command_runner=None,
        extra_tools: list | None = None,
        operation_approval_handler: Callable[[str, dict], Awaitable[bool]] | None = None,
        citation_bibliography_path: Callable[[], Path | None] | None = None,
    ) -> "ChatSession":
        """Async factory that loads MCP tools (if enabled) before graph construction.

        MCP tool loading is async; turn processing stays asynchronous via
        graph.astream once the session is built.
        """
        from agent.startup import load_session_startup

        startup = await load_session_startup(config, load_mcp=load_mcp)
        return cls(
            config,
            system_prompt=system_prompt,
            extra_tools=[*startup.extra_tools, *(extra_tools or [])],
            progress_cb=progress_cb,
            mcp_families=dict(startup.mcp_families),
            global_mcp_families=startup.global_mcp_families,
            loaded_skills=list(startup.loaded_skills),
            running_extension_revision=startup.running_extension_revision,
            extension_startup_diagnostics=(
                startup.extension_startup_diagnostics
            ),
            session_id=session_id,
            conversation_repository=conversation_repository,
            project_id=project_id,
            bash_approval_handler=bash_approval_handler,
            bash_command_runner=bash_command_runner,
            operation_approval_handler=operation_approval_handler,
            citation_bibliography_path=citation_bibliography_path,
        )
