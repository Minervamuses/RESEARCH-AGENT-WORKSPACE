"""Citation tool contracts: visible identifiers, trusted model intent, and saves."""

import asyncio
import json
from pathlib import Path

import pytest
from langchain_core.messages import ToolMessage
from pydantic import ValidationError

from skills.citation.providers.base import ProviderRecord
from tests.citation_artifacts import saved_batch
from skills.citation.tool import (
    TOOL_DESCRIPTION,
    TOOL_NAME,
    CitationWorkflowInput,
    create_citation_workflow_tool,
)
from skills.citation.types import (
    BibliographyLink,
    CanonicalIdentity,
    SaveAlternative,
    SaveBatchOutcome,
    SaveItemOutcome,
    SaveItemStatus,
    SaveReceipt,
)


class FakeService:
    library_path = None

    def __init__(self):
        self.save_calls = 0
        self.saved_intents = []
        self.search_calls = []

    async def search(self, query, *, date_filter=None):
        self.search_calls.append((query, date_filter))
        return [ProviderRecord(
            "x",
            "x:1",
            0,
            title="A Work",
            authors=["Ada Author"],
            year=2020,
            venue="Venue",
            work_type="article",
            version_kind="published",
            doi="10.1234/visible",
            identifiers={"doi": "10.1234/visible", "arxiv": "2001.00001"},
            url="https://doi.org/10.1234/visible",
        )], ["x:ok"]

    async def save(self, intents):
        self.save_calls += 1
        self.saved_intents.append(intents)
        return SaveBatchOutcome("batch", tuple(
            SaveItemOutcome(i, intent.requested_label, "not_found", "no_provider_records")
            for i, intent in enumerate(intents)
        ))

    def list_sources(self, page):
        return [], 1

    def activate_source(self, source_id):
        return None


def args(label="work", **work):
    return {
        "action": "save",
        "works": [{"requested_label": label, "title": "A Work", **work}],
    }


def test_tool_name_and_five_action_schema():
    tool = create_citation_workflow_tool(service_getter=FakeService)
    assert tool.name == TOOL_NAME
    assert set(tool.args_schema.model_fields) == {
        "action", "query", "works", "source_id", "page", "year_from", "year_to",
    }
    assert set(CitationWorkflowInput.model_fields["action"].annotation.__args__) == {
        "search", "save", "sources", "source", "explain",
    }


def test_json_schema_exposes_direct_model_selected_version_and_identifiers():
    definitions = CitationWorkflowInput.model_json_schema()["$defs"]
    work_fields = definitions["WorkIntentInput"]["properties"]
    identifier_fields = definitions["IdentifierInput"]["properties"]

    assert work_fields["version_kind"]["anyOf"][0]["enum"] == [
        "published", "preprint", "repository", "repost", "earliest",
    ]
    assert work_fields["work_kind"]["anyOf"][0]["const"] == "original_research"
    assert set(identifier_fields) == {"kind", "value"}
    assert "constraints" not in work_fields
    assert "version" not in work_fields


def test_unknown_candidate_provenance_and_constraint_fields_are_rejected():
    invalid_works = [
        {"requested_label": "x", "candidate_id": "c1"},
        {"requested_label": "x", "constraints": []},
        {
            "requested_label": "x",
            "identifiers": [{
                "kind": "doi",
                "value": "10.1234/work",
                "provenance": "explicit_current_user",
            }],
        },
    ]
    for work in invalid_works:
        with pytest.raises(ValidationError):
            CitationWorkflowInput.model_validate({"action": "save", "works": [work]})
    with pytest.raises(ValidationError):
        CitationWorkflowInput.model_validate({
            "action": "save", "identifier": "c1", "works": [{"requested_label": "x"}],
        })


@pytest.mark.parametrize(
    "version_kind",
    ["published", "preprint", "repository", "repost", "earliest"],
)
def test_model_selected_version_maps_directly_to_work_intent(version_kind):
    payload = CitationWorkflowInput.model_validate(args(version_kind=version_kind))

    intent = payload.works[0].to_domain()
    assert intent.version_kind == version_kind
    assert not hasattr(intent, "constraints")


def test_model_selected_work_kind_and_identifier_map_directly():
    payload = CitationWorkflowInput.model_validate(args(
        work_kind="original_research",
        identifiers=[{"kind": "doi", "value": "https://doi.org/10.1234/WORK"}],
    ))

    intent = payload.works[0].to_domain()
    assert intent.work_kind == "original_research"
    assert [(item.kind, item.value) for item in intent.identifiers] == [
        ("doi", "10.1234/work"),
    ]


