"""Model-facing citation workflow with stateless search and verified saving."""

from __future__ import annotations

import asyncio
import json
import weakref
from typing import Callable, Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field

from skills.citation.resolution import (
    WorkIdentifier,
    WorkIntent,
)
from skills.citation.types import PublishedDateFilter, SourceRef

TOOL_NAME = "citation_workflow"
TOOL_DESCRIPTION = (
    "Academic citation workflow. search(query, optional year range) is "
    "stateless discovery that returns numbered records, each carrying its own "
    "DOI/arXiv identifier plus the retrieved abstract and its source, or an "
    "explicit unavailable status. Discovery is abstract-only: metadata/DOI "
    "identity is not evidence that a claim is supported. "
    "save(works=[WorkIntent...]) verifies and stores each "
    "selected work. When the selected record shows a DOI or arXiv identifier, "
    "pass requested_label plus that identifier; the workflow fetches "
    "authoritative doi.org metadata itself, so do not re-type title, "
    "authors, year, venue, or work_type. Only when no identifier exists, give "
    "the known title, authors, year, venue, work_type, work_kind, and "
    "version_kind as separate fields for a descriptive best match. Never invent "
    "bibliographic facts, pass provider syntax, or pass a result number. save "
    "returns the actual per-item persistence result."
)

CitationAction = Literal["search", "save", "sources", "source", "explain"]


class IdentifierInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["doi", "arxiv"] = Field(
        description="The identifier namespace; use only DOI or arXiv."
    )
    value: str = Field(
        min_length=1,
        max_length=2048,
        description=(
            "The DOI or arXiv identifier for the selected manifestation, copied "
            "exactly from the selected search record or the conversation."
        ),
    )


class WorkIntentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    requested_label: str = Field(
        min_length=1,
        max_length=160,
        description=(
            "A short user-facing label for this requested work. Keep an unresolved "
            "acronym here; never expand it into a guessed title."
        ),
    )
    title: str = Field(
        default="",
        max_length=512,
        description=(
            "The work title only. Needed only when no DOI/arXiv identifier is "
            "available."
        ),
    )
    authors: list[str] = Field(
        default_factory=list,
        max_length=32,
        description="Separate human author names; do not append them to title.",
    )
    year: int | None = Field(
        default=None,
        ge=1000,
        le=2999,
        description="A bibliographic year hint, not a provider query fragment.",
    )
    venue: str = Field(
        default="",
        max_length=256,
        description="A human-readable venue, not an API filter expression.",
    )
    work_type: str = Field(
        default="",
        max_length=256,
        description=(
            "The bibliographic work type, such as journal article or conference "
            "paper; this is not the publication manifestation."
        ),
    )
    work_kind: Literal["original_research"] | None = Field(
        default=None,
        description=(
            "A requested semantic work class. Use original_research only when "
            "the user explicitly distinguishes the original research work from "
            "a review, tutorial, or derivative work."
        ),
    )
    version_kind: Literal[
        "published", "preprint", "repository", "repost", "earliest"
    ] | None = Field(
        default=None,
        description=(
            "The requested publication manifestation. Use only a user-stated or "
            "visibly reported value; omit it when unknown. 'earliest' is a "
            "selection request, not observed provider metadata."
        ),
    )
    identifiers: list[IdentifierInput] = Field(
        default_factory=list,
        max_length=8,
        description=(
            "The selected record's DOI or arXiv identifier. This is the "
            "preferred, sufficient save target: the workflow fetches the "
            "authoritative metadata for it. Do not combine identifiers "
            "belonging to different versions."
        ),
    )

    def to_domain(self) -> WorkIntent:
        return WorkIntent(
            requested_label=self.requested_label,
            title=self.title,
            authors=tuple(self.authors),
            year=self.year,
            venue=self.venue,
            work_type=self.work_type,
            work_kind=self.work_kind,
            version_kind=self.version_kind,
            identifiers=tuple(
                WorkIdentifier(identifier.kind, identifier.value)
                for identifier in self.identifiers
            ),
        )


class CitationWorkflowInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: CitationAction = Field(description="The citation workflow operation.")
    query: str | None = Field(
        default=None,
        min_length=1,
        max_length=2048,
        description="A natural-language topic/title query, never provider syntax.",
    )
    works: list[WorkIntentInput] | None = Field(
        default=None,
        min_length=1,
        max_length=10,
        description="Self-contained work intents; accepted only by save.",
    )
    source_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="A stable saved source ID; accepted only by source.",
    )
    page: int | None = Field(
        default=None,
        ge=1,
        description="One-based page number; accepted only by sources.",
    )
    year_from: int | None = Field(
        default=None,
        ge=1000,
        le=2999,
        description="Inclusive publication-year lower bound for search.",
    )
    year_to: int | None = Field(
        default=None,
        ge=1000,
        le=2999,
        description="Inclusive publication-year upper bound for search.",
    )


def _error(message: str) -> str:
    return f"validation error: {message}"


def _record_key(record) -> tuple[str, str]:
    """Identify a search record the same way the service de-duplicates it."""
    return ("doi", record.doi) if record.doi else (record.provider, record.provider_id)


# Bounds for one search result. Some records carry a book's full text or a whole collaboration.
_MAX_ABSTRACT_CHARACTERS = 3_000
_MAX_AUTHORS = 20


def _shown_authors(authors: list[str]) -> str:
    if len(authors) <= _MAX_AUTHORS:
        return ", ".join(authors) or "unknown"
    return f"{', '.join(authors[:_MAX_AUTHORS])}, et al. ({len(authors)} authors in total)"


def _shown_abstract(abstract: str) -> str:
    if len(abstract) <= _MAX_ABSTRACT_CHARACTERS:
        return abstract
    return f"{abstract[:_MAX_ABSTRACT_CHARACTERS]}… [cut here; the full abstract has {len(abstract)} characters]"


def _format_records(records, states, repeated: frozenset[int] = frozenset()) -> str:
    failed_states = [state for state in states if not state.endswith(":ok")]
    if not records:
        if states and not any(state.endswith(":ok") for state in states):
            return (
                "Search failed: no provider answered successfully ("
                + "; ".join(states)
                + "). This is not evidence that the work does not exist; "
                "retry the search later."
            )
        if failed_states:
            return (
                "No records returned by the responding providers. Search incomplete: "
                + "; ".join(states)
                + ". Provider failures are not evidence that relevant works do not exist."
            )
        return "No bibliographic records found. " + "; ".join(states)
    lines = [
        f"Found {len(records)} bibliographic record(s). Each numbered block is "
        "one record; its metadata and identifiers belong together:"
    ]
    if len(repeated) == len(records):
        lines.append(
            "This search added no new records: all were already returned by "
            "earlier searches in this task."
        )
    elif repeated:
        lines.append(
            f"{len(records) - len(repeated)} new record(s); {len(repeated)} "
            "already returned by earlier searches in this task."
        )
    for number, record in enumerate(records, start=1):
        arxiv = record.identifiers.get("arxiv")
        lines.append(f"{number}. {record.title or 'untitled'}")
        if number - 1 in repeated:
            lines.append("   already returned earlier in this task")
        if record.retracted:
            lines.append("   RETRACTED: this work was retracted. Do not use it as support; tell the user.")
        elif record.retracted is None:
            lines.append("   retraction status: not checked")
        lines.append(f"   authors: {_shown_authors(record.authors)}")
        lines.append(
            f"   year: {record.year or 'unknown'}; "
            f"venue: {record.venue or 'unknown'}; "
            f"type: {record.work_type or 'unknown'}; "
            f"version: {record.version_kind or 'unknown'}"
        )
        if record.doi:
            lines.append(f"   DOI: {record.doi}")
        if arxiv:
            lines.append(f"   arXiv: {arxiv}")
        url = record.url or (
            f"https://doi.org/{record.doi}" if record.doi else
            f"https://arxiv.org/abs/{arxiv}" if arxiv else None
        )
        lines.append(f"   URL: {url or 'unavailable'}")
        if record.abstract:
            lines.append("   abstract status: retrieved")
            lines.append(f"   abstract source: {record.abstract_source or 'not supplied'}")
            if record.abstract_url:
                lines.append(f"   abstract source URL: {record.abstract_url}")
            lines.append(f"   abstract: {_shown_abstract(record.abstract)}")
        else:
            lines.append("   abstract status: unavailable (no abstract retrieved)")
        if not record.doi and not arxiv:
            lines.append(
                "   no DOI/arXiv identifier: saving needs descriptive fields"
            )
    lines.append("Provider states: " + "; ".join(states))
    if failed_states:
        lines.append(
            "Search incomplete: some providers failed; remaining candidates are "
            "usable, but missing results cannot establish that relevant works do not exist."
        )
    lines.append(
        "Relevance and limitations must be based only on retrieved abstracts. "
        "Title similarity, metadata, or verified DOI identity does not establish "
        "support for the selected claim. No full text was retrieved."
    )
    lines.append(
        "To save a record, pass requested_label plus that block's DOI (or "
        "arXiv identifier) in identifiers; the workflow fetches authoritative "
        "metadata itself, so descriptive fields are unnecessary. Block numbers "
        "are display labels, never save identifiers."
    )
    return "\n".join(lines)


