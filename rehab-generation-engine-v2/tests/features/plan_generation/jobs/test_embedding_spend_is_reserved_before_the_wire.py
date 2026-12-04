"""R14 / Q-S-T: a query embedding is reserved against the generation's spend cap before it is sent.

Measured on e6fb709/bae1dd9: `RecordingEmbeddingProvider` wrote its ledger row and dispatched; its cost
was booked after the answer in `retrieval_embedding_calls`, a table the per-generation dollar cap
(`wire_spend_budget.reserve_wire_budget`, PLAN_GENERATION_MAX_COST_USD) never read. A generation that
had spent its cap could still embed, and an embedding never counted against the next model call.

Offline: in-memory SQLite (`factory`), the real recording leaf and the real wire reservation.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.ports import QUERY_EMBEDDING_PURPOSE
from app.features.plan_generation.infrastructure.embedding_provider import (
    EmbeddingBatch,
    RecordingEmbeddingProvider,
    UnledgeredEmbeddingError,
)
from app.features.plan_generation.infrastructure.wire_spend_budget import (
    GenerationSpendCapReached,
    reserve_wire_budget,
)
from app.models.plan_generation_call import PlanGenerationCall
from app.models.retrieval_embedding_call import RetrievalEmbeddingCall
from tests.features.plan_generation.jobs.test_an_interrupted_call_never_blocks_the_patient import (  # noqa: F401
    JOB,
    _outside_any_run,
    seed,
)
from tests.fixture_schema import create_tables


class _Wire:
    model = "text-embedding-3-small"

    def __init__(self, tokens=None):
        self.sent: list[list[str]] = []
        self._tokens = tokens

    async def embed_batch(self, texts):
        self.sent.append(list(texts))
        return EmbeddingBatch(vectors=[[1.0, 0.0] for _ in texts], model=self.model,
                              input_tokens=self._tokens, request_id="req")


@pytest.fixture
def jobs(factory, monkeypatch):
    create_tables(factory.kw["bind"], [RetrievalEmbeddingCall.__table__])
    seed(factory)
    call_ledger.begin(JOB, 1)
    spend_ledger.begin()
    yield factory
    call_ledger._CONTEXT.set(None)


def _provider(wire, price=1_000_000.0):
    # A deliberately absurd price (USD 1 per input byte) makes the cap reachable with short text.
    return RecordingEmbeddingProvider(wire, provider_name="openai", usd_per_mtok=price)


async def test_the_embedding_reservation_is_written_before_the_request_leaves(jobs):
    wire = _Wire(tokens=2)
    seen = []

    async def watching(texts):
        with jobs() as db:
            seen.append([(r.outcome, r.estimated_cost_usd) for r in db.query(RetrievalEmbeddingCall).all()])
        return await _Wire.embed_batch(wire, texts)

    wire.embed_batch = watching
    await _provider(wire, price=0.02).embed(["hip abduction"], purpose=QUERY_EMBEDDING_PURPOSE)
    # On the wire: one pending row carrying its reservation (13 UTF-8 bytes >= tokens, at the list price).
    assert seen == [[("pending", Decimal("0.000001"))]]
    with jobs() as db:
        row = db.query(RetrievalEmbeddingCall).one()
    assert row.outcome == "completed" and row.input_tokens == 2


async def test_an_embedding_over_the_generation_cap_is_never_sent(jobs, monkeypatch):
    monkeypatch.setenv("PLAN_GENERATION_MAX_COST_USD", "5")
    with jobs() as db:
        db.add(PlanGenerationCall(job_id=JOB, attempt_no=1, stage="assess_patient_context", call_index=0,
                                  provider="openai", model="m", outcome="completed", estimated_cost_usd=4.99))
        db.commit()
    wire = _Wire(tokens=1)
    with pytest.raises(GenerationSpendCapReached):
        await _provider(wire).embed(["knee rehab"], purpose=QUERY_EMBEDDING_PURPOSE)  # 10 chars: USD 10 reserved (digits would be refused as an ID)
    assert wire.sent == []
    with jobs() as db:
        assert [r.outcome for r in db.query(RetrievalEmbeddingCall).all()] == ["budget_refused"]


async def test_embedding_spend_counts_against_the_next_model_call(jobs, monkeypatch):
    monkeypatch.setenv("PLAN_GENERATION_MAX_COST_USD", "5")
    await _provider(_Wire(tokens=None)).embed(["abcd"], purpose=QUERY_EMBEDDING_PURPOSE)  # USD 4 reserved, usage unknown
    with jobs() as db:
        row = db.query(RetrievalEmbeddingCall).one()
        # Unknown usage keeps its reservation, as a model call does.
        assert (row.outcome, row.estimated_cost_usd) == ("completed", Decimal("4.000000"))
        db.add(PlanGenerationCall(job_id=JOB, attempt_no=1, stage="author", call_index=1, provider="openai",
                                  model="m", outcome="pending", reservation_token="t" * 32))
        db.commit()
        call_id = db.query(PlanGenerationCall).one().id
    token = spend_ledger._PHYSICAL_CALL_ID.set(call_id)
    try:
        with pytest.raises(GenerationSpendCapReached):
            await reserve_wire_budget(input_tokens=10, output_tokens=10, cost_usd="1.5", model="m")
        await reserve_wire_budget(input_tokens=10, output_tokens=10, cost_usd="0.5", model="m")
    finally:
        spend_ledger._PHYSICAL_CALL_ID.reset(token)


async def test_an_unpriced_embedding_model_is_never_sent_inside_a_generation(jobs):
    wire = _Wire(tokens=1)
    with pytest.raises(UnledgeredEmbeddingError):
        await _provider(wire, price=None).embed(["x"], purpose=QUERY_EMBEDDING_PURPOSE)
    assert wire.sent == []


async def test_query_embeddings_inside_a_job_take_no_generation_request_slot(jobs):
    """Moved from test_registry_semantic_retrieval (it now needs the running job its reservation fences on)."""
    generation = dict(call_ledger.current())
    provider = RecordingEmbeddingProvider(_Wire(tokens=3), provider_name="openai", usd_per_mtok=0.5)
    await provider.embed(["need one", "need two"], purpose=QUERY_EMBEDDING_PURPOSE)
    ctx = call_ledger.current()
    assert (ctx["next_index"], ctx["never_sent"]) == (generation["next_index"], generation["never_sent"])
    assert call_ledger.physical_calls_made(ctx) == 0
    with jobs() as db:
        assert db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == JOB).count() == 0
        row = db.query(RetrievalEmbeddingCall).one()
    assert (row.job_id, row.ledger_key, row.purpose) == (JOB, JOB, QUERY_EMBEDDING_PURPOSE)
    await provider.embed(["retry"], purpose=QUERY_EMBEDDING_PURPOSE)
    with pytest.raises(UnledgeredEmbeddingError):
        await provider.embed(["third"], purpose=QUERY_EMBEDDING_PURPOSE)
