"""Application service exposed through the structured desktop protocol."""

from __future__ import annotations

import asyncio
import importlib.metadata
import os
import platform
import sys
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from langchain_core.tools import StructuredTool

from agent.config import AgentConfig
from agent.conversations import ConversationRepository, truncate_utf8
from agent.cli.slash_commands import SlashCommandRegistry
from agent.diagnostics import attach_incident, incident_reference
from agent.desktop.project import ProjectError
from agent.desktop.research_status import read_status, update_status
from agent.desktop.protocol import DURABLE_TURN_METHODS, PROTOCOL_VERSION
from agent.desktop.documents import DocumentError, DocumentWorkspace
from agent.extensions.manager import ExtensionManager, ExtensionPreview
from agent.ingest import diff_folder, ingest_file, ingest_folder, init_workspace, prune_folder
from agent.llm import model_key_name
from agent.paths import find_app_root
from agent.session import ChatSession
from agent.skills.runtime import SkillSelectionError
from agent.desktop.errors import _ErrorMapping
from agent.desktop.errors import DesktopServiceError, EventSink, _SELF_EXPLANATORY_FAILURE_CODES, logger
from agent.desktop.approvals import _ApprovalOps
from agent.desktop.bibliography_ops import _BibliographyOps
from agent.desktop.approvals import _PendingApproval
from agent.desktop.document_ops import _DocumentOps
from agent.desktop.extension_ops import _ExtensionOps
from agent.desktop.document_ops import _DocumentCandidate, _DocumentCreation
from agent.desktop.command_ops import _KnowledgeCommandOps
from agent.desktop.transcript import _TranscriptOps
from agent.desktop.command_ops import DesktopKnowledgeOperations, _PrunePreview
from agent.desktop.turn_context import _TurnContextOps
from agent.desktop.turn_ops import _TurnOps
from agent.desktop.turn_ops import _TurnWork
from agent.desktop.writing_suggestion import (
    SUGGEST_REQUIREMENT_DESCRIPTION, SUGGEST_REQUIREMENT_TOOL, _WritingSuggestionOps,
)
from agent.desktop.writing_actions import (
    PROPOSE_DOCUMENT_DESCRIPTION, PROPOSE_DOCUMENT_TOOL, PROPOSE_REQUIREMENTS_DESCRIPTION,
    PROPOSE_REQUIREMENTS_TOOL, REPORT_ANALYSIS_DESCRIPTION,
    REPORT_ANALYSIS_TOOL, _WritingActionOps,
)
from agent.desktop.conversation_ops import _ConversationOps
from agent.desktop.project_ops import _ProjectOps
from agent.desktop.conversation_ops import _ConversationControlSnapshot


# When each method may run, given the one work slot. Only ``DesktopService._admit`` checks it.
#   control    always
#   local      a project is open, also during a turn; short work on the project's files
#   history    a project is open and no turn is running
#   step       inside the running turn, otherwise alone like "exclusive"
#   turn       alone, and holds the slot until its cleanup succeeded
#   exclusive  alone
# The research status update runs beside all of them and is cancelled when the project changes.
METHOD_CLASS: dict[str, str] = {
    method: kind
    for kind, methods in {
        "control": ("runtime.diagnostics", "session.stop", "approval.resolve", "research.cancel"),
        "local": (
            "document.open", "document.save", "document.get_writing", "document.save_writing",
            "document.clear_writing", "bibliography.inspect", "bibliography.render", "research.status",
        ),
        "history": ("session.list", "session.transcript"),
        "step": ("document.apply",),
        "turn": ("session.turn",),
        "exclusive": (
            "session.create", "session.select", "session.rename", "session.delete",
            "session.set_thinking", "session.set_permission", "workspace.select", "document.create",
            "bibliography.set_style", "bibliography.remove", "bibliography.add", "bibliography.export",
            "extensions.preview", "extensions.apply",
        ),
    }.items()
    for method in methods
}
_WITHOUT_PROJECT = frozenset({"workspace.select", "extensions.preview"})