def _format_sources(sources: list[SourceRef], page: int, total_pages: int) -> str:
    if not sources:
        return "No saved sources in this session."
    lines = [f"Saved sources (page {page}/{total_pages}):"]
    for ref in sources:
        lines.append(f"- {ref.source_id}: {ref.title} ({ref.year or 'year unknown'})")
    return "\n".join(lines)


def _format_source(ref: SourceRef) -> str:
    return "\n".join([
        f"Source {ref.source_id}", f"title: {ref.title}",
        f"authors: {', '.join(ref.authors) or 'unknown'}",
        f"year: {ref.year or 'unknown'}", f"venue: {ref.venue or 'unknown'}",
        f"type: {ref.work_type or 'unknown'}", f"marker: [[cite:{ref.source_id}]]",
    ])


def _format_save_notes(outcome) -> str:
    """Say in words what each saved, failed, or task-only result means."""
    lines: list[str] = []
    items = getattr(outcome, "items", ())
    linked = [item for item in items if getattr(item, "bibliography", None) is not None]
    if linked:
        lines.append(f"Project bibliography: {linked[0].bibliography.path}")
        lines += [
            f"- {item.requested_label}: key {item.bibliography.key} ({item.status})"
            for item in linked
        ]
        lines.append(
            "Cite these works in project documents by key: [@key] in Markdown, "
            "\\cite{key} in LaTeX. In this chat reply keep using [[cite:...]] markers."
        )
    for item in items:
        if item.receipt is not None and item.retracted:
            lines.append(
                f"- {item.requested_label}: RETRACTED. The publisher's record says this work was "
                "retracted. Tell the user before citing it."
            )
        elif item.receipt is not None and item.retracted is None:
            lines.append(f"- {item.requested_label}: retraction status not checked (the source does not report it)")
        if item.status == "storage_failed":
            lines.append(
                f"- {item.requested_label}: NOT saved and not citable in this task "
                f"({item.reason_code}): the project bibliography could not be updated. "
                "Tell the user nothing was saved; the save can be retried."
            )
        elif item.status == "verified":
            lines.append(
                f"- {item.requested_label}: verified and citable in this conversation only; "
                "nothing was written to disk (no project bibliography)."
            )
    return "\n" + "\n".join(lines) if lines else ""


def format_explain(library_path) -> str:
    storage = (
        "Verified works are added to the project bibliography "
        f"{library_path}; a work is citable only once it is there."
        if library_path is not None
        else "This session has no project bibliography: save verifies works for "
        "this conversation only and writes nothing to disk."
    )
    return (
        "search is stateless and returns numbered record blocks with full "
        "metadata plus stable DOI/arXiv identifiers, without cX/mX IDs. "
        "save accepts 1–10 WorkIntent objects. A DOI goes straight to doi.org "
        "verification (CSL JSON) without another search; only a "
        "work without any identifier is resolved through provider-specific "
        "Crossref, DataCite, and optional OpenAlex queries, and a NeurIPS "
        "proceedings paper through the official proceedings site. Authoritative "
        "metadata is verified before anything is recorded, and save returns "
        "the actual result for every requested item. The agent owns "
        "conversational target and authorization decisions. "
        + storage
    )