def test_search_returns_complete_metadata_and_stable_identifiers():
    tool = create_citation_workflow_tool(service_getter=FakeService)
    result = asyncio.run(tool.ainvoke({"action": "search", "query": "work"}))

    assert all(value in result for value in (
        "A Work",
        "Ada Author",
        "2020",
        "Venue",
        "published",
        "DOI: 10.1234/visible",
        "arXiv: 2001.00001",
        "URL: https://doi.org/10.1234/visible",
    ))
    assert "c1" not in result and "m1" not in result


def test_search_passes_year_range_to_provider_before_local_filter():
    service = FakeService()
    tool = create_citation_workflow_tool(service_getter=lambda: service)

    result = asyncio.run(tool.ainvoke({
        "action": "search", "query": "work", "year_from": 2019, "year_to": 2021,
    }))

    assert "A Work" in result
    query, date_filter = service.search_calls[0]
    assert query == "work"
    assert (date_filter.year_from, date_filter.year_to) == (2019, 2021)
    assert (date_filter.date_from, date_filter.date_to) == (
        "2019-01-01", "2021-12-31",
    )


def test_save_needs_no_current_turn_context_and_returns_actual_outcome_content():
    service = FakeService()
    tool = create_citation_workflow_tool(service_getter=lambda: service)

    content = asyncio.run(tool.ainvoke(args("paper", version_kind="published")))

    assert service.save_calls == 1
    assert service.saved_intents[0][0].version_kind == "published"
    prefix = "Actual citation save result:\n"
    assert content.startswith(prefix)
    outcome = saved_batch(json.loads(content.removeprefix(prefix)))
    assert outcome.items[0].requested_label == "paper"
    assert outcome.items[0].status == "not_found"
    assert outcome.items[0].reason_code == "no_provider_records"


@pytest.mark.parametrize("status", SaveItemStatus.__args__)
def test_real_tool_call_returns_content_json_identical_to_message_artifact(status):
    receipt = SaveReceipt(
        "src-example", CanonicalIdentity("doi", "10.1234/example"),
        "10.1234/example", "範例作品", 2020, "journal-article",
        "doi_identity_verified", "[[cite:src-example]]", "published",
    ) if status in {"saved", "reused", "verified"} else None
    link = BibliographyLink(
        "added" if status == "saved" else "existing", "/project/references.json", "example2020",
    ) if status in {"saved", "reused"} else None
    outcome = SaveBatchOutcome("batch-all-fields", (
        SaveItemOutcome(1, "第二項", status, f"reason_{status}", receipt, (
            SaveAlternative(
                "Alternative", ("Ada Author",), 2019, "Venue", "preprint",
                "10.1234/alternative", "1901.00001",
            ),
            SaveAlternative("缺值候選"),
        ), link),
        SaveItemOutcome(0, "第一項", "not_found", "no_provider_records"),
    ))

    class OutcomeService(FakeService):
        async def save(self, intents):
            self.saved_intents.append(intents)
            return outcome

    service = OutcomeService()
    tool = create_citation_workflow_tool(service_getter=lambda: service)
    call = {
        "type": "tool_call",
        "name": TOOL_NAME,
        "id": "save-call",
        "args": {
            "action": "save",
            "works": [{"requested_label": label} for label in ("第一項", "第二項")],
        },
    }

    message = asyncio.run(tool.ainvoke(call))

    assert isinstance(message, ToolMessage)
    assert message.tool_call_id == "save-call"
    assert message.status == "success"  # Transport success includes failed items.
    assert [intent.requested_label for intent in service.saved_intents[0]] == [
        "第一項", "第二項",
    ]
    prefix = "Actual citation save result:\n"
    assert str(message.content).startswith(prefix)
    # The JSON is followed only by plain-language notes on their own lines.
    content_artifact, end = json.JSONDecoder().raw_decode(str(message.content).removeprefix(prefix))
    notes = str(message.content).removeprefix(prefix)[end:]
    assert notes == "" or notes.startswith("\n")
    assert content_artifact == message.artifact == outcome.to_artifact()
    assert saved_batch(content_artifact) == outcome
    assert [item["request_index"] for item in content_artifact["items"]] == [1, 0]
    assert [item["status"] for item in content_artifact["items"]] == [status, "not_found"]


