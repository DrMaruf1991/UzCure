"""A cache failure is neither "no evidence" nor a job stop (C5-3).

The original contract here was right that an unreadable cache must never be
reported as an empty answer. It also stopped the generation, after paid Call 1,
although PubMed (free) was reachable. An unreadable cache is now a recorded
technical failure treated as a miss: the source answers, and a genuine source
failure is the question's recorded gap, never an evidence answer.
"""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    EvidenceUnavailable,
    PubMedEvidenceRetriever,
)

_ARTICLE = EvidenceArticle(
    pmid="30000001", title="Stroke rehabilitation", journal="Fixture", year="2025",
    url="https://pubmed.ncbi.nlm.nih.gov/30000001/", passage="Passage.",
)


def test_failed_primary_cache_is_recorded_and_the_source_answers():
    retriever = PubMedEvidenceRetriever(cache_lookup=AsyncMock(side_effect=RuntimeError('synthetic outage')))
    retriever._search_pubmed = AsyncMock(return_value=[_ARTICLE])
    found = asyncio.run(retriever.retrieve(EvidenceQuery(condition='stroke')))
    assert [a.pmid for a in found] == ["30000001"]
    retriever._search_pubmed.assert_awaited_once()
    assert any(row.get('kind') == 'cache_lookup' and row.get('outcome') == 'technical_failure'
               for row in retriever.query_audit)


def test_failed_primary_cache_and_failed_source_are_a_recorded_source_gap():
    """Neither failure is an evidence answer: the cache's is a technical-failure
    row, the source's is the question's explicit gap (owner order 2026-10-09),
    and nothing in the audit reads as an empty search."""
    from app.features.plan_generation.application.evidence_gaps import SOURCE_GAP_AUDIT, evidence_gaps

    retriever = PubMedEvidenceRetriever(cache_lookup=AsyncMock(side_effect=RuntimeError('synthetic outage')))
    retriever._search_pubmed = AsyncMock(side_effect=EvidenceUnavailable("synthetic source outage"))
    found = asyncio.run(retriever.retrieve(EvidenceQuery(condition='stroke', query_id='q-stroke')))
    assert found == []
    audit = retriever.query_audit
    assert not any(row.get('outcome') in {'empty', 'hit', 'returned'} for row in audit)
    assert [row['outcome'] for row in audit if row.get('kind') == 'cache_lookup'] == ['technical_failure']
    assert [row['outcome'] for row in audit if row.get('kind') == 'retrieval_summary'] == ['failed']
    [gap_row] = [row for row in audit if row.get('kind') == SOURCE_GAP_AUDIT]
    assert (gap_row['query_id'], gap_row['reason']) == ('q-stroke', 'source_unavailable')
    assert [g['query_id'] for g in evidence_gaps(audit)] == ['q-stroke']


def test_failed_exact_cache_dispatches_the_identical_search_once():
    retriever = PubMedEvidenceRetriever(exact_cache_lookup=AsyncMock(side_effect=RuntimeError('synthetic outage')))

    class Service:
        db = None
        search = AsyncMock(return_value=([], None))
    service = Service()
    asyncio.run(retriever._shared_pubmed_search(service, 'stroke', 'rehabilitation'))
    service.search.assert_awaited_once()
    rows = retriever.query_audit
    assert [r["outcome"] for r in rows if r["kind"] == "pubmed_exact_cache"] == ["error"]
    assert sum(1 for r in rows if r.get('physical_request')) == 1


@pytest.mark.asyncio
async def test_recovered_exact_cache_reuses_completed_result_without_dispatch():
    from types import SimpleNamespace
    completed = ([SimpleNamespace(pmid="fixture-1")], SimpleNamespace(source="pubmed_live"))
    lookup = AsyncMock(side_effect=[RuntimeError("synthetic outage"), completed])
    service = type("Service", (), {"db": None, "search": AsyncMock(return_value=([], None))})()
    first = PubMedEvidenceRetriever(exact_cache_lookup=lookup)
    await first._shared_pubmed_search(service, "stroke", "rehabilitation")
    second = PubMedEvidenceRetriever(exact_cache_lookup=lookup)
    result, _, shared = await second._shared_pubmed_search(service, "stroke", "rehabilitation")
    assert [row.pmid for row in result] == ["fixture-1"]
    assert not shared
    assert lookup.await_count == 2
    service.search.assert_awaited_once()  # only the search made while the cache was unreadable


@pytest.mark.asyncio
async def test_factory_db_failure_is_recorded_not_erased(monkeypatch):
    from unittest.mock import MagicMock
    from app.features.plan_generation.infrastructure import evidence_retriever as module
    from app.services import cached_evidence_store as cache
    import app.db.database as database
    monkeypatch.setattr(module, '_fixture_answered_stack', lambda: False)
    monkeypatch.setattr(cache, '_l1_cache', {})
    session = MagicMock()
    session.__enter__.return_value = session
    session.query.side_effect = RuntimeError('synthetic private database error')
    session.execute.side_effect = RuntimeError('synthetic private database error')
    monkeypatch.setattr(database, 'SessionLocal', lambda: session)
    from tests.unit.test_in_memory_evidence_cache_honours_max_age import _no_source_use
    retriever = module.build_evidence_retriever(db=object(), permission_use=_no_source_use())
    retriever._inner._search_pubmed = AsyncMock(return_value=[])
    assert await retriever.retrieve(EvidenceQuery(condition='synthetic-factory-cache-lookup')) == []
    retriever._search_pubmed.assert_awaited_once()
    assert session.query.call_count == 1
    session.execute.assert_not_called()  # no silent legacy SQL retry on any DB failure
    assert any(row.get('kind') == 'cache_lookup' and row.get('outcome') == 'technical_failure'
               for row in retriever.query_audit)
