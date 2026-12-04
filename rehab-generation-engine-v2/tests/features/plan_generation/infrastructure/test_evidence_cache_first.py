"""Claim 4 fix — local evidence cache is the FIRST source in the retriever.

A cache hit returns immediately without touching live NCBI; a measured miss
falls through to PubMed then guideline. Cache failures stop external dispatch. The DB-backed
test proves build_evidence_retriever(db) serves a seeded cache row with zero
network.
"""

from __future__ import annotations

import asyncio
import os

import pytest
from tests.unit.retrieval_permission_fixture import retrieval_authority_store as _authority_store, reviewed_evidence

retrieval_authority_store = _authority_store

# Set per test; lets the PubMed doubles assert that rehab scoping tracks the
# evidence domain (RC-11) instead of being hardcoded True.
_last_query_domain = {"domain": "exercise"}

from app.features.plan_generation.application.ports import (
    EvidenceArticle,
    EvidenceQuery,
)
from app.features.plan_generation.infrastructure.evidence_retriever import (
    PubMedEvidenceRetriever,
    _cache_results_to_articles,
    build_evidence_retriever,
)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _cache_article(pmid: str) -> EvidenceArticle:
    return EvidenceArticle(
        pmid=pmid,
        title="t",
        journal="j",
        year="2024",
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        source="evidence_cache",
    )


class _PubMedSpy:
    def __init__(self):
        self.called = False

    async def __call__(self, query, intervention):
        self.called = True
        return [
            EvidenceArticle(
                pmid="PUBMED1",
                title="t",
                journal="j",
                year="2024",
                url="https://pubmed.ncbi.nlm.nih.gov/PUBMED1/",
                source="pubmed",
            )
        ]


# ── cache HIT short-circuits PubMed ─────────────────────────────────────────
def test_cache_hit_short_circuits_pubmed():
    async def cache_lookup(condition, intervention):
        return [_cache_article("CACHE1")]

    r = PubMedEvidenceRetriever(cache_lookup=cache_lookup)
    spy = _PubMedSpy()
    r._search_pubmed = spy  # type: ignore[assignment]

    out = _run(r.retrieve(EvidenceQuery(condition="stroke", domain="exercise")))
    assert [a.pmid for a in out] == ["CACHE1"]
    assert out[0].source == "evidence_cache"
    assert spy.called is False, "a cache hit must not call live PubMed/NCBI"


# ── cache MISS falls through to PubMed ──────────────────────────────────────
def test_cache_miss_falls_through_to_pubmed():
    async def cache_lookup(condition, intervention):
        return []

    r = PubMedEvidenceRetriever(cache_lookup=cache_lookup)
    spy = _PubMedSpy()
    r._search_pubmed = spy  # type: ignore[assignment]

    out = _run(r.retrieve(EvidenceQuery(condition="stroke", domain="exercise")))
    assert spy.called is True
    assert [a.pmid for a in out] == ["PUBMED1"]


# ── cache ERROR is technical failure, never evidence insufficiency ───────────────────────
def test_cache_error_is_a_recorded_miss_and_pubmed_answers():
    """C5-3: an unreadable cache used to stop the job after paid Call 1 while
    PubMed (free) was reachable. It is now recorded and the source is asked."""
    async def cache_lookup(condition, intervention):
        raise RuntimeError("cache exploded")

    r = PubMedEvidenceRetriever(cache_lookup=cache_lookup)
    spy = _PubMedSpy()
    r._search_pubmed = spy  # type: ignore[assignment]

    out = _run(r.retrieve(EvidenceQuery(condition="stroke", domain="exercise")))
    assert spy.called is True
    assert [a.pmid for a in out] == ["PUBMED1"]
    assert any(row.get("kind") == "cache_lookup" and row.get("outcome") == "technical_failure"
               for row in r.query_audit)


# ── no cache wired → behaves exactly as before (PubMed first) ───────────────
def test_no_cache_wired_goes_straight_to_pubmed():
    r = PubMedEvidenceRetriever()  # no cache_lookup
    spy = _PubMedSpy()
    r._search_pubmed = spy  # type: ignore[assignment]
    out = _run(r.retrieve(EvidenceQuery(condition="stroke", domain="exercise")))
    assert spy.called is True
    assert [a.pmid for a in out] == ["PUBMED1"]


