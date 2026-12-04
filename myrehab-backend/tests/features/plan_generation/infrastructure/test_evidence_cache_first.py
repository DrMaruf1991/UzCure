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

# Set per test; lets the PubMed doubles assert that rehab scoping tracks the
# evidence domain (RC-11) instead of being hardcoded True.
_last_query_domain = {"domain": "exercise"}

from app.features.plan_generation.application.ports import (
    EvidenceArticle,
    EvidenceQuery,
)
from app.features.plan_generation.infrastructure.evidence_retriever import (
    EvidenceUnavailable,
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
def test_cache_error_does_not_authorize_pubmed():
    async def cache_lookup(condition, intervention):
        raise RuntimeError("cache exploded")

    r = PubMedEvidenceRetriever(cache_lookup=cache_lookup)
    spy = _PubMedSpy()
    r._search_pubmed = spy  # type: ignore[assignment]

    with pytest.raises(EvidenceUnavailable):
        _run(r.retrieve(EvidenceQuery(condition="stroke", domain="exercise")))
    assert spy.called is False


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
@pytest.mark.skipif(
    "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
    reason="evidence-cache DB test requires Postgres; set TEST_DATABASE_URL",
)
def test_build_retriever_serves_cache_row_without_network():
    from app.db.database import SessionLocal
    from app.models.evidence_cache import EvidenceCache
    from app.services.cached_evidence_store import _l1_cache, _make_lookup_key

    condition = "acl reconstruction rehab probe"
    intervention = "rehabilitation"  # exercise domain -> "rehabilitation"
    key = _make_lookup_key(condition, intervention)
    _l1_cache.pop(key, None)

    db = SessionLocal()
    try:
        db.query(EvidenceCache).filter(EvidenceCache.lookup_key == key).delete()
        db.add(
            EvidenceCache(
                condition=condition,
                intervention=intervention,
                lookup_key=key,
                results_json=[
                    {
                        "pmid": "CACHED_DB_1",
                        "url": "https://pubmed.ncbi.nlm.nih.gov/CACHED_DB_1/",
                        "title": "ACL reconstruction rehabilitation evidence",
                        "journal": "J",
                        "year": "2024",
                        "abstract": "The rehabilitation intervention improved functional recovery.",
                        "is_systematic_review": True,
                    },
                ],
                result_count=1,
                source="pubmed",
                is_active=True,
            )
        )
        db.commit()

        retriever = build_evidence_retriever(db)
        out = _run(retriever.retrieve(EvidenceQuery(condition=condition, domain="exercise")))
        assert [a.pmid for a in out] == ["CACHED_DB_1"]
        assert out[0].source == "evidence_cache"
        assert out[0].is_systematic_review is True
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
        restrict_to_rehab=True,
    ):
        # Mirrors PubMedService.search, which has always accepted
        # restrict_to_rehab. The double had drifted from the real
        # signature, so it raised TypeError the moment the caller began
        # scoping rehab per domain (RC-11) - a stale double reporting a
        # transport failure, not a real regression.
        assert restrict_to_rehab is (
            _last_query_domain["domain"] == "exercise"
        ), "rehab scoping must follow the evidence domain"
        return [], _Audit("pubmed_error")

    monkeypatch.setattr(pm.PubMedService, "search", _fake_search)

    # No cache tier, no guideline fallback → an outage is the only source and
    # must surface as EvidenceUnavailable (fail closed), never as [].
    r = PubMedEvidenceRetriever()
    with pytest.raises(EvidenceUnavailable):
        _run(r.retrieve(EvidenceQuery(condition="stroke", domain="exercise")))


def test_pubmed_genuine_empty_is_not_a_failure(monkeypatch):
    import app.services.rehab.pubmed_service as pm

    async def _fake_search(
        self, condition, intervention, max_results=10, icd10_code=None,
        restrict_to_rehab=True,
    ):
        # Mirrors PubMedService.search, which has always accepted
        # restrict_to_rehab. The double had drifted from the real
        # signature, so it raised TypeError the moment the caller began
        # scoping rehab per domain (RC-11) - a stale double reporting a
        # transport failure, not a real regression.
        assert restrict_to_rehab is (
            _last_query_domain["domain"] == "exercise"
        ), "rehab scoping must follow the evidence domain"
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