def test_multiple_save_calls_in_one_turn_are_allowed():
    service = FakeService()
    tool = create_citation_workflow_tool(service_getter=lambda: service)

    first = asyncio.run(tool.ainvoke(args("first")))
    second = asyncio.run(tool.ainvoke(args("second")))

    assert first.startswith("Actual citation save result:")
    assert second.startswith("Actual citation save result:")
    assert service.save_calls == 2
    assert [batch[0].requested_label for batch in service.saved_intents] == [
        "first", "second",
    ]
    assert "mutation_already_attempted" not in first + second


def test_concurrent_save_calls_are_serialized_instead_of_rejected():
    class SerialService(FakeService):
        def __init__(self):
            super().__init__()
            self.active = 0
            self.max_active = 0

        async def save(self, intents):
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            await asyncio.sleep(0.01)
            try:
                return await super().save(intents)
            finally:
                self.active -= 1

    async def run_calls(tool):
        return await asyncio.gather(
            tool.ainvoke(args("first")),
            tool.ainvoke(args("second")),
        )

    service = SerialService()
    tool = create_citation_workflow_tool(service_getter=lambda: service)
    first_loop_results = asyncio.run(run_calls(tool))
    second_loop_results = asyncio.run(run_calls(tool))

    assert service.save_calls == 4
    assert service.max_active == 1
    results = first_loop_results + second_loop_results
    assert all(result.startswith("Actual citation save result:") for result in results)
    assert not any("workflow_busy" in result for result in results)


def test_invalid_action_parameter_combination_has_no_save_side_effect():
    service = FakeService()
    tool = create_citation_workflow_tool(service_getter=lambda: service)

    invalid = asyncio.run(tool.ainvoke({
        "action": "save", "query": "x", "works": [{"requested_label": "x"}],
    }))

    assert "validation error" in invalid
    assert service.save_calls == 0
    asyncio.run(tool.ainvoke(args()))
    assert service.save_calls == 1


def test_search_blocks_keep_each_records_identity_together():
    class Service(FakeService):
        async def search(self, query, *, date_filter=None):
            return [
                ProviderRecord(
                    "crossref", "crossref:10.1234/a", 0, title="Paper A",
                    authors=["Ada Lovelace", "Alan Turing"], year=2021,
                    venue="Journal A", work_type="journal-article",
                    version_kind="published", doi="10.1234/a",
                    identifiers={"doi": "10.1234/a"},
                ),
                ProviderRecord(
                    "openalex", "openalex:W2", 1, title="Paper A (preprint)",
                    year=2020, version_kind="preprint",
                    identifiers={"arxiv": "2001.00002"},
                ),
                ProviderRecord("openalex", "openalex:W3", 2, title="Untracked Note"),
            ], ["crossref:ok", "openalex:ok"]

    tool = create_citation_workflow_tool(service_getter=Service)
    content = asyncio.run(tool.ainvoke({"action": "search", "query": "paper a"}))

    header, body = content.split("\nProvider states:")[0].split("\n", 1)
    assert header.startswith("Found 3 bibliographic record(s).")
    first, second, third = _split_blocks(body)
    assert first == [
        "1. Paper A",
        "   retraction status: not checked",
        "   authors: Ada Lovelace, Alan Turing",
        "   year: 2021; venue: Journal A; type: journal-article; version: published",
        "   DOI: 10.1234/a",
        "   URL: https://doi.org/10.1234/a",
        "   abstract status: unavailable (no abstract retrieved)",
    ]
    assert second == [
        "2. Paper A (preprint)",
        "   retraction status: not checked",
        "   authors: unknown",
        "   year: 2020; venue: unknown; type: unknown; version: preprint",
        "   arXiv: 2001.00002",
        "   URL: https://arxiv.org/abs/2001.00002",
        "   abstract status: unavailable (no abstract retrieved)",
    ]
    assert third[-1] == "   no DOI/arXiv identifier: saving needs descriptive fields"
    assert "pass requested_label plus that block's DOI" in content
    assert "never save identifiers" in content


def _split_blocks(text):
    blocks: list[list[str]] = []
    for line in text.splitlines():
        if line[:1].isdigit():
            blocks.append([line])
        else:
            blocks[-1].append(line)
    return blocks


