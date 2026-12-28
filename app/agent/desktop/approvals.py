"""Single-operation consent: approval events, Bash and tool approvals, and their resolution."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from agent.desktop.documents import utf16_length, utf16_to_index
from agent.extensions.paths import resolve_extension_paths
from agent.local_work import current_local_work
from agent.desktop.errors import DesktopServiceError, EventSink
from agent.tools.policy_node import ApprovalNotOffered


_MAX_APPROVAL_COMMAND_BYTES = 65_536


_MAX_APPROVAL_DESCRIPTION_BYTES = 4_096


_MAX_PARAMETERS_BYTES = 8_192


_SECRET_APPROVAL_CONTEXT = re.compile(
    r"(?i)(?:authorization\s*:|(?:api[_-]?key|access[_-]?token|secret|password)\s*[:=])\s*\S+"
)


_SECRET_FLAG_VALUE = re.compile(
    r"(?i)(?:^|\s)--?(?:api[-_]?key|access[-_]?token|token|secret|password|private[-_]?key)(?:\s+|[:=])\S+"
)


_CREDENTIAL_URL = re.compile(r"(?i)https?://[^\s/:@]+:[^\s/@]+@")


_NOT_OFFERED = (
    "approval was not requested, because the details cannot be shown safely "
    "(they look like they contain a credential, or are too long)"
)


def _parameters_summary(parameters: Any) -> str:
    """The parameters as JSON that fits the dialog; what is left out is counted, never hidden."""
    def shortened(value: Any, items: int, characters: int) -> Any:
        if isinstance(value, dict):
            return {key: shortened(item, items, characters) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            kept = [shortened(item, items, characters) for item in value[:items]]
            return kept if len(value) <= items else [*kept, f"… {len(value) - items} more, {len(value)} in total"]
        if isinstance(value, str) and len(value) > characters:
            return f"{value[:characters]}… ({len(value)} characters)"
        return value

    summary = json.dumps(parameters, ensure_ascii=False, sort_keys=True, default=str)
    for items, characters in ((40, 1_000), (20, 300), (10, 100), (5, 50)):
        if len(summary.encode("utf-8")) <= _MAX_PARAMETERS_BYTES:
            return summary
        summary = json.dumps(shortened(parameters, items, characters), ensure_ascii=False, sort_keys=True, default=str)
    if len(summary.encode("utf-8")) > _MAX_PARAMETERS_BYTES:
        raise ApprovalNotOffered(_NOT_OFFERED)
    return summary


@dataclass(frozen=True)
class _PendingApproval:
    approval_id: str
    parent_request_id: str
    turn_id: str
    expires_at: datetime
    future: asyncio.Future[bool]


class _ApprovalOps:
    """DesktopService methods moved here unchanged; `self` is the DesktopService."""

    async def _single_operation_approval(
        self, payload: dict[str, Any], *, event_sink: EventSink | None = None,
        parent_request_id: str | None = None, turn_id: str | None = None,
        permission_mode: str | None = None, document_context: dict[str, Any] | None = None,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Serialize single-operation consent without changing correctness checks."""
        scope = current_local_work()
        if scope is not None:
            scope.check_cancelled()
        turn = self._running_turn
        mode = permission_mode or (turn.permission_mode if turn is not None else self._permission_mode)
        if mode == "bypass":
            return True, document_context
        sink = event_sink or (turn.event_sink if turn is not None else None)
        active_owner = turn.turn_id if self._turn_active and turn is not None else None
        parent = parent_request_id or (turn.parent_request_id if turn is not None else None) or getattr(sink, "request_id", None)
        operation_turn = turn_id or (turn.turn_id if turn is not None else None) or uuid.uuid4().hex
        if sink is None or not isinstance(parent, str):
            return False, document_context
        async with self._operation_approval_lock:
            if scope is not None:
                scope.check_cancelled()
            current = self._running_turn
            if active_owner is not None and (not self._turn_active or current is None or current.turn_id != active_owner):
                return False, document_context
            if self._pending_approval is not None:
                return False, document_context
            now = datetime.now(timezone.utc)
            pending = _PendingApproval(
                approval_id=uuid.uuid4().hex, parent_request_id=parent,
                turn_id=operation_turn, expires_at=now + timedelta(seconds=self._approval_timeout_seconds),
                future=asyncio.get_running_loop().create_future(),
            )
            self._pending_approval = pending
            if document_context is not None:
                self._approval_document_snapshots[pending.approval_id] = document_context
            try:
                sink("approval.required", {
                    **payload, "approvalId": pending.approval_id,
                    "parentRequestId": parent, "turnId": operation_turn,
                    "createdAt": self._utc_timestamp(now),
                    "expiresAt": self._utc_timestamp(pending.expires_at),
                })
                approved = bool(await asyncio.wait_for(
                    asyncio.shield(pending.future), timeout=self._approval_timeout_seconds,
                ))
                if scope is not None:
                    scope.check_cancelled()
                return approved, self._approval_document_snapshots.get(pending.approval_id, document_context)
            except TimeoutError:
                return False, document_context
            except Exception:
                # A failed event delivery cannot grant permission to execute.
                return False, document_context
            finally:
                self._approval_document_snapshots.pop(pending.approval_id, None)
                if self._pending_approval is pending:
                    self._pending_approval = None
                if not pending.future.done():
                    pending.future.cancel()

    async def _operation_approval(
        self, operation: str, target: str, description: str, *,
        parameters: Any = None, event_sink: EventSink | None = None,
    ) -> bool:
        scope = current_local_work()
        if scope is not None:
            scope.check_cancelled()
        turn = self._running_turn
        mode = turn.permission_mode if turn is not None else self._permission_mode
        if mode == "bypass":
            return True
        if parameters is not None:
            # Checked in full: a credential in the part the dialog leaves out counts too.
            full = json.dumps(parameters, ensure_ascii=False, sort_keys=True, default=str)
            if any(pattern.search(full) for pattern in (_SECRET_APPROVAL_CONTEXT, _SECRET_FLAG_VALUE, _CREDENTIAL_URL)):
                raise ApprovalNotOffered(_NOT_OFFERED)
        summary = _parameters_summary(parameters) if parameters is not None else None
        if not self._approval_context_is_safe(target, description):
            raise ApprovalNotOffered(_NOT_OFFERED)
        payload = {"operation": operation, "targetPath": target, "description": description}
        if summary is not None:
            payload["parametersSummary"] = summary
        approved, _context = await self._single_operation_approval(
            payload, event_sink=event_sink, permission_mode=mode,
        )
        return approved

    async def _require_operation_approval(
        self, operation: str, target: str, description: str, *,
        parameters: Any = None, event_sink: EventSink | None = None,
    ) -> None:
        try:
            approved = await self._operation_approval(
                operation, target, description, parameters=parameters, event_sink=event_sink,
            )
        except ApprovalNotOffered as exc:
            raise DesktopServiceError("APPROVAL_DENIED", f"Nothing was written: {exc}.") from exc
        if not approved:
            raise DesktopServiceError("APPROVAL_DENIED", "The operation was denied or its approval expired; no write occurred.")

    async def _desktop_operation_approval(self, name: str, args: dict[str, Any]) -> bool:
        """Approve executable tools after the graph's existing admission check."""
        family = self.session.mcp_families.get(name) if self.session is not None else None
        citation_save = name == "citation_workflow" and args.get("action") == "save"
        skill_install = name == "skill_install" and args.get("action") in {"preview", "apply"}
        mcp_call = family is not None and family != "desktop_document"
        if not (citation_save or skill_install or mcp_call):
            return True
        turn = self._running_turn
        if not self._turn_active or turn is None or turn.parent_request_id is None:
            return False
        if citation_save:
            policy = self.session.citation_policy
            loaded_service = policy.loaded_service
            library_path = (
                loaded_service.library_path if loaded_service is not None else policy.bibliography_path()
            )
            if library_path is not None:
                target = str(Path(library_path).expanduser().resolve())
                description = (
                    "Verify this batch of citation candidates and add the verified works "
                    f"to the project bibliography {target}."
                )
            else:
                # A malformed bibliography setting leaves the project without one.
                target = "(not written to disk)"
                description = (
                    "Verify this batch of citation candidates for this conversation only; "
                    "the project has no usable bibliography, so nothing is written to disk."
                )
            return await self._operation_approval(
                "citation.save", target, description, parameters=args.get("works"),
            )
        if skill_install:
            context = self.session.installer_context
            paths = self.session.installer_paths or resolve_extension_paths(self.config)
            source = context.get("source_path") or context.get("source_zip")
            target = str(paths.state_root if args["action"] == "apply" else source or paths.dropin_root)
            return await self._operation_approval(
                "extension.install", target,
                f"{args['action'].capitalize()} the selected skill installation.",
                parameters={"arguments": args, "source": source, "installationRoot": str(paths.state_root)},
            )
        return await self._operation_approval(
            "mcp.call", f"{family}/{name}", f"Call the installed MCP tool {name}.", parameters=args,
        )

    async def _document_operation_approval(
        self, *, event_sink: EventSink | None, parent_request_id: str,
        turn_id: str, operation: str, context: dict[str, Any], permission_mode: str,
        target_range: tuple[int, int] | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        # The consent names the range that will really change, which the editor's
        # own snapshot does not know when the author gave no selection.
        range_start, range_end = target_range or (
            context.get("rangeStartUtf16", 0),
            context.get("rangeEndUtf16", utf16_length(context["sourceText"])),
        )
        source_start = utf16_to_index(context["sourceText"], range_start)
        source_end = utf16_to_index(context["sourceText"], range_end)
        first_line = len(re.findall(r"\r\n|\r|\n", context["sourceText"][:source_start])) + 1
        last_line = len(re.findall(r"\r\n|\r|\n", context["sourceText"][:max(source_start, source_end - 1)])) + 1
        approved, current = await self._single_operation_approval({
            "operation": operation, "targetPath": context["path"],
            "rangeStartUtf16": range_start, "rangeEndUtf16": range_end,
            "description": f"Save {Path(context['path']).name}, source lines {first_line}–{last_line}.",
        }, event_sink=event_sink, parent_request_id=parent_request_id, turn_id=turn_id,
            permission_mode=permission_mode, document_context=context)
        return approved, current or context

    @staticmethod
    def _approval_context_is_safe(command: str, description: str) -> bool:
        if (
            not command.strip()
            or not description.strip()
            or len(command.encode("utf-8")) > _MAX_APPROVAL_COMMAND_BYTES
            or len(description.encode("utf-8")) > _MAX_APPROVAL_DESCRIPTION_BYTES
            or any(ord(character) < 32 or ord(character) == 127 for character in command)
            or any(
                ord(character) < 32 or ord(character) == 127
                for character in description
            )
        ):
            return False
        combined = f"{command}\n{description}"
        return not (
            _SECRET_APPROVAL_CONTEXT.search(combined)
            or _SECRET_FLAG_VALUE.search(combined)
            or _CREDENTIAL_URL.search(combined)
        )

    def _desktop_bash_approval(
        self,
        command: str,
        description: str,
        execution_timeout_seconds: int,
    ) -> bool:
        turn = self._running_turn
        if (
            not self._turn_active
            or turn is None
            or turn.event_sink is None
            or turn.parent_request_id is None
        ):
            return False
        if turn.permission_mode == "bypass":
            return True
        # Shell commands always run as local work of the turn; without it nobody could stop the wait.
        scope = current_local_work()
        return scope is not None and scope.run_async(lambda: self._stage_bash_approval(
            command, description, execution_timeout_seconds,
        ))

    async def _stage_bash_approval(
        self, command: str, description: str, execution_timeout_seconds: int,
    ) -> bool:
        turn = self._running_turn
        if (not self._turn_active or turn is None or turn.event_sink is None
                or turn.parent_request_id is None):
            return False
        if not self._approval_context_is_safe(command, description):
            raise ApprovalNotOffered(_NOT_OFFERED)
        approved, _context = await self._single_operation_approval({
            "command": command, "description": description,
            "executionTimeoutSeconds": execution_timeout_seconds,
        }, permission_mode=turn.permission_mode)
        return approved

    def _complete_pending_approval(self, approved: bool) -> None:
        pending = self._pending_approval
        if pending is None:
            return
        self._pending_approval = None
        if not pending.future.done():
            pending.future.set_result(bool(approved))

    async def _approval_resolve(
        self, params: dict[str, Any], _event_sink: EventSink | None
    ) -> dict[str, Any]:
        pending = self._pending_approval
        if self._turn_work is not None and self._turn_active and self._turn_work.stopping:
            self._complete_pending_approval(False)
            raise DesktopServiceError("APPROVAL_DENIED", "The owning turn is stopping.")
        if pending is None or params["approvalId"] != pending.approval_id:
            raise DesktopServiceError(
                "APPROVAL_DENIED",
                "The desktop approval is unknown, expired, or already used.",
            )
        if (
            params.get("parentRequestId") != pending.parent_request_id
            or params.get("turnId") != pending.turn_id
            or datetime.now(timezone.utc) >= pending.expires_at
        ):
            self._complete_pending_approval(False)
            raise DesktopServiceError(
                "APPROVAL_DENIED",
                "The desktop approval no longer matches the active request.",
            )
        approved = bool(params["approved"])
        approval_id = pending.approval_id
        if approval_id in self._approval_document_snapshots and "documentContext" in params:
            self._approval_document_snapshots[approval_id] = self._documents.validate_snapshot(params["documentContext"])
        self._complete_pending_approval(approved)
        return {"approvalId": approval_id, "approved": approved}
