import asyncio
from dataclasses import replace

import pytest

from skills.citation.providers.base import BibliographicQuery, ProviderRecord
from skills.citation.providers.doi_org import StructuredRecord
from skills.citation.providers.net import ProviderError
from skills.citation.resolution import WorkIdentifier, WorkIntent, WorkResolver


class SearchProvider:
    def __init__(self, records=(), error=None):
        self.records = list(records)
        self.error = error
        self.calls = []

    async def search_work(self, query, *, rows):
        self.calls.append((query, rows))
        if self.error:
            raise self.error
        return list(self.records)


class DoiProvider:
    def __init__(self, record=None, error=None):
        self.record = record
        self.error = error
        self.calls = []

    async def fetch_structured(self, doi):
        self.calls.append(doi)
        if self.error:
            raise self.error
        return self.record


def record(provider, doi="10.1000/work", *, title="A Work", version="published", authors=None):
    return ProviderRecord(
        provider, f"{provider}:{doi}", 0, title=title,
        authors=authors or ["Ada Author"], year=2020, doi=doi,
        venue="A Venue" if version == "published" else "",
        work_type="article" if version == "published" else "preprint",
        version_kind=version,
    )


def csl(doi="10.1000/work", *, title="A Work"):
    return StructuredRecord(doi, title=title, authors=["Ada Author"], year=2020, venue="A Venue", work_type="article")


def run(resolver, intent=None):
    return asyncio.run(resolver.resolve(intent or WorkIntent("work", title="A Work", authors=("Ada Author",))))


def test_provider_order_does_not_change_resolution_and_deduplicates_doi():
    a, b = SearchProvider([record("crossref")]), SearchProvider([record("datacite")])
    first = run(WorkResolver(crossref=a, datacite=b, doi_org=DoiProvider(csl())))
    second = run(WorkResolver(crossref=b, datacite=a, doi_org=DoiProvider(csl())))
    assert first.decision.status == second.decision.status == "eligible"
    assert first.decision.record.provider == second.decision.record.provider == "doi.org"


def test_partial_provider_failure_can_resolve_but_all_failure_cannot():
    good = SearchProvider([record("datacite")])
    failed = SearchProvider(error=ProviderError("crossref", "secret should not propagate"))
    outcome = run(WorkResolver(crossref=failed, datacite=good, doi_org=DoiProvider(csl())))
    assert outcome.decision.status == "eligible"
    assert all("secret" not in state.detail for state in outcome.provider_states)
    all_failed = run(WorkResolver(crossref=failed, datacite=failed, doi_org=DoiProvider(csl())))
    assert all_failed.decision.status == "provider_failed"


@pytest.mark.parametrize("found,looked_up,expected", [
    (True, None, True), (True, False, True), (False, True, True), (None, True, True),
    (False, None, False), (None, False, False), (None, None, None),
])
def test_a_retraction_named_by_either_source_survives_a_title_lookup(found, looked_up, expected):
    outcome = run(WorkResolver(
        crossref=SearchProvider([replace(record("crossref"), retracted=found)]), datacite=SearchProvider(),
        doi_org=DoiProvider(replace(csl(), retracted=looked_up)),
    ))
    assert outcome.decision.status == "eligible" and outcome.decision.record.retracted is expected


def test_refetch_conflict_blocks_eligibility():
    resolver = WorkResolver(
        crossref=SearchProvider([record("crossref")]),
        datacite=SearchProvider([]),
        doi_org=DoiProvider(csl(title="Different Work")),
    )
    assert run(resolver).decision.status == "verification_failed"


def test_same_title_different_versions_use_model_selection_before_refetch():
    resolver = WorkResolver(
        crossref=SearchProvider([record("crossref", "10.1000/pub")]),
        datacite=SearchProvider([record("datacite", "10.1000/pre", version="preprint")]),
        doi_org=DoiProvider(csl("10.1000/pre")),
    )
    intent = WorkIntent(
        "preprint", title="A Work", authors=("Ada Author",),
        version_kind="preprint",
    )

    outcome = run(resolver, intent)

    assert outcome.decision.status == "eligible"
    assert outcome.decision.record.doi == "10.1000/pre"
    assert outcome.decision.record.version_kind == "preprint"
    assert resolver._doi_org.calls == ["10.1000/pre"]


@pytest.mark.parametrize("year,reason", [(2020, "earliest_year_tie"), (None, "earliest_year_missing")])
def test_earliest_ambiguity_returns_before_doi_refetch(year, reason):
    published = record("crossref", "10.1000/pub")
    preprint = record("datacite", "10.1000/pre", version="preprint")
    published.year = preprint.year = year
    doi_org = DoiProvider(csl("10.1000/pub"))
    resolver = WorkResolver(
        crossref=SearchProvider([published]),
        datacite=SearchProvider([preprint]),
        doi_org=doi_org,
    )

    outcome = run(resolver, WorkIntent("earliest", title="A Work", version_kind="earliest"))

    assert outcome.decision.status == "ambiguous"
    assert outcome.decision.reason_code == reason
    assert outcome.decision.record is None
    assert outcome.decision.alternatives == (published, preprint)
    assert [(state.provider, state.status) for state in outcome.provider_states] == [
        ("crossref", "ok"), ("datacite", "ok"),
    ]
    assert doi_org.calls == []


