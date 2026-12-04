import asyncio
from unittest.mock import AsyncMock
import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever, EvidenceUnavailable


def test_failed_primary_cache_does_not_authorize_external_search():
    retriever = PubMedEvidenceRetriever(cache_lookup=AsyncMock(side_effect=RuntimeError('synthetic outage')))
    retriever._search_pubmed = AsyncMock(return_value=[])
    with pytest.raises(EvidenceUnavailable):
        asyncio.run(retriever.retrieve(EvidenceQuery(condition='stroke')))
    retriever._search_pubmed.assert_not_awaited()
    assert any(row.get('kind') == 'cache_lookup' and row.get('outcome') == 'technical_failure' for row in retriever.query_audit)
    assert not any(row.get('outcome') == 'empty' for row in retriever.query_audit)


def test_failed_exact_cache_does_not_buy_completed_work_again():
    retriever = PubMedEvidenceRetriever(exact_cache_lookup=AsyncMock(side_effect=RuntimeError('synthetic outage')))
    class Service:
        db = None
        search = AsyncMock(return_value=([], None))
    service = Service()
    with pytest.raises(EvidenceUnavailable):
        asyncio.run(retriever._shared_pubmed_search(service, 'stroke', 'rehabilitation'))
    service.search.assert_not_awaited()
    assert not any(row.get('physical_request') for row in retriever.query_audit)


@pytest.mark.asyncio
async def test_exact_cache_failure_cannot_fall_through_to_guidelines(monkeypatch):
    service = type("Service", (), {"db": None, "search": AsyncMock(return_value=([], None))})()
    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", lambda: service)
    guidelines = AsyncMock(return_value=[])
    retriever = PubMedEvidenceRetriever(
        exact_cache_lookup=AsyncMock(side_effect=TimeoutError("synthetic timeout")),
        guideline_fallback=guidelines,
    )
    with pytest.raises(EvidenceUnavailable):
        await retriever.retrieve(EvidenceQuery(condition="stroke"))
    guidelines.assert_not_awaited()
    service.search.assert_not_awaited()


@pytest.mark.asyncio
async def test_recovered_exact_cache_reuses_completed_result_without_dispatch():
    from types import SimpleNamespace
    completed = ([SimpleNamespace(pmid="fixture-1")], SimpleNamespace(source="pubmed_live"))
    lookup = AsyncMock(side_effect=[RuntimeError("synthetic outage"), completed])
    retriever = PubMedEvidenceRetriever(exact_cache_lookup=lookup)
    service = type("Service", (), {"db": None, "search": AsyncMock()})()
    with pytest.raises(EvidenceUnavailable):
        await retriever._shared_pubmed_search(service, "stroke", "rehabilitation")
    result, _, shared = await retriever._shared_pubmed_search(service, "stroke", "rehabilitation")
    assert [row.pmid for row in result] == ["fixture-1"]
    assert not shared
    assert lookup.await_count == 2
    service.search.assert_not_awaited()


@pytest.mark.asyncio
async def test_factory_db_failure_is_not_erased_before_retrieval_gate(monkeypatch):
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
    retriever = module.build_evidence_retriever(db=object())
    retriever._search_pubmed = AsyncMock(return_value=[])
    with pytest.raises(EvidenceUnavailable):
        await retriever.retrieve(EvidenceQuery(condition='synthetic-factory-cache-lookup'))
    retriever._search_pubmed.assert_not_awaited()
    assert session.query.call_count == 1
    session.execute.assert_not_called()  # no silent legacy SQL retry on any DB failure