def test_tool_contract_prefers_identifier_only_saves():
    definitions = CitationWorkflowInput.model_json_schema()["$defs"]
    work_fields = definitions["WorkIntentInput"]["properties"]

    assert "do not re-type title" in TOOL_DESCRIPTION
    assert "preferred, sufficient save target" in work_fields["identifiers"]["description"]
    assert "only when no DOI/arXiv" in work_fields["title"]["description"]
    payload = CitationWorkflowInput.model_validate({
        "action": "save",
        "works": [{
            "requested_label": "Paper A",
            "identifiers": [{"kind": "doi", "value": "10.1234/a"}],
        }],
    })
    intent = payload.works[0].to_domain()
    assert (intent.title, intent.authors, intent.year) == ("", (), None)



def test_search_reports_actual_abstract_source_and_partial_provider_failure():
    class Service(FakeService):
        async def search(self, query, *, date_filter=None):
            return [
                ProviderRecord(
                    "crossref", "crossref:10.1234/a", 0, title="Paper A",
                    doi="10.1234/a",
                    abstract="In a small trial, retrieval reduced unsupported statements.",
                    abstract_source="openalex",
                    abstract_url="https://api.openalex.org/works/W1",
                ),
                ProviderRecord(
                    "datacite", "datacite:10.1234/b", 1, title="Paper B",
                    doi="10.1234/b", snippet="This snippet is not an abstract.",
                ),
            ], ["crossref:ok", "datacite:ok", "openalex:timeout"]

    tool = create_citation_workflow_tool(service_getter=Service)
    content = asyncio.run(tool.ainvoke({
        "action": "search", "query": "retrieval unsupported statements",
    }))

    first, second = _split_blocks(content.split("\nProvider states:")[0].split("\n", 1)[1])
    assert "   DOI: 10.1234/a" in first
    assert "   abstract status: retrieved" in first
    assert "   abstract source: openalex" in first
    assert "   abstract source URL: https://api.openalex.org/works/W1" in first
    assert "   abstract: In a small trial, retrieval reduced unsupported statements." in first
    assert "   abstract status: unavailable (no abstract retrieved)" in second
    assert "This snippet is not an abstract." not in content
    assert "Search incomplete: some providers failed" in content
    assert "does not establish support for the selected claim" in content
    assert "No full text was retrieved." in content


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        (["crossref:timeout", "datacite:network_error"], "Search failed"),
        (["crossref:ok", "datacite:timeout"], "No records returned by the responding providers"),
    ],
)
def test_failed_provider_is_not_reported_as_an_exhaustive_zero_hit_search(states, expected):
    class Service(FakeService):
        async def search(self, query, *, date_filter=None):
            return [], states

    tool = create_citation_workflow_tool(service_getter=Service)
    result = asyncio.run(tool.ainvoke({"action": "search", "query": "claim topic"}))
    assert result.startswith(expected)
    assert "not evidence" in result
    assert "No bibliographic records found" not in result


class _RankedProvider:
    """Offline provider returning a fixed ranked list for every query."""

    def __init__(self, records):
        self.records = records
        self.calls = []

    async def search_text(self, query, *, rows, date_filter=None):
        self.calls.append((query, rows, date_filter))
        return list(self.records)


def _ranked(provider, rank, year, *, doi=None, abstract=None):
    title = f"{provider} rank {rank} ({year})"
    return ProviderRecord(
        provider, f"{provider}:{rank}", rank, title=title, year=year,
        doi=doi or f"10.1234/{provider}-{rank}", abstract=abstract,
        abstract_source=provider if abstract else None,
    )


def _year_pool_service(tmp_path):
    """A real CitationService whose higher-ranked candidates are mostly ineligible."""
    from types import SimpleNamespace

    from skills.citation.service import CitationService

    crossref = _RankedProvider([
        _ranked("crossref", 0, 2010), _ranked("crossref", 1, None),
        _ranked("crossref", 2, 2021, doi="10.1234/shared"),
        _ranked("crossref", 3, 2010), _ranked("crossref", 4, None), _ranked("crossref", 5, 2010),
        _ranked("crossref", 6, 2021), _ranked("crossref", 7, 2022),
        _ranked("crossref", 8, 2021), _ranked("crossref", 9, 2023),
    ])
    datacite = _RankedProvider([
        _ranked("datacite", 0, 2022), _ranked("datacite", 1, 2005), _ranked("datacite", 2, 2005),
        _ranked("datacite", 3, None),
        _ranked("datacite", 4, 2021, doi="10.1234/shared", abstract="Shared abstract from DataCite."),
    ])
    hub = SimpleNamespace(crossref=crossref, datacite=datacite, openalex=None, doi_org=None, fetch=None)
    return CitationService(hub), crossref, datacite


