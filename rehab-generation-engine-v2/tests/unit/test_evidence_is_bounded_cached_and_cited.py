"""A-CALL-4: evidence has a deadline and a cap, a live answer is written through
to the PHI-free cache under its key, only cited evidence reaches the verifier,
and the generation retriever makes no unledgered provider call."""

from __future__ import annotations

import asyncio
import contextlib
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
from tests.unit.retrieval_permission_fixture import retrieval_authority_store as _authority_store, reviewed_evidence
from tests.fixture_schema import create_tables

retrieval_authority_store = _authority_store


@pytest.fixture
def authority(retrieval_authority_store):
    with reviewed_evidence(retrieval_authority_store, er._articles_to_cache_results([_article()])) as value:
        yield value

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
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        passage="a real passage",
    )


def test_required_retrieval_past_its_deadline_is_a_disclosed_gap_not_a_stopped_job():
    # audit-7 §35 / F6: the window's end used to stop the job (TECHNICAL_FAILURE
    # evidence_source_unreachable) and discard every answered question. The
    # window still bounds the wait; what did not answer is a disclosed gap.
    class Slow(BenchEvidence):
        started = 0
        cancelled = 0

        async def retrieve(self, query):
            self.started += 1
            try:
                await asyncio.sleep(10)
                return []
            except asyncio.CancelledError:
                self.cancelled += 1
                raise

    evidence = Slow()
    outcome = asyncio.run(
        _pipeline(evidence, evidence_deadline_s=0.05).run(
            case_text=CASE, target_language="en", source_ids=["src-1"]
        )
    )
    assert outcome.segment_seconds["evidence_retrieval"] < 5
    assert evidence.cancelled == evidence.started > 0
    assert outcome.disposition == "PROCEED", outcome.failure
    assert outcome.artifact is not None
    late = [f for f in outcome.findings if f.get("kind") == "required_evidence_deadline_reached"]
    assert late and late[0]["outcome"] == "DOCTOR_ATTENTION"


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
    from app.models.evidence_cache import EvidenceCache

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(engine, [EvidenceCache.__table__])
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def test_the_cache_row_holds_the_key_not_the_question(cache_db, authority):
    from app.models.evidence_cache import EvidenceCache
    from app.services.cached_evidence_store import get_cached_evidence, store_evidence_rows

    condition, intervention = "p1t7 ischemic stroke metoprolol", "rehabilitation"
    results = er._articles_to_cache_results([_article()])
    store_evidence_rows(cache_db, condition, intervention, results, source="live", store_text=False)
    row = cache_db.query(EvidenceCache).one()
    assert row.condition == row.lookup_key
    assert row.intervention == ""
    assert [
        r["pmid"] for r in get_cached_evidence(cache_db, condition, intervention, permission_use=authority)["results"]
    ] == ["90000001"]


def test_the_production_write_files_the_key_not_the_question(cache_db, monkeypatch, authority):
    import app.db.database as database
    from app.models.evidence_cache import EvidenceCache

    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=cache_db.get_bind()))
    retriever = er.build_evidence_retriever(db=object(), write_through=True, permission_use=authority)
    asyncio.run(
        retriever._cache_store("p1t7 ischemic stroke metoprolol", "rehabilitation", [_article()])
    )
    row = cache_db.query(EvidenceCache).one()
    assert (row.condition, row.intervention, row.source) == (row.lookup_key, "", "live")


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
    """PubMed is its only external source. The guideline-vector tier it once
    accepted called the embeddings SDK outside the provider chain and the usage
    ledger; the retriever no longer accepts a second source at all."""
    retriever = er.build_evidence_retriever(db=object(), write_through=True)
    assert not hasattr(retriever, "_guideline_fallback")
    with pytest.raises(TypeError):
        er.PubMedEvidenceRetriever(guideline_fallback=lambda text: [])
    assert retriever._cache_store is not None
    # The merge gate: only the worker, with the candidate on, asks for writes.
    assert er.build_evidence_retriever(db=object())._cache_store is None

@pytest.mark.parametrize('delay,expected', [(0.01, 'PROCEED'), (0.07, 'LATE')])
def test_queued_retrieval_batches_share_one_bounded_window(delay, expected):
    class SlowButHealthy(BenchEvidence):
        async def retrieve(self, query):
            await asyncio.sleep(delay)
            return await super().retrieve(query)

    pipeline = _pipeline(SlowButHealthy(), evidence_deadline_s=0.1)
    pipeline._RETRIEVAL_CONCURRENCY = 1
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1"]))
    late = [f for f in outcome.findings if "deadline_reached" in str(f.get("kind"))]
    if expected == 'PROCEED':
        assert outcome.disposition == 'PROCEED'
        assert outcome.evidence_retrievals >= 2
        assert not late
    else:
        # The queued second batch shares the first one's window: it does not
        # finish, it is disclosed, and the first batch's sources are kept.
        assert outcome.disposition == 'PROCEED', outcome.failure
        assert late
        assert outcome.evidence_pack_size > 0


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

