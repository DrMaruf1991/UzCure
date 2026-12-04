"""T / ledger completeness: the 24-hour cost alert counts every paid ledger.

LIVE preview (2026-10-08, read-only): the engine records each paid embedding
request in its own write-ahead ledger, `retrieval_embedding_calls` (20 calls
in the rolling window). The engine keeps it apart from `plan_generation_calls`
on purpose, so embeddings never take a generation's physical-call slot. No
`llm_usage_logs` copy is written. `_aggregate_24h_cost` read only
`plan_generation_calls` and unlinked `llm_usage_logs` rows, so a paid
embedding request reached no total and no alert.

Invariant: every recorded paid request is counted exactly once, under a named
source. A ledger the alert cannot read is reported as unavailable, never as $0.
"""

from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.llm_usage_log import LLMUsageLog
from app.models.plan_generation_call import PlanGenerationCall
from app.models.retrieval_embedding_call import RetrievalEmbeddingCall
from app.services.cost_alert_job import _aggregate_24h_cost
from tests.fixture_schema import create_tables


def _db(with_embedding_ledger: bool):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    tables = [PlanGenerationCall.__table__, LLMUsageLog.__table__]
    if with_embedding_ledger:
        tables.append(RetrievalEmbeddingCall.__table__)
    create_tables(engine, tables)
    if not with_embedding_ledger:
        # create_tables closes over the whole paid-call ledger (468d3cd); this case needs it absent.
        from tests.fixture_schema import drop_tables

        drop_tables(engine, [RetrievalEmbeddingCall.__table__])
    return engine, sessionmaker(bind=engine, expire_on_commit=False)()


def _embedding(db, cost, outcome="completed", job_id="job-1"):
    db.add(RetrievalEmbeddingCall(
        reservation_token=f"t{cost}{outcome}", ledger_key=job_id, job_id=job_id, purpose="query_embedding",
        request_index=0, provider="openai", model="text-embedding-3-small", input_count=1, input_chars=10,
        inputs_sha256="0" * 64, outcome=outcome, estimated_cost_usd=cost,
        started_at=datetime.now(timezone.utc),
    ))
    db.commit()


def test_paid_embedding_requests_reach_the_daily_total():
    engine, db = _db(True)
    try:
        _embedding(db, 0.25)
        _embedding(db, None, outcome="pending")
        out = _aggregate_24h_cost(db)
        assert out["by_source"].get("retrieval_embeddings") == {"cost_usd": 0.25, "calls": 2}
        assert out["total_usd"] == 0.25 and out["total_calls"] == 2
        assert out["unknown_cost_calls"] == 1, "a pending embedding is a call whose bill is not yet known"
        assert out["by_provider"]["openai"] == {"cost_usd": 0.25, "calls": 2}
        assert out.get("unavailable_sources", []) == []
    finally:
        db.close()
        engine.dispose()


def test_an_unreadable_embedding_ledger_is_reported_not_counted_as_zero():
    engine, db = _db(False)
    try:
        out = _aggregate_24h_cost(db)
        assert "retrieval_embeddings" in out.get("unavailable_sources", []), (
            "a ledger the alert could not read must be named, never folded into the total as $0"
        )
    finally:
        db.close()
        engine.dispose()
