"""A-CALL-4: evidence has a deadline and a cap, a live answer is written through
to the PHI-free cache under its key, only cited evidence reaches the verifier,
and the generation retriever makes no unledgered provider call."""

from __future__ import annotations

import asyncio
import contextlib
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.application.candidate_pipeline import (
    CandidatePipeline,
    build_candidate_pipeline,
    cap_evidence_queries,
)
from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.infrastructure import evidence_retriever as er
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = "Adult after knee surgery. Walking with a frame and clinically stable."


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _pipeline(evidence, **kwargs):
    return CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)),
        evidence_retriever=evidence,
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
        **kwargs,
    )


def _article(pmid="90000001"):
    return EvidenceArticle(
        pmid=pmid,
        title="t",
        journal="j",
        year="2024",
        url="https://pubmed.ncbi.nlm.nih.gov/",
        passage="a real passage",
    )


def test_required_retrieval_past_its_deadline_is_a_technical_retryable_failure():
    class Slow(BenchEvidence):
        async def retrieve(self, query):
            await asyncio.sleep(10)
            return []

    started = time.monotonic()
    outcome = asyncio.run(
        _pipeline(Slow(), evidence_deadline_s=0.05).run(
            case_text=CASE, target_language="en", source_ids=["src-1"]
        )
    )
    assert time.monotonic() - started < 5
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "evidence_source_unreachable"
    assert outcome.technical_failure["code"] == "EVIDENCE_SOURCE_UNREACHABLE"
    # Recorded as a deadline, not as a source outage: P1-T14 counts these.
    assert outcome.findings[-1]["detail"] == "Evidence retrieval exceeded its 0.05 s deadline."


def test_a_sources_own_timeout_is_not_reported_as_the_deadline():
    class TimesOut(BenchEvidence):
        async def retrieve(self, query):
            raise TimeoutError

    with pytest.raises(TimeoutError):
        asyncio.run(
            _pipeline(TimesOut()).run(case_text=CASE, target_language="en", source_ids=["src-1"])
        )


def test_distinct_searches_are_capped_with_required_first_and_order_kept():
    supplementary = {"query_id": "s", "status": "SUPPLEMENTARY", "condition": "copd"}
    first = {"query_id": "r1", "status": "REQUIRED", "condition": "stroke"}
    same_search = {
        "query_id": "r2",
        "status": "REQUIRED",
        "condition": "stroke",
        "domain": "safety",
    }
    third = {"query_id": "r3", "status": "REQUIRED", "condition": "diabetes"}
    kept, dropped = cap_evidence_queries([supplementary, first, same_search, third], 2)
    assert [q["query_id"] for q in kept] == ["r1", "r2", "r3"]
    assert [q["query_id"] for q in dropped] == ["s"]


def test_a_capped_search_is_not_run_and_is_disclosed():
    evidence = BenchEvidence()
    outcome = asyncio.run(
        _pipeline(evidence, max_evidence_queries=1).run(
            case_text=CASE, target_language="en", source_ids=["src-1"]
        )
    )
    assert len(evidence.retrievals) == 1
    capped = [f for f in outcome.findings if f.get("kind") == "evidence_queries_capped"]
    assert capped and capped[0]["paths"] == ["q-drug"]
    assert capped[0]["required_dropped"] == 0  # q-drug is SUPPLEMENTARY


def test_a_successful_search_is_written_through_and_a_failed_one_is_not(monkeypatch):
    stored = []

    async def store(condition, intervention, articles):
        stored.append((condition, intervention, [a.pmid for a in articles]))

    async def found(self, query, intervention):
        return [_article()]

    async def down(self, query, intervention):
        raise RuntimeError("NCBI unreachable")

    query = EvidenceQuery(condition="ischemic stroke", intervention="gait training", query_id="q1")
    monkeypatch.setattr(er.PubMedEvidenceRetriever, "_search_pubmed", found)
    asyncio.run(er.PubMedEvidenceRetriever(cache_store=store).retrieve(query))
    assert len(stored) == 1 and stored[0][2] == ["90000001"]

    monkeypatch.setattr(er.PubMedEvidenceRetriever, "_search_pubmed", down)
    with contextlib.suppress(Exception):
        asyncio.run(er.PubMedEvidenceRetriever(cache_store=store).retrieve(query))
    assert len(stored) == 1


def test_a_slow_cache_write_does_not_fail_a_run_whose_searches_succeeded(monkeypatch):
    """A starved pool holds a write up to 30 s; the write gives up, the run proceeds."""

    async def found(self, query, intervention):
        return [_article()]

    async def slow(condition, intervention, articles):
        await asyncio.sleep(3)

    monkeypatch.setattr(er.PubMedEvidenceRetriever, "_search_pubmed", found)
    monkeypatch.setattr(er, "_WRITE_THROUGH_TIMEOUT_S", 0.05)
    outcome = asyncio.run(
        _pipeline(er.PubMedEvidenceRetriever(cache_store=slow), evidence_deadline_s=0.5).run(
            case_text=CASE, target_language="en", source_ids=["src-1"]
        )
    )
    assert outcome.disposition == "PROCEED"