def test_year_filter_runs_before_truncation_so_eligible_candidates_fill_in(tmp_path):
    service, crossref, datacite = _year_pool_service(tmp_path)
    tool = create_citation_workflow_tool(service_getter=lambda: service)
    content = asyncio.run(tool.ainvoke({
        "action": "search", "query": "pool", "year_from": 2021, "year_to": 2022,
    }))

    blocks = _split_blocks(content.split("\nProvider states:")[0].split("\n", 1)[1])
    titles = [block[0].split(". ", 1)[1] for block in blocks]
    # Before the fix only the eligible records among the first ten ranks survived (2 of 5).
    assert titles == [
        "datacite rank 0 (2022)", "crossref rank 2 (2021)", "crossref rank 6 (2021)",
        "crossref rank 7 (2022)", "crossref rank 8 (2021)",
    ]
    assert content.startswith("Found 5 bibliographic record(s).")
    shared = "\n".join(blocks[1])
    assert "   DOI: 10.1234/shared" in shared and "   abstract: Shared abstract from DataCite." in shared
    assert "   abstract source: datacite" in shared
    # Provider requests are unchanged: one call each, same per-provider cap, same filter.
    for provider in (crossref, datacite):
        assert len(provider.calls) == 1
        query, rows, date_filter = provider.calls[0]
        assert (query, rows, date_filter.year_from, date_filter.year_to) == ("pool", 10, 2021, 2022)


def test_year_filtered_search_returns_rows_when_enough_are_eligible_and_bounds_are_inclusive(tmp_path):
    from skills.citation.types import PublishedDateFilter

    service, _crossref, _datacite = _year_pool_service(tmp_path)
    records, _states = asyncio.run(service.search(
        "pool", rows=3, date_filter=PublishedDateFilter.from_year_range(2021, 2022),
    ))
    assert [record.title for record in records] == [
        "datacite rank 0 (2022)", "crossref rank 2 (2021)", "crossref rank 6 (2021)",
    ]
    records, _states = asyncio.run(service.search(
        "pool", date_filter=PublishedDateFilter.from_year_range(2022, None),
    ))
    assert [record.year for record in records] == [2022, 2022, 2023]
    unfiltered, _states = asyncio.run(service.search("pool"))
    assert [(record.provider, record.rank) for record in unfiltered] == [
        ("crossref", 0), ("datacite", 0), ("crossref", 1), ("datacite", 1), ("crossref", 2),
        ("datacite", 2), ("crossref", 3), ("datacite", 3), ("crossref", 4), ("crossref", 5),
    ]
    assert None in [record.year for record in unfiltered]  # Unknown years stay without a filter.


def test_repeated_search_records_are_marked_and_counted_within_one_task(tmp_path):
    service, _crossref, _datacite = _year_pool_service(tmp_path)
    tool = create_citation_workflow_tool(service_getter=lambda: service)

    def search(**args):
        message = asyncio.run(tool.ainvoke({
            "type": "tool_call", "id": "call", "name": TOOL_NAME, "args": {"action": "search", "query": "pool", **args},
        }))
        return message.content, message.artifact

    first, first_counts = search(year_from=2021, year_to=2022)
    assert "already returned" not in first and "added no new records" not in first
    assert (first_counts["new_candidate_count"], first_counts["new_abstract_count"]) == (5, 1)

    wider, wider_counts = search()
    assert "8 new record(s); 2 already returned by earlier searches in this task." in wider
    marked = [block[0] for block in _split_blocks(wider.split("\nProvider states:")[0].split("\n", 2)[2])
              if "   already returned earlier in this task" in block]
    assert marked == ["2. datacite rank 0 (2022)", "5. crossref rank 2 (2021)"]
    assert (wider_counts["candidate_count"], wider_counts["new_candidate_count"]) == (10, 8)
    assert wider_counts["new_abstract_count"] == 0  # The only abstract was already shown.

    repeat, repeat_counts = search(year_from=2021, year_to=2022)
    assert "This search added no new records: all were already returned by earlier searches in this task." in repeat
    assert repeat.count("   already returned earlier in this task") == 5
    assert (repeat_counts["new_candidate_count"], repeat_counts["new_abstract_count"]) == (0, 0)

    next_service, _crossref, _datacite = _year_pool_service(tmp_path)
    next_tool = create_citation_workflow_tool(service_getter=lambda: next_service)
    fresh = asyncio.run(next_tool.ainvoke({"action": "search", "query": "pool", "year_from": 2021, "year_to": 2022}))
    assert "already returned" not in fresh  # A new task starts without repeats.
