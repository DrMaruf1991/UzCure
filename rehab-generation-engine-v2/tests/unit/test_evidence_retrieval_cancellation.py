"""Real retrieval lifecycle with injected cache and service; no live requests.

Cancellation must preserve active readers, evict abandoned/failed work, and
retain exactly one dispatch ledger row per actual service invocation.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.evidence_gaps import SOURCE_GAP_AUDIT
from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointEvidenceRetriever
from app.features.plan_generation.infrastructure.evidence_retriever import (
    PubMedEvidenceRetriever,
    _intervention_for,
)


def _query():
    return EvidenceQuery(
        condition="ankle sprain", intervention="balance training", domain="exercise",
        query_id="synthetic-q", status="REQUIRED",
    )


def _cached_article():
    return EvidenceArticle(
        pmid="synthetic-123", title="Synthetic ankle sprain balance training fixture",
        journal="Fixture", year="2026", url="https://example.invalid/source",
        passage="Synthetic fixture text about ankle sprain balance training; no clinical recommendation.",
    )


def _outbound_article():
    row = _cached_article()
    return SimpleNamespace(
        pmid=row.pmid, title=row.title, url=row.url, abstract=row.passage,
        journal=row.journal, year=row.year,
    )


def _dispatches(retriever):
    return [row for row in retriever.query_audit if row.get("kind") == "pubmed_dispatch"]


@pytest.mark.asyncio
# An unreadable cache is a recorded miss: the outbound search runs (C5-3).
@pytest.mark.parametrize("cache_state,expected_calls", [("hit", 0), ("miss", 1), ("error", 1)])
async def test_local_cache_exact_outbound_search_boundary(monkeypatch, cache_state, expected_calls):
    counts = {"cache_lookups": 0, "external_service_calls": 0}

    async def lookup(condition, intervention):
        counts["cache_lookups"] += 1
        if cache_state == "error":
            raise RuntimeError("synthetic cache unavailable")
        return [_cached_article()] if cache_state == "hit" else []

    class Service:
        async def search(self, *args, **kwargs):
            counts["external_service_calls"] += 1
            if cache_state == "hit":
                raise AssertionError("cache hit must not dispatch")
            return [_outbound_article()], SimpleNamespace(source="pubmed_live")

    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", Service)
    retriever = PubMedEvidenceRetriever(cache_lookup=lookup)
    result = await retriever.retrieve(_query())
    assert counts == {"cache_lookups": 1, "external_service_calls": expected_calls}
    assert len(result) == 1 and result[0].query_ids == ("synthetic-q",)
    assert len(_dispatches(retriever)) == expected_calls


@pytest.mark.asyncio
async def test_public_retrieve_surviving_reader_is_not_cancelled(monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    class Service:
        async def search(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            entered.set()
            await release.wait()
            return [_outbound_article()], SimpleNamespace(source="pubmed_live")

    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", Service)
    retriever = PubMedEvidenceRetriever()
    first = asyncio.create_task(retriever.retrieve(_query()))
    await asyncio.wait_for(entered.wait(), timeout=2)
    second = asyncio.create_task(retriever.retrieve(_query()))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    result = await asyncio.wait_for(second, timeout=2)
    assert len(result) == 1 and calls == 1


@pytest.mark.asyncio
async def test_public_retrieve_cancelled_task_is_not_a_cached_answer(monkeypatch):
    entered = asyncio.Event()
    calls = 0

    class Service:
        async def search(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                entered.set()
                await asyncio.Event().wait()
            return [_outbound_article()], SimpleNamespace(source="pubmed_live")

    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", Service)
    retriever = PubMedEvidenceRetriever()
    first = asyncio.create_task(retriever.retrieve(_query()))
    await asyncio.wait_for(entered.wait(), timeout=2)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    result = await asyncio.wait_for(retriever.retrieve(_query()), timeout=2)
    assert len(result) == 1 and calls == 2


@pytest.mark.asyncio
async def test_shared_search_keeps_dispatch_attribution_after_owner_cancel(monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    class Service:
        async def search(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            entered.set()
            await release.wait()
            return [_outbound_article()], SimpleNamespace(source="pubmed_live")

    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", Service)
    retriever = PubMedEvidenceRetriever()
    query = _query()
    intervention = _intervention_for(query)
    first = asyncio.create_task(retriever._search_pubmed(query, intervention))
    await asyncio.wait_for(entered.wait(), timeout=2)
    second = asyncio.create_task(retriever._search_pubmed(query, intervention))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    result = await asyncio.wait_for(second, timeout=2)
    assert len(result) == 1 and calls == 1
    assert len(_dispatches(retriever)) == calls, retriever.query_audit
    assert _dispatches(retriever)[0]["outcome"] == "completed"
    assert all(
        row["physical_request"] is False
        for row in retriever.query_audit if row.get("kind") == "pubmed_search"
    )


@pytest.mark.asyncio
async def test_all_readers_cancel_records_dispatch_and_stops_outbound(monkeypatch):
    entered, stopped = asyncio.Event(), asyncio.Event()
    calls = 0

    class Service:
        async def search(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", Service)
    retriever = PubMedEvidenceRetriever()
    first = asyncio.create_task(retriever.retrieve(_query()))
    await asyncio.wait_for(entered.wait(), timeout=2)
    second = asyncio.create_task(retriever.retrieve(_query()))
    await asyncio.sleep(0)
    first.cancel()
    second.cancel()
    results = await asyncio.wait_for(asyncio.gather(first, second, return_exceptions=True), timeout=2)
    assert all(isinstance(result, asyncio.CancelledError) for result in results)
    await asyncio.wait_for(stopped.wait(), timeout=2)
    assert not retriever._run_memo
    assert not retriever._effective_pubmed_searches
    assert not retriever._shared_readers
    assert len(_dispatches(retriever)) == calls == 1, retriever.query_audit
    assert _dispatches(retriever)[0]["outcome"] == "cancelled"


@pytest.mark.asyncio
async def test_source_failure_evicts_both_task_layers_and_retry_dispatches(monkeypatch):
    calls = 0

    class Service:
        async def search(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], SimpleNamespace(source="pubmed_timeout")
            return [_outbound_article()], SimpleNamespace(source="pubmed_live")

    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", Service)
    retriever = PubMedEvidenceRetriever()
    # The failure is the question's recorded gap (owner order 2026-10-09), never
    # an empty answer, and it is not kept as an answer by either task layer.
    assert await retriever.retrieve(_query()) == []
    assert [row["outcome"] for row in retriever.query_audit if row.get("kind") == "retrieval_summary"] == ["failed"]
    assert [(row["query_id"], row["reason"]) for row in retriever.query_audit
            if row.get("kind") == SOURCE_GAP_AUDIT] == [("synthetic-q", "source_unavailable")]
    assert not retriever._run_memo and not retriever._effective_pubmed_searches
    assert not retriever._shared_readers
    assert len(await retriever.retrieve(_query())) == 1
    assert calls == 2
    assert len(_dispatches(retriever)) == 2


@pytest.mark.asyncio
async def test_real_checkpoint_capture_keeps_one_dispatch_and_marks_replay(monkeypatch):
    class Memory:
        def __init__(self):
            self.rows = {}

        async def read(self, key):
            return self.rows.get(key)

        async def write(self, key, value):
            self.rows[key] = value

    calls = 0

    class Service:
        async def search(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0)
            return [_outbound_article()], SimpleNamespace(source="pubmed_live")

    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", Service)
    retriever = CheckpointEvidenceRetriever(PubMedEvidenceRetriever(), Memory())
    first = _query()
    second = replace(first, query_id="synthetic-second")
    await asyncio.gather(retriever.retrieve(first), retriever.retrieve(second))
    assert calls == 1
    fresh = [row for row in _dispatches(retriever) if not row.get("checkpoint_replay")]
    assert len(fresh) == 1
    assert fresh[0]["outcome"] == "completed" and fresh[0]["duration_ms"] >= 0
    await retriever.retrieve(first)
    assert calls == 1
    assert len([row for row in _dispatches(retriever) if not row.get("checkpoint_replay")]) == 1
    assert any(row.get("checkpoint_replay") for row in retriever.query_audit)