def test_exact_doi_refetch_uses_authoritative_metadata_without_semantic_veto():
    intent = WorkIntent("work", title="A Work", identifiers=(WorkIdentifier("doi", "10.1000/work"),))
    doi_org = DoiProvider(csl(title="Different Work"))
    resolver = WorkResolver(
        crossref=SearchProvider([record("crossref")]),
        datacite=SearchProvider([]), doi_org=doi_org,
    )
    outcome = run(resolver, intent)
    assert outcome.decision.status == "eligible"
    assert outcome.decision.reason_code == "exact_identifier"
    assert outcome.decision.record.title == "Different Work"
    assert doi_org.calls == ["10.1000/work"]
    assert resolver._providers[0][1].calls == []


def test_bibliographic_projection_is_structured_and_excludes_policy_fields():
    intent = WorkIntent(
        "x",
        title="A Work",
        authors=("Ada Author",),
        year=2020,
        venue="A Venue",
        work_type="article",
    )
    assert WorkResolver.bibliographic_query_for(intent) == BibliographicQuery(
        "A Work", ("Ada Author",), 2020, "A Venue", "article"
    )


def test_explicit_doi_uses_exact_lane_without_fuzzy_provider_search():
    crossref, datacite = SearchProvider([record("crossref")]), SearchProvider([])
    doi_org = DoiProvider(csl())
    resolver = WorkResolver(
        crossref=crossref, datacite=datacite, doi_org=doi_org
    )
    intent = WorkIntent(
        "work",
        title="A Work",
        identifiers=(WorkIdentifier("doi", "10.1000/work"),),
    )

    outcome = run(resolver, intent)

    assert outcome.decision.status == "eligible"
    assert doi_org.calls == ["10.1000/work"]
    assert crossref.calls == datacite.calls == []


def test_exact_doi_alias_accepts_authoritative_canonical_record():
    crossref, datacite = SearchProvider(), SearchProvider()
    doi_org = DoiProvider(csl("10.1000/canonical"))
    resolver = WorkResolver(
        crossref=crossref, datacite=datacite, doi_org=doi_org
    )
    intent = WorkIntent(
        "work",
        title="A Work",
        identifiers=(WorkIdentifier("doi", "10.1000/legacy"),),
    )

    outcome = run(resolver, intent)

    assert outcome.decision.status == "eligible"
    assert outcome.decision.record.doi == "10.1000/canonical"
    assert outcome.decision.record.aliases == ("10.1000/legacy",)


def test_matching_arxiv_and_datacite_doi_share_one_exact_lane():
    crossref, datacite = SearchProvider(), SearchProvider()
    doi = "10.48550/arxiv.1706.03762"
    doi_org = DoiProvider(csl(doi))
    resolver = WorkResolver(
        crossref=crossref, datacite=datacite, doi_org=doi_org
    )
    intent = WorkIntent(
        "preprint",
        title="A Work",
        identifiers=(
            WorkIdentifier("doi", doi),
            WorkIdentifier("arxiv", "1706.03762v7"),
        ),
    )

    outcome = run(resolver, intent)

    assert outcome.decision.status == "eligible"
    assert outcome.decision.record.identifiers["arxiv"] == "1706.03762"
    assert outcome.decision.record.version_kind == "preprint"
    assert doi_org.calls == [doi]
    assert crossref.calls == datacite.calls == []


def test_unrelated_doi_and_arxiv_identifiers_require_disambiguation():
    crossref, datacite = SearchProvider(), SearchProvider()
    doi_org = DoiProvider(csl())
    resolver = WorkResolver(
        crossref=crossref, datacite=datacite, doi_org=doi_org
    )
    intent = WorkIntent(
        "two manifestations",
        identifiers=(
            WorkIdentifier("doi", "10.1000/published"),
            WorkIdentifier("arxiv", "1706.03762"),
        ),
    )

    outcome = run(resolver, intent)

    assert outcome.decision.status == "ambiguous"
    assert outcome.decision.reason_code == "multiple_exact_identifiers"
    assert crossref.calls == datacite.calls == doi_org.calls == []


def test_explicit_arxiv_defers_to_authority_without_fuzzy_search():
    crossref, datacite = SearchProvider([record("crossref")]), SearchProvider([])
    resolver = WorkResolver(
        crossref=crossref, datacite=datacite, doi_org=DoiProvider(csl())
    )
    intent = WorkIntent(
        "preprint", identifiers=(WorkIdentifier("arxiv", "2001.00001"),)
    )

    outcome = run(resolver, intent)

    assert outcome.decision.status == "unsupported"
    assert outcome.decision.reason_code == "exact_arxiv_requires_authority"
    assert crossref.calls == datacite.calls == []


def test_conflicting_exact_identifiers_abstain_without_network_calls():
    crossref, datacite = SearchProvider(), SearchProvider()
    doi_org = DoiProvider(csl())
    resolver = WorkResolver(
        crossref=crossref, datacite=datacite, doi_org=doi_org
    )
    intent = WorkIntent(
        "conflict",
        identifiers=(
            WorkIdentifier("doi", "10.1000/one"),
            WorkIdentifier("doi", "10.1000/two"),
        ),
    )

    outcome = run(resolver, intent)

    assert outcome.decision.status == "identity_conflict"
    assert outcome.decision.reason_code == "multiple_exact_identifiers"
    assert crossref.calls == datacite.calls == doi_org.calls == []


def test_no_doi_never_becomes_write_eligible():
    item = record("openalex", doi="")
    item.doi = None
    outcome = run(WorkResolver(crossref=SearchProvider([item]), datacite=SearchProvider([]), doi_org=DoiProvider(csl())))
    assert outcome.decision.status == "unsupported"
    assert outcome.decision.reason_code == "unsupported_no_doi"
