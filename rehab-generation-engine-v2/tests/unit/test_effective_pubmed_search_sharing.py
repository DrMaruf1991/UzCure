"""Regression for the converging q1/q4 searches in staging case 3."""
import asyncio
from collections import Counter
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever
from tests.support import reached


@pytest.mark.asyncio
async def test_distinct_questions_share_only_the_identical_index_request(monkeypatch):
    sent = []

    class PubMed:
        async def search(self, condition, intervention, **kwargs):
            sent.append((condition, intervention, tuple(sorted(kwargs.items()))))
            await asyncio.sleep(0)
            return [], SimpleNamespace(source="pubmed_live_empty", full_query_string=intervention)

    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", PubMed)
    retriever = PubMedEvidenceRetriever()
    questions = [
        EvidenceQuery(condition="total knee arthroplasty", domain="exercise",
                      intervention="rehabilitation", population=population,
                      rehabilitation_phase=phase, query_id=str(i))
        for i, (population, phase) in enumerate([
            ("adults after right total knee arthroplasty", "postoperative week 5"),
            ("adults after total knee arthroplasty with obesity", "postoperative rehabilitation"),
        ])
    ]
    await asyncio.gather(*(retriever.retrieve(q) for q in questions))
    counts = Counter(sent)
    assert len(sent) == 2, "one shared targeted search and one shared condition-only fallback"
    assert {(condition, intervention) for condition, intervention, _ in sent} == {
        ("total knee arthroplasty", "(rehabilitation)"), ("total knee arthroplasty", "")}
    assert max(counts.values()) == 1
    await retriever.retrieve(questions[0])
    assert len(sent) == 2
    summaries = [r for r in retriever.query_audit if r.get("kind") == "retrieval_summary"]
    assert len(summaries) == 3, "each original question retains its own provenance"


@pytest.mark.asyncio
async def test_effective_search_failure_is_not_a_durable_cached_answer(monkeypatch):
    calls = 0

    class PubMed:
        async def search(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise TimeoutError("network boundary")
            return [], SimpleNamespace(source="pubmed_live_empty")

    retriever = PubMedEvidenceRetriever()
    query = EvidenceQuery(condition="knee pain", domain="exercise", intervention="exercise")
    from app.features.plan_generation.infrastructure.evidence_retriever import _intervention_for
    intervention = _intervention_for(query)
    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", PubMed)
    with pytest.raises(TimeoutError):
        await retriever._search_pubmed(query, intervention)
    await retriever._search_pubmed(query, intervention)
    assert calls == 3, "the failed send is retried by a new reader, then the honest-empty fallback runs"
    await retriever._search_pubmed(query, intervention)
    assert calls == 3, "both completed forms are shared, while the failed send was never cached"

@pytest.mark.asyncio
async def test_cancelling_one_shared_reader_does_not_cancel_another():
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    class PubMed:
        async def search(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            entered.set()
            await release.wait()
            return [], SimpleNamespace(source="pubmed_live_empty", relaxation="original")

    retriever = PubMedEvidenceRetriever()
    first = asyncio.create_task(retriever._shared_pubmed_search(PubMed(), "knee", "exercise"))
    await reached(entered, first)
    second = asyncio.create_task(retriever._shared_pubmed_search(PubMed(), "knee", "exercise"))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    articles, audit, shared = await second
    audit.relaxation = "changed by one reader"
    _, independent_audit, _ = await retriever._shared_pubmed_search(PubMed(), "knee", "exercise")
    assert shared and calls == 1
    assert independent_audit.relaxation == "original"


@pytest.mark.asyncio
async def test_last_cancelled_reader_cancels_outbound_search():
    entered = asyncio.Event()
    stopped = asyncio.Event()

    class PubMed:
        async def search(self, *args, **kwargs):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

    retriever = PubMedEvidenceRetriever()
    reader = asyncio.create_task(retriever._shared_pubmed_search(PubMed(), "knee", "exercise"))
    await reached(entered, reader)
    reader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reader
    await asyncio.wait_for(stopped.wait(), timeout=1)
    assert not retriever._effective_pubmed_searches