@pytest.fixture
def cache_db():
    import app.models  # noqa: F401
    from app.db.database import Base
    from app.models.evidence_cache import EvidenceCache

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine, tables=[EvidenceCache.__table__])
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def test_the_cache_row_holds_the_key_not_the_question(cache_db):
    from app.models.evidence_cache import EvidenceCache
    from app.services.cached_evidence_store import get_cached_evidence, store_evidence_rows

    condition, intervention = "p1t7 ischemic stroke metoprolol", "rehabilitation"
    results = er._articles_to_cache_results([_article()])
    store_evidence_rows(cache_db, condition, intervention, results, source="live", store_text=False)
    row = cache_db.query(EvidenceCache).one()
    assert row.condition == row.lookup_key
    assert row.intervention == ""
    assert [
        r["pmid"] for r in get_cached_evidence(cache_db, condition, intervention)["results"]
    ] == ["90000001"]


def test_the_production_write_files_the_key_not_the_question(cache_db, monkeypatch):
    import app.db.database as database
    from app.models.evidence_cache import EvidenceCache

    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=cache_db.get_bind()))
    retriever = er.build_evidence_retriever(db=object(), write_through=True)
    asyncio.run(
        retriever._cache_store("p1t7 ischemic stroke metoprolol", "rehabilitation", [_article()])
    )
    row = cache_db.query(EvidenceCache).one()
    assert (row.condition, row.intervention, row.source) == (row.lookup_key, "", "live")


def test_the_seeder_never_searches_pubmed_for_a_live_rows_key(cache_db):
    from app.services.cached_evidence_store import store_evidence_rows
    from ops.seed_local_evidence_cache import pairs_from_cache

    results = er._articles_to_cache_results([_article()])
    store_evidence_rows(cache_db, "knee arthroplasty", "rehabilitation", results)
    store_evidence_rows(
        cache_db, "p1t7 case text", "rehabilitation", results, source="live", store_text=False
    )
    assert {condition for condition, _, _ in pairs_from_cache(cache_db)} == {"knee arthroplasty"}


def test_only_cited_evidence_reaches_the_verifier():
    pipeline = CandidatePipeline(
        llm=None,
        evidence_retriever=None,
        exercise_repo=None,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
    )
    pack = [_article(f"9000000{index}") for index in range(3)]
    kept, withheld = pipeline._verifier_evidence(pack, {"90000001"})
    assert [row["pmid"] for row in kept] == ["90000001"] and withheld == 2
    assert pipeline._verifier_evidence(pack, set()) == ([], 3)
    # Nor the second fallback: citing only sources outside the pack sends nothing.
    assert pipeline._verifier_evidence(pack, {"99999999"}) == ([], 3)


def test_the_factory_takes_the_evidence_bounds_from_settings():
    settings = SimpleNamespace(
        PLAN_V3_EVIDENCE_DEADLINE_SECONDS=7,
        PLAN_V3_MAX_EVIDENCE_QUERIES=3,
    )
    pipeline = build_candidate_pipeline(
        llm=None,
        evidence_retriever=None,
        exercise_repo=None,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        settings=settings,
    )
    assert (pipeline._evidence_deadline_s, pipeline._max_evidence_queries) == (7.0, 3)


def test_the_generation_retriever_makes_no_embedding_call():
    retriever = er.build_evidence_retriever(db=object(), write_through=True)
    assert retriever._guideline_fallback is None
    assert retriever._cache_store is not None
    # The merge gate: only the worker, with the candidate on, asks for writes.
    assert er.build_evidence_retriever(db=object())._cache_store is None

@pytest.mark.parametrize('delay,expected', [(0.01, 'PROCEED'), (0.07, 'TECHNICAL_FAILURE')])
def test_queued_retrieval_batches_share_one_bounded_window(delay, expected):
    class SlowButHealthy(BenchEvidence):
        async def retrieve(self, query):
            await asyncio.sleep(delay)
            return await super().retrieve(query)

    pipeline = _pipeline(SlowButHealthy(), evidence_deadline_s=0.1)
    pipeline._RETRIEVAL_CONCURRENCY = 1
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1"]))
    assert outcome.disposition == expected
    if expected == 'PROCEED':
        assert outcome.evidence_retrievals >= 2
    else:
        assert outcome.failure == 'evidence_source_unreachable'
        assert outcome.artifact is None
        assert len(outcome.logical_stages) == 1  # No author/verifier bought after expiry.


def test_source_outage_retry_preserves_completed_evidence_and_assessment():
    from app.features.plan_generation.infrastructure.candidate_checkpoint import reset_for_retry

    entries = {
        "llm:assess_patient_context:hash": {"state": "complete", "value": "assessment"},
        "evidence:finished-query": {"articles": [{"pmid": "1"}]},
    }
    restored, resets, start = reset_for_retry(
        {"entries": entries}, error_code="EVIDENCE_SOURCE_UNREACHABLE", progress_step="retrieve_evidence"
    )
    assert restored["entries"] == entries
    assert resets == []
    assert start is None
