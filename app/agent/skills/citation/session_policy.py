"""Session-scoped citation service lifecycle and finalization policy."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from langchain_core.messages import SystemMessage

from skills.citation.gate import build_safe_message, check_citations
from skills.citation.render import render_citations
from skills.citation.tool import create_citation_workflow_tool
from skills.citation.types import is_citable_source


if TYPE_CHECKING:
    from skills.citation.service import CitationService

logger = logging.getLogger(__name__)


class CitationSessionPolicy:
    """Own the citation service, registry lifecycle, gate, and rendering."""

    def __init__(
        self,
        *,
        bibliography_path: Callable[[], Path | None] | None = None,
    ) -> None:
        # Desktop projects pass a callable that returns the project's CSL-JSON
        # bibliography; it is read when each service is built so metadata
        # edits apply to the next Citation task. The CLI passes nothing.
        self._bibliography_path = bibliography_path
        self._service: CitationService | None = None
        self.workflow_tool = create_citation_workflow_tool(
            service_getter=lambda: self.service,
        )

    @property
    def service(self) -> CitationService:
        """Lazily build and return this session's citation service."""
        if self._service is None:
            from skills.citation.hub import get_provider_hub
            from skills.citation.service import CitationService

            self._service = CitationService(
                get_provider_hub(),
                library_path=self.bibliography_path(),
            )
        return self._service

    def bibliography_path(self) -> Path | None:
        """Return the project bibliography path, or None outside projects."""
        if self._bibliography_path is None:
            return None
        return self._bibliography_path()

    @property
    def loaded_service(self) -> CitationService | None:
        """Return the loaded service without constructing it."""
        return self._service

    @property
    def registry(self):
        """Return the live source registry without constructing a service."""
        service = self._service
        return service.registry if service is not None else None

    def reset(self) -> None:
        """Discard the in-memory service and its source registry.

        Bundles already written to disk are untouched; the next activation
        lazily builds a fresh service.
        """
        self._service = None

    def build_sources_hint(
        self,
        *,
        citation_active: bool,
    ) -> SystemMessage | None:
        """Render verified sources for the active citation skill."""
        if not citation_active:
            return None
        registry = self.registry
        if registry is None:
            return None
        sources = [
            ref
            for ref in registry.prompt_sources()
            if is_citable_source(ref)
        ]
        if not sources:
            return None
        lines = [
            "[Citable sources] Use these markers when you want the citation "
            "renderer to number a saved source and append its bibliography "
            "entry. Use [[citation-needed]] when a claim lacks a source.",
        ]
        for ref in sources:
            label = ref.title or ref.doi or ref.url or "(unknown)"
            lines.append(f"- [[cite:{ref.source_id}]] {label}")
        return SystemMessage(content="\n".join(lines))

    def finalize_answer(
        self,
        answer: str,
        *,
        citation_active: bool,
    ) -> tuple[str, list[str]]:
        """Apply citation validation and render verified markers."""
        registry = self.registry if citation_active else None
        verified_ids = frozenset(
            ref.source_id
            for ref in (registry.list() if registry is not None else [])
            if is_citable_source(ref)
        )
        violations = check_citations(
            answer,
            verified_source_ids=verified_ids,
            citation_active=citation_active,
        )
        if violations:
            errors = [
                f"{violation.code}: {violation.detail}"
                for violation in violations
            ]
            logger.warning(
                "citation gate blocked a draft: %s",
                [violation.code for violation in violations],
            )
            safe = build_safe_message(
                violations,
                citation_active=citation_active,
            )
            return safe, errors
        if not citation_active:
            return answer, []
        resolve = registry.get if registry is not None else (lambda _sid: None)
        return render_citations(answer, resolve=resolve), []