class DesktopService(_ProjectOps, _ConversationOps, _TurnOps, _TurnContextOps, _WritingActionOps, _WritingSuggestionOps, _TranscriptOps, _KnowledgeCommandOps, _ExtensionOps, _DocumentOps, _BibliographyOps, _ApprovalOps, _ErrorMapping):
    """Own one backend lifecycle and adapt existing domain APIs to safe DTOs."""

    def __init__(
        self,
        *,
        original_cwd: Path | None = None,
        environ: Mapping[str, str] | None = None,
        config: AgentConfig | None = None,
        extension_manager: ExtensionManager | None = None,
        session_factory: Callable[..., Any] | None = None,
        slash_registry: SlashCommandRegistry | None = None,
        conversation_repository: ConversationRepository | None = None,
        knowledge_operations: DesktopKnowledgeOperations | None = None,
        bash_command_runner: Callable[..., Any] | None = None,
        approval_timeout_seconds: float = 60.0,
    ) -> None:
        self.original_cwd = (original_cwd or Path.cwd()).expanduser().resolve()
        self.environ = dict(os.environ if environ is None else environ)
        self.config = config or AgentConfig()
        self.session: ChatSession | None = None

        self._session_factory = session_factory or ChatSession.create
        self._bash_command_runner = bash_command_runner
        self._approval_timeout_seconds = max(
            0.01,
            min(float(approval_timeout_seconds), 3_600.0),
        )
        self._slash_registry_override = slash_registry
        self._knowledge_operations = knowledge_operations or DesktopKnowledgeOperations(
            init_workspace=init_workspace,
            ingest_file=ingest_file,
            ingest_folder=ingest_folder,
            diff_folder=diff_folder,
            prune_folder=prune_folder,
        )
        self._extension_manager = extension_manager or ExtensionManager(self.config)
        # An explicit project open is the only entry to conversation storage.
        self._conversation_repository: ConversationRepository | None = None
        self._injected_repository = conversation_repository
        self._project: dict[str, Any] | None = None
        self._selected_project_id: str | None = None
        self._research_task: asyncio.Task[dict[str, Any]] | None = None
        # Whether the current session's conversation has a saved prompt, so it
        # appears in the project's conversation list.
        self._session_saved = False
        self._control_snapshots: dict[str, _ConversationControlSnapshot] = {}
        self._permission_mode: str = "ask"
        self._load_mcp = True
        # What holds the one work slot: a turn (until its cleanup succeeded) or one other operation.
        self._turn_active = False
        self._operation: str | None = None
        self._turn_work: _TurnWork | None = None
        self._last_stopped_turn: _TurnWork | None = None
        self._pending_approval: _PendingApproval | None = None
        self._extension_previews: dict[str, ExtensionPreview] = {}
        self._composer_prune_preview: tuple[str, _PrunePreview] | None = None
        self._documents = DocumentWorkspace()
        self._document_candidates: dict[str, _DocumentCandidate] = {}
        self._document_creations: dict[str, _DocumentCreation] = {}
        self._operation_approval_lock = asyncio.Lock()
        self._document_apply_lock = asyncio.Lock()
        self._document_tool_lock = asyncio.Lock()
        self._approval_document_snapshots: dict[str, dict[str, Any]] = {}
        self._document_tool = StructuredTool.from_function(
            coroutine=self._desktop_document_edit,
            name="document_edit",
            description=(
                "Replace one passage in the active desktop document. When the author selected a range "
                "or named source lines, supply replacement_text for that whole range. For a frozen "
                "document reference, always supply its reference_id. Without a range or reference, "
                "also supply original_text: the passage to replace, copied verbatim and occurring "
                "exactly once in the document. Set whole_document only when the author asked to change "
                "the whole text or the document's only passage; original_text is then the complete text. "
                "When the user's requests identify several references, "
                "handle each requested edit in order with its own reference_id. Ask for clarification "
                "only when the target or requested change is unclear. Chat references are read-only. For analysis, answer without "
                "calling this tool. The tool waits for the user's single-operation approval "
                "and the actual version-checked save. Only status=saved proves a write. "
                "Never use bash or another file tool to bypass this document operation."
            ),
        )

        self._bibliography_tool = StructuredTool.from_function(
            func=self._desktop_bibliography_lookup,
            name="bibliography_lookup",
            description=(
                "Read-only search of the open project's bibliography (CSL-JSON). Give a key, "
                "author, title words, year, or DOI; returns up to 20 entries with key, authors, "
                "year, title, and DOI. Cite documents only with keys this tool returns: "
                "[@key] in Markdown, \\cite{key} in LaTeX. It never writes."
            ),
        )
        self._propose_requirements_tool = StructuredTool.from_function(
            coroutine=self._desktop_propose_requirements,
            name=PROPOSE_REQUIREMENTS_TOOL,
            description=PROPOSE_REQUIREMENTS_DESCRIPTION,
            metadata={"turn_only": True},
        )
        self._report_analysis_tool = StructuredTool.from_function(
            coroutine=self._desktop_report_analysis,
            name=REPORT_ANALYSIS_TOOL,
            description=REPORT_ANALYSIS_DESCRIPTION,
            metadata={"turn_only": True},
        )
        self._propose_document_tool = StructuredTool.from_function(
            coroutine=self._desktop_propose_document,
            name=PROPOSE_DOCUMENT_TOOL,
            description=PROPOSE_DOCUMENT_DESCRIPTION,
            metadata={"turn_only": True},
        )
        self._suggest_requirement_tool = StructuredTool.from_function(
            coroutine=self._desktop_suggest_requirement,
            name=SUGGEST_REQUIREMENT_TOOL,
            description=SUGGEST_REQUIREMENT_DESCRIPTION,
            metadata={"turn_only": True},
        )

    @property
    def permission_mode(self) -> str:
        return self._permission_mode

    async def dispatch(
        self,
        method: str,
        params: dict[str, Any],
        *,
        event_sink: EventSink | None = None,
    ) -> dict[str, Any]:
        """Execute one allowlisted protocol method and return a safe DTO."""
        handlers: dict[str, Callable[[dict[str, Any], EventSink | None], Any]] = {
            "runtime.diagnostics": self._runtime_diagnostics,
            "session.create": self._session_create,
            "session.list": self._session_list,
            "session.select": self._session_select,
            "session.rename": self._session_rename,
            "session.delete": self._session_delete,
            "session.transcript": self._session_transcript,
            "session.turn": self._session_turn,
            "session.stop": self._session_stop,
            "workspace.select": self._workspace_select,
            "research.status": self._research_status,
            "research.cancel": self._research_cancel,
            "document.open": self._document_open,
            "document.save": self._document_save,
            "document.apply": self._document_apply,
            "document.create": self._document_create,
            "document.get_writing": self._document_get_writing,
            "document.save_writing": self._document_save_writing,
            "document.clear_writing": self._document_clear_writing,
            "session.set_thinking": self._session_set_thinking,
            "session.set_permission": self._session_set_permission,
            "extensions.preview": self._extensions_preview,
            "extensions.apply": self._extensions_apply,
            "approval.resolve": self._approval_resolve,
            "bibliography.inspect": self._bibliography_inspect,
            "bibliography.render": self._bibliography_render,
            "bibliography.set_style": self._bibliography_set_style,
            "bibliography.remove": self._bibliography_remove,
            "bibliography.add": self._bibliography_add,
            "bibliography.export": self._bibliography_export,
        }
        handler = handlers.get(method)
        if handler is None:
            raise DesktopServiceError(
                "PROTOCOL_INVALID", f"Unknown desktop method: {method}"
            )
        claimed = False
        try:
            claimed = self._admit(method)
            if claimed:
                self._operation = method
            return await handler(params, event_sink)
        except (DocumentError, SkillSelectionError, ProjectError) as exc:
            error = DesktopServiceError("PROTOCOL_INVALID", str(exc))
            if method == "session.turn":
                error = self._with_turn_lifecycle(error, method, params)
            raise error from exc
        except DesktopServiceError as exc:
            if method in DURABLE_TURN_METHODS:
                raise self._with_turn_lifecycle(exc, method, params) from exc
            raise
        except Exception as exc:
            mapped = self._map_exception(method, exc)
            if mapped.code in _SELF_EXPLANATORY_FAILURE_CODES:
                logger.warning(
                    "Desktop method %s returned %s (%s)",
                    method,
                    mapped.code,
                    type(exc).__name__,
                )
            else:
                # Reuse the session's incident when it already logged the
                # traceback; otherwise this is the first layer to see it.
                incident, is_new = attach_incident(exc)
                (logger.error if mapped.code == "INTERNAL_ERROR" else logger.warning)(
                    "Desktop method %s returned %s (incident %s): %s",
                    method,
                    mapped.code,
                    incident,
                    type(exc).__name__,
                    exc_info=exc if is_new else None,
                )
                mapped = DesktopServiceError(
                    mapped.code,
                    f"{mapped} {incident_reference(incident, exc)}",
                    retryable=mapped.retryable,
                    details=mapped.details,
                )
            if method in DURABLE_TURN_METHODS:
                mapped = self._with_turn_lifecycle(mapped, method, params)
            raise mapped from exc
        finally:
            if claimed:
                self._operation = None

    def _admit(self, method: str) -> bool:
        """Refuse work that cannot start now; True when ``method`` takes the one work slot."""
        kind = METHOD_CLASS[method]
        if kind == "control":
            return False
        if method not in _WITHOUT_PROJECT:
            self._require_project()
        opening = self._operation == "workspace.select"
        if kind == "local" and not opening:
            return False
        if kind == "step" and self._turn_active:
            return False
        if self._turn_active:
            raise DesktopServiceError("BUSY_TURN", "Wait for the active turn to finish.", retryable=True)
        if kind == "history" and not opening:
            return False
        if self._operation is not None:
            raise DesktopServiceError(
                "SESSION_NOT_READY", f"Wait for the current operation ({self._operation}) to finish.", retryable=True,
            )
        # A turn marks the slot itself and keeps it while its cleanup has not succeeded.
        return kind != "turn"


    async def _research_status(
        self, params: dict[str, Any], event_sink: EventSink | None,
    ) -> dict[str, Any]:
        """Read the saved report, or update it as a job that no other operation waits for."""
        project, repository = self._require_opened_project(params["projectId"]), self._conversation_repository
        if not params["refresh"]:
            return await asyncio.to_thread(read_status, project, repository)
        if self._research_task is not None:
            raise DesktopServiceError(
                "SESSION_NOT_READY", "The research status update is already running.", retryable=True,
            )
        task = asyncio.create_task(update_status(project, repository, self.config, event_sink))
        self._research_task = task
        try:
            # Waiting here must not decide who was cancelled: the job or this request.
            await asyncio.wait({task})
        except asyncio.CancelledError:
            await self._cancel_research()
            raise
        finally:
            self._research_task = None
        if task.cancelled():
            # Finished batches are already saved.
            return await asyncio.to_thread(read_status, project, repository)
        return task.result()

    async def _research_cancel(
        self, _params: dict[str, Any], _event_sink: EventSink | None,
    ) -> dict[str, Any]:
        await self._cancel_research()
        return {"status": "stopped"}

    async def _cancel_research(self) -> None:
        """Stop the background update and wait until it no longer touches the project."""
        task = self._research_task
        if task is not None:
            task.cancel()
            await asyncio.wait({task})

    async def _runtime_diagnostics(
        self, _params: dict[str, Any], _event_sink: EventSink | None
    ) -> dict[str, Any]:
        session = self.session
        mcp_families = (
            sorted(set(session.mcp_families.values())) if session is not None else []
        )
        mcp_diagnostics = (
            [
                truncate_utf8(str(item), 4_096)
                for item in session.extension_startup_diagnostics[:512]
                if str(item)
            ]
            if session is not None
            else []
        )
        try:
            backend_version = importlib.metadata.version("agent")
        except importlib.metadata.PackageNotFoundError:
            backend_version = "0.1.0"
        conda_environment = self.environ.get("CONDA_DEFAULT_ENV", "").strip() or None
        conda_prefix = self.environ.get("CONDA_PREFIX", "").strip() or None
        return {
            "backendState": "ready",
            "platform": "linux",
            "appRoot": str(find_app_root().resolve()),
            "workingDirectory": str(Path.cwd().resolve()),
            "originalWorkingDirectory": str(self.original_cwd),
            "pythonVersion": platform.python_version(),
            "sysPrefix": str(Path(sys.prefix).resolve()),
            "condaEnvironment": conda_environment,
            "condaPrefix": str(Path(conda_prefix).resolve()) if conda_prefix else None,
            "protocolVersion": PROTOCOL_VERSION,
            "backendVersion": backend_version,
            "model": self.config.llm_model,
            "modelKeyConfigured": bool(
                self.environ.get(model_key_name(self.config), "").strip()
            ),
            "openRouterConfigured": bool(
                self.environ.get("OPENROUTER_API_KEY", "").strip()
            ),
            "openAlexConfigured": bool(
                self.environ.get("OPENALEX_API_KEY", "").strip()
            ),
            "storePath": str(Path(self.config.persist_dir).expanduser().resolve()),
            "mcpEnabled": self._load_mcp,
            "mcpFamilies": mcp_families,
            "mcpDiagnostics": mcp_diagnostics,
        }


    # --- bibliography.* (adapters over skills.citation) ---------------------


    async def close(self) -> None:
        """End what outlives the requests; called once, after all of them have finished."""
        await self._cancel_research()
        self._complete_pending_approval(False)
        try:
            if self._turn_active and self._turn_work is not None:
                # Held by a Stop that failed: its commands may still be running.
                await self._finish_turn_work(self._turn_work)
            if self.session is not None:
                self._clear_installer_for_replacement(self.session)
        except Exception:
            logger.exception("Cleanup while closing did not finish")

    def _drop_session(self) -> None:
        """Let go of the open conversation; a failing installer cleanup keeps it."""
        if self.session is not None:
            self._clear_installer_for_replacement(self.session)
            self.session = None
            self._load_mcp = True
            self._permission_mode = "ask"
        self._session_saved = False
        self._control_snapshots.clear()
        self._clear_session_caches()

    def _clear_session_caches(self) -> None:
        self._complete_pending_approval(False)
        self._extension_previews.clear()
        self._composer_prune_preview = None

    def _require_session(self) -> ChatSession:
        self._require_project()
        if self.session is None:
            raise DesktopServiceError(
                "SESSION_NOT_READY", "No desktop chat session is ready."
            )
        return self.session

    @staticmethod
    def _utc_timestamp(value: datetime) -> str:
        return value.astimezone(timezone.utc).isoformat(
            timespec="milliseconds"
        ).replace("+00:00", "Z")


    @staticmethod
    def _bounded_cache_insert(cache: dict[str, Any], key: str, value: Any) -> None:
        while len(cache) >= 8:
            cache.pop(next(iter(cache)))
        cache[key] = value