# ── cache row → EvidenceArticle mapping (filter + integrity) ────────────────
def test_cache_results_mapping_filters_and_tags_source():
    results = [
        {
            "pmid": "GOOD",
            "url": "https://pubmed.ncbi.nlm.nih.gov/GOOD/",
            "title": "x",
            "journal": "j",
            "year": "2023",
            "abstract": "Progressive rehabilitation improved functional outcomes.",
            "is_meta_analysis": True,
        },
        {"pmid": "EXCLUDED", "url": "https://x/", "decay_status": "excluded"},  # dropped
        {"pmid": "", "url": "https://x/"},  # no pmid -> dropped
        {"pmid": "NOURL", "url": ""},  # no url -> dropped
        "not-a-dict",  # ignored
    ]
    arts = _cache_results_to_articles(results)
    assert [a.pmid for a in arts] == ["GOOD"]
    assert arts[0].source == "evidence_cache"
    assert arts[0].is_meta_analysis is True
    assert arts[0].url == "https://pubmed.ncbi.nlm.nih.gov/GOOD/"
    assert arts[0].passage.startswith("Progressive rehabilitation")


# ── DB-backed: build_evidence_retriever(db) serves a seeded cache row ────────
@pytest.mark.integration
# The cache answers the SEARCH; a cached article's retraction status is still read
# from PubMed for this job (a cached status is never certified current). Offline
# that one read is refused, and the article says so: check_unavailable.
@pytest.mark.expects_refused_connection
@pytest.mark.skipif(
    "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
    reason="evidence-cache DB test requires Postgres; set TEST_DATABASE_URL",
)
def test_build_retriever_serves_cache_row_without_network(retrieval_authority_store):
    from app.db.database import SessionLocal
    from app.models.evidence_cache import EvidenceCache
    from app.services.cached_evidence_store import _l1_cache, _make_lookup_key

    from app.features.plan_generation.infrastructure.evidence_retriever import _source0_identity

    condition = "acl reconstruction rehab probe"
    # The row is filed under the identity the retriever asks for. The domain is a
    # label, never a search word (c3f0163), so this question carries no
    # "rehabilitation" intervention; this PostgreSQL-only test still seeded that
    # key and had never run on PostgreSQL until 2026-10-05.
    _, intervention = _source0_identity(EvidenceQuery(condition=condition, domain="exercise"))
    key = _make_lookup_key(condition, intervention)
    _l1_cache.pop(key, None)

    db = SessionLocal()
    record = {
        "pmid": "90000001", "url": "https://pubmed.ncbi.nlm.nih.gov/90000001/",
        "title": "Synthetic ACL reconstruction rehabilitation evidence", "journal": "J", "year": "2024",
        "abstract": "The synthetic rehabilitation intervention improved functional recovery.",
        "is_systematic_review": True,
    }
    try:
        db.query(EvidenceCache).filter(EvidenceCache.lookup_key == key).delete()
        db.add(
            EvidenceCache(
                condition=condition,
                intervention=intervention,
                lookup_key=key,
                results_json=[record],
                result_count=1,
                source="pubmed",
                is_active=True,
            )
        )
        db.commit()

        from tests.unit.test_retrieval_permission_consumers import grant_identity
        from app.features.plan_generation.infrastructure.retrieval_permissions import PUBMED_CURRENT_TYPES
        grant_identity(*retrieval_authority_store, PUBMED_CURRENT_TYPES)
        with reviewed_evidence(retrieval_authority_store, [record]) as authority:
            retriever = build_evidence_retriever(db, permission_use=authority)
            out = _run(retriever.retrieve(EvidenceQuery(condition=condition, domain="exercise")))
        assert [a.pmid for a in out] == ["90000001"]
        assert out[0].source == "evidence_cache"
        assert out[0].is_systematic_review is True
        assert out[0].retraction_status == "check_unavailable"
    finally:
        db.query(EvidenceCache).filter(EvidenceCache.lookup_key == key).delete()
        db.commit()
        _l1_cache.pop(key, None)
        db.close()


# ── PubMed OUTAGE must fail closed, not masquerade as "no evidence" ──────────
# Regression for a silent dropped-evidence root: PubMedService.search never
# raises — on a network outage/timeout/parse error it returns ([], audit) with
# audit.source marking the failure. _search_pubmed used to discard that audit,
# so an outage returned an empty list indistinguishable from "reached NCBI,
# found nothing" (pubmed_live_empty), and the retriever's fail-closed decision
# never fired. It must now re-raise on a failure source.


