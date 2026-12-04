"""Exact-request reuse observed across synthetic Parkinson cases (2026-09-24)."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.evidence_cache import EvidenceCache
from app.services.exact_pubmed_cache import request_identity, read_exact, write_exact
from app.services.rehab.pubmed_service import ArticleResult, SearchAuditRecord
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    create_tables(engine, EvidenceCache)
    with Session(engine) as session:
        yield session


def identity(**kwargs):
    return request_identity("Parkinson disease", "(balance training)", kwargs, year=2026)


def result():
    return [
        ArticleResult(
            "36602886",
            "Balance training",
            [],
            "Journal",
            "2023",
            "https://pubmed.ncbi.nlm.nih.gov/36602886/",
            abstract="Passage",
        )
    ], SearchAuditRecord(
        "Parkinson disease",
        "(balance training)",
        "query",
        source="pubmed_live",
        pmids_final=["36602886"],
        search_duration_ms=5561.1,
    )


def test_captured_broad_request_reuses_across_distinct_question_keys(db):
    # Legacy keys differ although the effective broad request is identical.
    legacy_keys = {"2b5c207cd86247e76829ab99d0236461", "117d485048426fd344694654eb3ee9af"}
    assert len(legacy_keys) == 2
    req = identity(max_results=10, restrict_to_rehab=False, allow_widening=False)
    write_exact(db, req, *result())
    cached = read_exact(db, req)
    assert cached[0][0].pmid == "36602886"
    assert cached[1].source == "pubmed_exact_cache"
    assert cached[1].search_duration_ms == 0
    assert "humans[MeSH] AND 2016:2026[dp]" in cached[1].full_query_string
    assert db.query(EvidenceCache).count() == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_results": 11},
        {"apply_decay": False},
        {"apply_suppression": False},
        {"apply_retraction_filter": False},
        {"date_window_years": 5},
        {"allow_widening": False},
        {"restrict_to_rehab": False},
    ],
)
def test_every_effective_parameter_separates_cache(kwargs):
    assert identity(**kwargs)[0] != identity()[0]


def test_defaults_exact_order_year_and_unknown_inputs():
    assert identity() == identity(max_results=10, apply_decay=True)
    assert (
        identity()[0]
        != request_identity("disease Parkinson", "(balance training)", {}, year=2026)[0]
    )
    assert (
        identity()[0]
        != request_identity("Parkinson disease", "(balance training)", {}, year=2027)[0]
    )
    assert request_identity("x", "y", {"unknown_future_option": True}) is None


def test_the_retired_mesh_parameter_keeps_every_stored_identity():
    """E2-3 deleted the ICD-10 -> MeSH parameter; stored rows keep their keys."""
    import hashlib
    import json

    from app.services.exact_pubmed_cache import DEFAULTS, SERVICE_VERSION

    kwargs = {"max_results": 10, "restrict_to_rehab": False, "allow_widening": False}
    before = {
        "namespace": "exact_pubmed_v1", "service_version": SERVICE_VERSION, "year": 2026,
        "condition": "knee arthroplasty", "intervention": "(exercise)",
        # The retriever used to pass icd10_code=None explicitly.
        # B2B: publication_scope joined DEFAULTS later; its default stays out
        # of the identity, so this stored key is the one rows were written under.
        "parameters": {**{k: v for k, v in DEFAULTS.items() if k != "publication_scope"},
                       "icd10_code": None, **kwargs},
    }
    encoded = json.dumps(before, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert request_identity("knee arthroplasty", "(exercise)", kwargs, year=2026)[0] == (
        hashlib.sha256(encoded.encode()).hexdigest()
    )
    assert request_identity("x", "y", {"icd10_code": "G20"}) is None
    # A lifted publication scope is a different exact request (SPEC-SOURCES).
    lifted = request_identity("knee arthroplasty", "(exercise)",
                              {**kwargs, "publication_scope": "all_publication_types"}, year=2026)[0]
    assert lifted != request_identity("knee arthroplasty", "(exercise)", kwargs, year=2026)[0]


def test_service_defaults_and_version_remain_part_of_contract(monkeypatch):
    import inspect
    from app.services import exact_pubmed_cache as cache
    from app.services.rehab.pubmed_service import PubMedService

    parameters = inspect.signature(PubMedService.search).parameters
    assert {
        k: p.default
        for k, p in parameters.items()
        if k not in {"self", "condition", "intervention"}
    } == cache.DEFAULTS
    previous = identity()[0]
    monkeypatch.setattr(cache, "SERVICE_VERSION", "future-version")
    assert identity()[0] != previous
    assert (
        identity()[0]
        != request_identity(
            "Parkinson disease", "(balance training) AND (older adults)", {}, year=2026
        )[0]
    )


def test_service_widening_is_reconstructed_before_reader_relaxation(db):
    req = identity(restrict_to_rehab=False)
    articles, audit = result()
    audit.widening_applied = True
    audit.widening_reason = "No results in 10yr window, widened to 15yr"
    write_exact(db, req, articles, audit)
    replay = read_exact(db, req)[1]
    assert replay.full_query_string == (
        "(Parkinson disease) AND ((balance training)) AND humans[MeSH] AND 2011:2026[dp]"
    )
    assert replay.widening_reason == audit.widening_reason


@pytest.mark.asyncio
async def test_database_context_is_never_reused_and_cache_errors_are_recorded_misses():
    from app.features.plan_generation.infrastructure.evidence_retriever import (
        PubMedEvidenceRetriever,
    )

    calls = []
    lookups = []

    class Service:
        db = object()

        async def search(self, *args, **kwargs):
            calls.append(1)
            return result()

    async def failed_lookup(req):
        lookups.append(req)
        raise RuntimeError("cache unavailable")

    service = Service()
    job = PubMedEvidenceRetriever(exact_cache_lookup=failed_lookup)
    await job._shared_pubmed_search(service, "Parkinson disease", "(balance training)")
    assert not lookups  # DB-context results must never be replayed from shared cache.
    service.db = None
    job = PubMedEvidenceRetriever(exact_cache_lookup=failed_lookup)
    # An unreadable cache is a recorded miss and the source answers (C5-3).
    articles, _, _ = await job._shared_pubmed_search(service, "Parkinson disease", "(balance training)")
    assert [a.pmid for a in articles] == ["36602886"]
    assert len(lookups) == 1
    assert len(calls) == 2
    assert any(
        x.get("kind") == "pubmed_exact_cache" and x["outcome"] == "error" for x in job.query_audit
    )


def test_stale_inactive_empty_and_failure_are_misses(db):
    req = identity()
    articles, audit = result()
    write_exact(db, req, [], audit)
    audit.source = "pubmed_error"
    write_exact(db, req, articles, audit)
    assert db.query(EvidenceCache).count() == 0
    audit.source = "pubmed_live"
    write_exact(db, req, articles, audit)
    row = db.query(EvidenceCache).one()
    row.refreshed_at = datetime.now(timezone.utc) - timedelta(days=31)
    db.commit()
    assert read_exact(db, req) is None
    row.refreshed_at = datetime.now(timezone.utc)
    row.is_active = False
    db.commit()
    assert read_exact(db, req) is None


def test_independent_copies_and_no_question_text_persistence(db):
    req = identity()
    write_exact(db, req, *result())
    first = read_exact(db, req)
    first[0][0].suppressed = True
    first[1].widening_reason = "reader-specific"
    first[0][0].authors.append("reader-only")
    first[1].pmids_final.append("reader-only")
    second = read_exact(db, req)
    assert not second[0][0].suppressed
    assert second[1].widening_reason == ""
    assert second[0][0].authors == []
    assert second[1].pmids_final == ["36602886"]
    row = db.query(EvidenceCache).one()
    assert row.condition == "exact_pubmed_v1"
    assert row.query_string is None
    assert "Parkinson" not in str(row.filters_applied)


@pytest.mark.asyncio
async def test_second_job_reuses_exact_request_without_physical_dispatch(db):
    from app.features.plan_generation.infrastructure.evidence_retriever import (
        PubMedEvidenceRetriever,
    )

    class Service:
        db = None
        calls = 0

        async def search(self, *args, **kwargs):
            self.calls += 1
            return result()

    service = Service()

    async def lookup(req):
        return read_exact(db, req)

    async def store(req, articles, audit):
        write_exact(db, req, articles, audit)

    for _ in range(2):
        job = PubMedEvidenceRetriever()
        job._exact_cache_lookup = lookup
        job._exact_cache_store = store
        await job._shared_pubmed_search(service, "Parkinson disease", "(balance training)")
    assert service.calls == 1, "second job must use the first job's identical durable answer"
    assert not [x for x in job.query_audit if x.get("kind") == "pubmed_dispatch"]
    assert any(
        x.get("kind") == "pubmed_exact_cache"
        and x["outcome"] == "hit"
        and x["physical_request"] is False
        for x in job.query_audit
    )
