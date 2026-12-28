"""A retracted work is named in search and on saving; long records stay bounded."""

import pytest

from skills.citation.providers.base import ProviderRecord, retraction_status
from skills.citation.providers.crossref import parse_work_item
from skills.citation.providers.doi_org import parse_csl
from skills.citation.tool import _format_records, _format_save_notes
from skills.citation.types import CanonicalIdentity, SaveItemOutcome, SaveReceipt

RETRACTION = [{"DOI": "10.1000/c", "type": "correction"}, {"DOI": "10.1000/r", "type": "retraction"}]


@pytest.mark.parametrize("item,expected", [
    ({"source": "Crossref", "updated-by": RETRACTION}, True),
    ({"source": "Crossref", "updated-by": RETRACTION[:1]}, False),
    ({"source": "Crossref", "title": "RETRACTED: A study"}, True),
    ({"source": "Crossref", "title": ["[Retracted] A study"]}, True),
    ({"source": "Crossref", "title": "RETRACTED ARTICLE: A study"}, True),
    ({"source": "Crossref", "title": "RETRACTED A study"}, True),
    ({"source": "Crossref", "title": "Retracted science and the retraction index"}, False),
    ({"source": "Crossref", "title": "Retracted articles in biomedical research: a review"}, False),
    ({"source": "Crossref", "title": "RETRACTED SCIENCE AND THE RETRACTION INDEX"}, False),
    ({"source": "Crossref", "title": "A study"}, False),
    ({"title": "A dataset"}, None),
])
def test_retraction_status(item, expected):
    assert retraction_status(item) is expected


def test_search_and_exact_doi_read_the_same_notice():
    item = {"DOI": "10.1000/x", "title": ["A study"], "updated-by": RETRACTION}
    assert parse_work_item(item, 0).retracted is True
    assert parse_work_item({"DOI": "10.1000/x", "title": ["A study"]}, 0).retracted is False
    assert parse_csl("10.1000/x", {"title": "A study", "source": "Crossref", "updated-by": RETRACTION}).retracted is True
    assert parse_csl("10.5281/x", {"title": "A dataset"}).retracted is None


def _record(**changes) -> ProviderRecord:
    return ProviderRecord("crossref", "crossref:10.1000/x", 0, title="A study", doi="10.1000/x", **changes)


def test_search_output_names_retraction_and_bounds_long_fields():
    text = _format_records([_record(retracted=True)], ["crossref:ok"])
    assert "RETRACTED" in text
    text = _format_records([_record()], ["crossref:ok"])
    assert "retraction status: not checked" in text
    authors = [f"Author {index}" for index in range(500)]
    text = _format_records([_record(retracted=False, authors=authors, abstract="a" * 200_000)], ["crossref:ok"])
    assert "retract" not in text.casefold()
    assert "500 authors in total" in text and "200000 characters" in text
    assert len(text) < 6_000


@pytest.mark.parametrize("retracted,expected", [
    (True, "RETRACTED"), (None, "not checked"), (False, None),
])
def test_save_notes(retracted, expected):
    receipt = SaveReceipt(
        "src-1", CanonicalIdentity("doi", "10.1000/x"), "10.1000/x", "A study", 2020,
        "journal-article", "doi_identity_verified", "[[cite:src-1]]",
    )

    class Outcome:
        items = (SaveItemOutcome(0, "A", "verified", "verified_not_persisted", receipt, retracted=retracted),)

    notes = _format_save_notes(Outcome())
    if expected is None:
        assert "retract" not in notes.casefold()
    else:
        assert expected in notes