class _Audit:
    def __init__(self, source):
        self.source = source


def test_pubmed_outage_audit_fails_closed(monkeypatch):
    import app.services.rehab.pubmed_service as pm

    async def _fake_search(
        self, condition, intervention, max_results=10, icd10_code=None,
        restrict_to_rehab=True, **_kwargs,
    ):
        # Mirrors PubMedService.search, which has always accepted
        # restrict_to_rehab. The double had drifted from the real
        # signature, so it raised TypeError the moment the caller began
        # scoping rehab per domain (RC-11) - a stale double reporting a
        # transport failure, not a real regression.
        # No question is searched under a server-added rehabilitation
        # clause, whatever its domain label (HX keyword maps).
        assert restrict_to_rehab is False
        return [], _Audit("pubmed_error")

    monkeypatch.setattr(pm.PubMedService, "search", _fake_search)

    # No cache tier, no guideline fallback: an outage is the only source. It is
    # never an empty literature answer. Since the owner's rule (2026-10-09:
    # one unreadable source is one explicit gap, not a stopped plan) it is
    # recorded as a FAILED retrieval and an explicit source_unavailable gap of
    # this question, which the doctor sees - fail closed without stopping.
    from app.features.plan_generation.application.evidence_gaps import SOURCE_GAP_AUDIT, SOURCE_UNAVAILABLE

    r = PubMedEvidenceRetriever()
    assert _run(r.retrieve(EvidenceQuery(condition="stroke", domain="exercise", query_id="Q1"))) == []
    summary = [row for row in r.query_audit if row.get("kind") == "retrieval_summary"]
    assert summary and summary[-1]["outcome"] == "failed"
    assert all(row.get("outcome") != "empty" for row in summary)
    gap = r.query_audit[-1]
    assert gap["kind"] == SOURCE_GAP_AUDIT and gap["reason"] == SOURCE_UNAVAILABLE and gap["query_id"] == "Q1"


def test_pubmed_genuine_empty_is_not_a_failure(monkeypatch):
    import app.services.rehab.pubmed_service as pm

    async def _fake_search(
        self, condition, intervention, max_results=10, icd10_code=None,
        restrict_to_rehab=True, **_kwargs,
    ):
        # Mirrors PubMedService.search, which has always accepted
        # restrict_to_rehab. The double had drifted from the real
        # signature, so it raised TypeError the moment the caller began
        # scoping rehab per domain (RC-11) - a stale double reporting a
        # transport failure, not a real regression.
        # No question is searched under a server-added rehabilitation
        # clause, whatever its domain label (HX keyword maps).
        assert restrict_to_rehab is False
        # Reached NCBI, simply nothing matched — a real answer, not a failure.
        return [], _Audit("pubmed_live_empty")

    monkeypatch.setattr(pm.PubMedService, "search", _fake_search)

    r = PubMedEvidenceRetriever()
    out = _run(r.retrieve(EvidenceQuery(condition="stroke", domain="exercise")))
    assert out == []  # genuine "no evidence found", distinct from an outage


# ── Cache staleness gate ────────────────────────────────────────────────────
# A stalled weekly ingest must not serve cached evidence as current forever.
def test_cache_freshness_gate():
    from datetime import datetime, timezone, timedelta
    from app.services.cached_evidence_store import _cache_row_is_fresh

    now = datetime.now(timezone.utc)
    assert _cache_row_is_fresh(now - timedelta(days=5), 30) is True  # recent
    assert _cache_row_is_fresh(now - timedelta(days=45), 30) is False  # over TTL
    assert _cache_row_is_fresh(None, 30) is False  # unknown age fails closed
    assert _cache_row_is_fresh(now - timedelta(days=5), 0) is False  # invalid policy fails closed
    assert _cache_row_is_fresh("not-a-date", 30) is False
    assert _cache_row_is_fresh(object(), 30) is False
    # naive datetime is treated as UTC
    assert _cache_row_is_fresh((now - timedelta(days=45)).replace(tzinfo=None), 30) is False
    # ISO string form (as stored in the L1 dict) parses and is gated too
    assert _cache_row_is_fresh(str(now - timedelta(days=45)), 30) is False
