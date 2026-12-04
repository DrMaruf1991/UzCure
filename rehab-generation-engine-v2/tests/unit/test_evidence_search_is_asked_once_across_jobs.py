"""An evidence question NCBI already answered is not asked again (OM-58N, D-14, L-22, UA-5, A3 D7).

OM-58N / A3 D7: the exact-request cache stored only non-empty answers, so a
question NCBI answered with nothing was re-asked on every job and every retry.
An empty answer is now remembered for a short window (exact request identity,
never a failure), so evidence published since is found within a day.

UA-5: two jobs in one worker process missing the same exact request at the
same moment each dispatched it. The live search is now single-flight per
exact identity inside the process; the second job awaits the first job's
search, ledgers it as shared (no physical request) and screens it itself.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever
from app.models.evidence_cache import EvidenceCache
from app.services.exact_pubmed_cache import read_exact, request_identity, write_exact
from app.services.rehab.pubmed_service import ArticleResult, PubMedService, SearchAuditRecord
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    create_tables(engine, EvidenceCache)
    with Session(engine) as session:
        yield session


def _identity():
    return request_identity("rare condition", "(exercise)", {"allow_widening": False}, year=2026)


def _empty(source="pubmed_live_empty"):
    return [], SearchAuditRecord("rare condition", "(exercise)", "q", source=source)


def test_an_answered_empty_search_is_remembered(db):
    write_exact(db, _identity(), *_empty())
    cached = read_exact(db, _identity())
    assert cached is not None, "NCBI's empty answer must not be re-asked on the next job"
    articles, audit = cached
    assert articles == [] and audit.source == "pubmed_exact_cache"


@pytest.mark.parametrize("source", ["pubmed_error", "pubmed_timeout", "invalid_input", "none"])
def test_a_failed_search_is_never_remembered_as_empty(db, source):
    write_exact(db, _identity(), *_empty(source))
    assert read_exact(db, _identity()) is None
    assert db.query(EvidenceCache).count() == 0


def test_a_remembered_empty_answer_expires_within_a_day(db):
    write_exact(db, _identity(), *_empty())
    row = db.query(EvidenceCache).one()
    row.refreshed_at = datetime.now(timezone.utc) - timedelta(hours=25)
    db.commit()
    assert read_exact(db, _identity()) is None, "new literature must be found within a day"


def _article(pmid="40000001"):
    return ArticleResult(pmid, "Title", [], "Journal", "2024",
                         f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", abstract="Passage")


def _question():
    return EvidenceQuery(
        condition="rare condition", domain="exercise", query_id="q1", intervention="exercise",
        status="REQUIRED", search_condition="rare condition", search_intervention="exercise",
    )


def _memory_cache():
    rows: dict[str, tuple] = {}

    async def lookup(identity):
        return rows.get(identity[0])

    async def store(identity, articles, audit):
        if articles or audit.source == "pubmed_live_empty":
            hit = SearchAuditRecord(audit.condition, audit.intervention, audit.full_query_string,
                                    source="pubmed_exact_cache")
            rows[identity[0]] = (list(articles), hit)

    return lookup, store


@pytest.mark.asyncio
async def test_a_second_job_does_not_re_ask_an_empty_question(monkeypatch):
    calls = []

    async def search(self, condition, intervention, **kwargs):
        calls.append(condition)
        return _empty()

    monkeypatch.setattr(PubMedService, "search", search)
    lookup, store = _memory_cache()
    for _ in range(2):  # two jobs, two retrievers
        job = PubMedEvidenceRetriever(exact_cache_lookup=lookup, exact_cache_store=store)
        assert await job.retrieve(_question()) == []
    forms_first_job = len(calls) // 1
    assert forms_first_job >= 1
    calls_after_first = len(calls)
    job = PubMedEvidenceRetriever(exact_cache_lookup=lookup, exact_cache_store=store)
    await job.retrieve(_question())
    assert len(calls) == calls_after_first, "a remembered empty answer is not a new NCBI search"


@pytest.mark.asyncio
async def test_two_jobs_missing_the_same_request_together_dispatch_it_once(monkeypatch):
    calls = []
    gate = asyncio.Event()

    async def search(self, condition, intervention, **kwargs):
        calls.append(condition)
        await gate.wait()
        return [_article()], SearchAuditRecord(condition, intervention, "q", source="pubmed_live")

    monkeypatch.setattr(PubMedService, "search", search)

    async def miss(identity):
        return None

    async def store(identity, articles, audit):
        return None

    first = PubMedEvidenceRetriever(exact_cache_lookup=miss, exact_cache_store=store)
    second = PubMedEvidenceRetriever(exact_cache_lookup=miss, exact_cache_store=store)
    a = asyncio.create_task(first.retrieve(_question()))
    b = asyncio.create_task(second.retrieve(_question()))
    for _ in range(20):
        await asyncio.sleep(0)
    gate.set()
    got_a, got_b = await asyncio.gather(a, b)
    assert [x.pmid for x in got_a] == [x.pmid for x in got_b] == ["40000001"]
    assert len(calls) == 1, f"{len(calls)} NCBI searches for one request asked by two jobs at once"
    physical = [
        row for job in (first, second) for row in job.query_audit
        if row.get("kind") == "pubmed_dispatch" and row.get("physical_request")
    ]
    assert len(physical) == 1, "exactly one job ledgers the physical request"
    shared = [row for row in second.query_audit + first.query_audit if row.get("kind") == "pubmed_dispatch_shared"]
    assert len(shared) == 1 and shared[0]["physical_request"] is False


@pytest.mark.asyncio
async def test_a_job_that_stops_waiting_does_not_cancel_the_other_jobs_search(monkeypatch):
    gate = asyncio.Event()
    calls = []

    async def search(self, condition, intervention, **kwargs):
        calls.append(condition)
        await gate.wait()
        return [_article()], SearchAuditRecord(condition, intervention, "q", source="pubmed_live")

    monkeypatch.setattr(PubMedService, "search", search)

    async def miss(identity):
        return None

    owner = PubMedEvidenceRetriever(exact_cache_lookup=miss)
    peer = PubMedEvidenceRetriever(exact_cache_lookup=miss)
    a = asyncio.create_task(owner.retrieve(_question()))
    for _ in range(10):
        await asyncio.sleep(0)
    b = asyncio.create_task(peer.retrieve(_question()))
    for _ in range(10):
        await asyncio.sleep(0)
    a.cancel()
    with pytest.raises(asyncio.CancelledError):
        await a
    gate.set()
    got = await b
    assert [x.pmid for x in got] == ["40000001"]
    assert len(calls) == 1