def create_citation_workflow_tool(
    *,
    service_getter: Callable | None = None,
) -> StructuredTool:
    if service_getter is None:
        raise ValueError("service_getter is required")
    # asyncio primitives are loop-bound once contended. Keep one serializer
    # per loop so a tool reused by tests or library callers across
    # ``asyncio.run`` invocations remains valid; the bibliography write
    # itself is guarded by its fingerprint check.
    save_locks: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
    # Records already shown per service; a service lives for one Citation task.
    shown_records: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()

    def _save_lock() -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = save_locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            save_locks[loop] = lock
        return lock

    async def _run(
        action: CitationAction,
        query: str | None = None,
        works: list[WorkIntentInput] | None = None,
        source_id: str | None = None,
        page: int | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
    ) -> tuple[str, dict | None]:
        payload_size = len(json.dumps({
            "action": action, "query": query,
            "works": [w.model_dump() for w in works] if works else None,
            "source_id": source_id, "page": page,
            "year_from": year_from, "year_to": year_to,
        }, ensure_ascii=False, sort_keys=True).encode())
        if payload_size > 64 * 1024:
            return _error("canonical request exceeds 64 KiB"), None
        service = service_getter()
        if action == "search":
            if not query or works is not None or source_id is not None or page is not None:
                return _error("search requires only query and optional year filters"), None
            if year_from is not None and year_to is not None and year_from > year_to:
                return _error("year_from must not exceed year_to"), None
            date_filter = (
                PublishedDateFilter.from_year_range(year_from, year_to)
                if year_from is not None or year_to is not None
                else None
            )
            records, states = await service.search(query, date_filter=date_filter)
            records = [r for r in records if (year_from is None or (r.year is not None and r.year >= year_from)) and (year_to is None or (r.year is not None and r.year <= year_to))]
            shown = shown_records.setdefault(service, {})
            repeated = frozenset(
                index for index, record in enumerate(records) if _record_key(record) in shown
            )
            new_abstracts = sum(
                1 for record in records if record.abstract and not shown.get(_record_key(record))
            )
            for record in records:
                key = _record_key(record)
                shown[key] = shown.get(key, False) or bool(record.abstract)
            # Counts only, for redaction-safe turn timing; the model reads the text.
            summary = {
                "kind": "citation_search_summary",
                "candidate_count": len(records),
                "abstract_count": sum(1 for record in records if record.abstract),
                "new_candidate_count": len(records) - len(repeated),
                "new_abstract_count": new_abstracts,
                "provider_count": len(states),
                "failed_provider_count": sum(1 for state in states if not state.endswith(":ok")),
            }
            return _format_records(records, states, repeated), summary
        if action == "save":
            if not works or any(value is not None for value in (query, source_id, page, year_from, year_to)):
                return _error("save requires only works (1..10)"), None
            intents = tuple(work.to_domain() for work in works)
            # Queue concurrent calls instead of rejecting a legitimate retry or
            # a second user-authorized save in the same conversation turn.
            async with _save_lock():
                outcome = await service.save(intents)
            artifact = outcome.to_artifact()
            return (
                "Actual citation save result:\n"
                + json.dumps(artifact, ensure_ascii=False, sort_keys=True)
                + _format_save_notes(outcome),
                artifact,
            )
        if action == "sources":
            if any(value is not None for value in (query, works, source_id, year_from, year_to)):
                return _error("sources accepts only page"), None
            sources, total = service.list_sources(page or 1)
            return _format_sources(sources, min(page or 1, total), total), None
        if action == "source":
            if not source_id or any(value is not None for value in (query, works, page, year_from, year_to)):
                return _error("source requires only source_id"), None
            ref = service.activate_source(source_id)
            return (_format_source(ref) if ref else f"unknown source id: {source_id}"), None
        if action == "explain":
            if any(value is not None for value in (query, works, source_id, page, year_from, year_to)):
                return _error("explain accepts no additional fields"), None
            return format_explain(service.library_path), None
        return _error("unknown action"), None

    _run.__name__ = TOOL_NAME
    return StructuredTool.from_function(
        coroutine=_run, name=TOOL_NAME, description=TOOL_DESCRIPTION,
        args_schema=CitationWorkflowInput, infer_schema=False,
        response_format="content_and_artifact",
    )
