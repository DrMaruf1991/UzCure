"""SILENT-1: registry semantic search must run in production, or say why it does not.

Root (measured 2026-10-05): PLAN_GENERATION_EMBEDDING_MODEL defaulted to "" and
staging sets no embedding model, so build_embedding_provider raised and
SqlExerciseRepo._registry_retrieval swallowed it into lexical-only ranking
(exercise_repo.py:620). The measured vector-first ranking (hit@5 43/44 vs
lexical 33/44, ledger/decisions.md RETRIEVAL-RANKING) never ran, and the
vector table was filled only by a manual script, so even a configured model
would rank against missing or stale vectors without saying so.

Offline only: every provider here is a double or the fixture; no paid call.
"""

from __future__ import annotations

import asyncio
import logging

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.ports import REGISTRY_EMBEDDING_PURPOSE
from app.features.plan_generation.infrastructure.embedding_provider import (
    EmbeddingBatch,
    FixtureEmbeddingProvider,
    RecordingEmbeddingProvider,
)
from app.features.plan_generation.infrastructure.registry_search_document import (
    PREPROCESSING_VERSION,
    RegistrySearchRow,
    StaticRegistryRowSource,
    content_sha256,
    search_document,
)
from app.models.exercise_registry_embedding import ExerciseRegistryEmbedding
from app.models.plan_generation_call import PlanGenerationCall
from app.models.retrieval_embedding_call import RetrievalEmbeddingCall
from tests.fixture_schema import create_tables

MEASURED_MODEL = "text-embedding-3-small"


def _row(exercise_id: str, name: str, **extra) -> RegistrySearchRow:
    values = dict(
        exercise_id=exercise_id,
        canonical_name=name,
        names={"en": name, "ru": f"ru {name}", "uz-Latn": f"uz {name}", "uz-Cyrl": f"cy {name}"},
        instruction_en=f"Do the {name} slowly.",
        instruction_languages=frozenset({"en", "ru", "uz", "uz-cyrl"}),
    )
    values.update(extra)
    return RegistrySearchRow(**values)


ROWS = [
    _row("A_SIT_STAND_001", "Sit to Stand"),
    _row("B_STAIR_001", "Stair Negotiation Training"),
    _row("C_CALF_001", "Calf Stretch - Wall"),
]


@pytest.fixture
def ledger_tables():
    # v1212: a registry vector must reference an exercise_library row
    # (fk_registry_embedding_exercise). PostgreSQL enforces it; SQLite does not,
    # so without these rows every store write here failed only on the release gate.
    from app.models.exercise_library import ExerciseLibrary

    tables = [RetrievalEmbeddingCall.__table__, ExerciseRegistryEmbedding.__table__, PlanGenerationCall.__table__]
    create_tables(engine, tables)
    ids = [row.exercise_id for row in ROWS]
    with SessionLocal() as db:
        # The test counts THIS pass's ledger rows: rows another test left in the shared table
        # made it read 6 for 2 (failed in every full run, base 61743d5 included).
        db.query(RetrievalEmbeddingCall).delete()
        db.commit()
        present = {eid for (eid,) in db.query(ExerciseLibrary.exercise_id).filter(ExerciseLibrary.exercise_id.in_(ids))}
        seeded = [eid for eid in ids if eid not in present]
        db.add_all(ExerciseLibrary(exercise_id=eid, canonical_name=eid, specialty="msk") for eid in seeded)
        db.commit()
    yield
    with SessionLocal() as db:
        db.query(RetrievalEmbeddingCall).delete()
        db.query(ExerciseRegistryEmbedding).delete()
        db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id.in_(seeded)).delete(synchronize_session=False)
        db.commit()
    call_ledger._CONTEXT.set(None)
    call_ledger.end_embedding_run()


class _PaidDouble:
    """Stands where the OpenAI adapter stands; counts what would have been sent."""

    def __init__(self, model=MEASURED_MODEL, fail=False):
        self.model = model
        self._fixture = FixtureEmbeddingProvider(dims=16)
        self.sent: list[list[str]] = []
        self.fail = fail

    async def embed_batch(self, texts):
        self.sent.append(list(texts))
        if self.fail:
            from app.features.plan_generation.infrastructure.embedding_provider import EmbeddingRequestError

            raise EmbeddingRequestError("provider down")
        return EmbeddingBatch(
            vectors=[self._fixture.vector(t) for t in texts], model=self.model,
            input_tokens=10 * len(texts), request_id="req",
        )


# ── (a) the measured model is the configured default, priced ─────────────


def test_the_measured_embedding_model_is_the_default(monkeypatch):
    from app.features.plan_generation.settings import PlanV2Settings

    monkeypatch.delenv("PLAN_GENERATION_EMBEDDING_MODEL", raising=False)
    assert PlanV2Settings.model_fields["PLAN_GENERATION_EMBEDDING_MODEL"].default == MEASURED_MODEL
    assert PlanV2Settings(PLAN_V2_MODEL="m").PLAN_GENERATION_EMBEDDING_MODEL == MEASURED_MODEL


def test_the_default_model_is_priced_from_the_measurement_and_another_model_is_not_guessed():
    """475,187 tokens (the 2,461 search documents, cl100k) at the list price is the
    ledgered $0.0095 of the 2026-10-05 measurement."""
    from app.features.plan_generation.infrastructure.embedding_provider import embedding_usd_per_mtok

    assert embedding_usd_per_mtok(MEASURED_MODEL, None) == pytest.approx(0.02)
    assert round(475_187 / 1_000_000 * embedding_usd_per_mtok(MEASURED_MODEL, None), 4) == 0.0095
    assert embedding_usd_per_mtok("some-other-embedding-model", None) is None
    assert embedding_usd_per_mtok(MEASURED_MODEL, 0.5) == 0.5, "an operator's price wins"


def test_with_no_embedding_setting_the_paid_provider_is_built(monkeypatch):
    from app.features.plan_generation.infrastructure import embedding_provider, llm_factory
    from app.features.plan_generation.settings import get_plan_v2_settings

    monkeypatch.delenv("PLAN_GENERATION_EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("PLAN_GENERATION_EMBEDDING_FIXTURE", raising=False)
    monkeypatch.delenv("PLAN_GENERATION_EMBEDDING_USD_PER_MTOK", raising=False)
    monkeypatch.setattr(embedding_provider, "_openai_credential", lambda: "k")
    monkeypatch.setattr(llm_factory, "_shared_openai_client", lambda key: object())
    get_plan_v2_settings.cache_clear()
    try:
        provider = embedding_provider.build_embedding_provider()
    finally:
        get_plan_v2_settings.cache_clear()
    assert provider.model == MEASURED_MODEL and not provider.is_fixture
    assert provider._usd_per_mtok == pytest.approx(0.02)


# ── (b) stored vectors kept current automatically, bounded, ledgered ──────


async def test_maintenance_embeds_only_changed_rows_ledgered_and_bounded(ledger_tables, monkeypatch):
    from app.features.plan_generation.infrastructure import registry_embedding_maintenance as m
    from app.features.plan_generation.infrastructure.registry_vector_store import RegistryVectorStore

    inner = _PaidDouble()
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")  # S1/ENV-1: the class decides
    provider = RecordingEmbeddingProvider(inner, provider_name="openai", usd_per_mtok=0.02)
    store = RegistryVectorStore()

    first = await m.maintain_registry_embeddings(
        rows=StaticRegistryRowSource(ROWS), store=store, provider=provider, batch_size=2
    )
    assert first["state"] == "current" and first["embedded"] == 3 and first["requests"] == 2
    with SessionLocal() as db:
        calls = db.query(RetrievalEmbeddingCall).all()
    assert len(calls) == 2 and {c.purpose for c in calls} == {REGISTRY_EMBEDDING_PURPOSE}
    assert all(c.outcome == "completed" and c.ledger_key.startswith("embed:auto-") for c in calls)
    assert call_ledger.embedding_ledger() is None, "the run's ledger context is closed"

    again = await m.maintain_registry_embeddings(rows=StaticRegistryRowSource(ROWS), store=store, provider=provider)
    assert again["embedded"] == 0 and again["requests"] == 0 and len(inner.sent) == 2

    edited = [ROWS[0], _row("B_STAIR_001", "Stair Negotiation Training", aliases=("Stairs",)), ROWS[2]]
    third = await m.maintain_registry_embeddings(rows=StaticRegistryRowSource(edited), store=store, provider=provider)
    assert third["embedded"] == 1 and inner.sent[-1] == [search_document(edited[1])]
    assert store.stored_hashes(model=MEASURED_MODEL)["B_STAIR_001"] == content_sha256(edited[1])


async def test_maintenance_never_dispatches_a_paid_request_outside_a_deployed_environment(ledger_tables, monkeypatch):
    from app.features.plan_generation.infrastructure import registry_embedding_maintenance as m
    from app.features.plan_generation.infrastructure.registry_vector_store import RegistryVectorStore

    monkeypatch.setenv("ENVIRONMENT", "test")
    inner = _PaidDouble()
    provider = RecordingEmbeddingProvider(inner, provider_name="openai", usd_per_mtok=0.02)
    report = await m.maintain_registry_embeddings(
        rows=StaticRegistryRowSource(ROWS), store=RegistryVectorStore(), provider=provider
    )
    assert inner.sent == [] and report["state"] == "degraded"
    assert report["reason"] == "auto_refresh_not_permitted_in_environment"
    assert report["rows_with_current_vector"] == 0 and report["rows_without_vector"] == 3


_DECLARED_GATE = {
    "REAL_API_GATE": "on",
    "REAL_API_PURPOSE": "staging rehab generation",
    "REAL_API_RUN_ID": "staging-v2",
    "REAL_API_EXPECTED": "registry embeddings and generation calls",
    "REAL_API_WHY_NOT_OFFLINE": "live provider behaviour on the deployed staging site",
}


async def test_maintenance_obeys_the_one_paid_call_gate_not_the_environment_label(ledger_tables, monkeypatch):
    """Staging runs ENVIRONMENT=development (its demo sign-in and draft policy need it) and opens paid
    calls with a declared REAL_API_GATE. The maintenance asked its own label question instead of the
    gate every other paid request passes, so on that staging no registry vector was ever written and
    meaning-based retrieval never ran. One gate decides: declared there, the maintenance embeds."""
    from app.features.plan_generation.infrastructure import registry_embedding_maintenance as m
    from app.features.plan_generation.infrastructure.registry_vector_store import RegistryVectorStore

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "local")
    for name, value in _DECLARED_GATE.items():
        monkeypatch.setenv(name, value)
    inner = _PaidDouble()
    provider = RecordingEmbeddingProvider(inner, provider_name="openai", usd_per_mtok=0.02)
    report = await m.maintain_registry_embeddings(
        rows=StaticRegistryRowSource(ROWS), store=RegistryVectorStore(), provider=provider
    )
    assert report["state"] == "current" and report["embedded"] == 3 and inner.sent

    # An undeclared gate is still closed: a changed row is not sent.
    monkeypatch.delenv("REAL_API_WHY_NOT_OFFLINE")
    closed = _PaidDouble()
    edited = [ROWS[0], _row("B_STAIR_001", "Stair Negotiation Training", aliases=("Stairs",)), ROWS[2]]
    shut = await m.maintain_registry_embeddings(
        rows=StaticRegistryRowSource(edited), store=RegistryVectorStore(),
        provider=RecordingEmbeddingProvider(closed, provider_name="openai", usd_per_mtok=0.02),
    )
    assert closed.sent == [] and shut["reason"] == "auto_refresh_not_permitted_in_environment"


async def test_a_failed_refresh_is_an_operator_alert_and_a_degraded_condition(ledger_tables, monkeypatch, caplog):
    from app.features.plan_generation.infrastructure import registry_embedding_maintenance as m
    from app.features.plan_generation.infrastructure.registry_vector_store import RegistryVectorStore

    failing = _PaidDouble(fail=True)
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")  # S1/ENV-1: the class decides
    provider = RecordingEmbeddingProvider(failing, provider_name="openai", usd_per_mtok=0.02)
    with caplog.at_level(logging.ERROR):
        report = await m.maintain_registry_embeddings(
            rows=StaticRegistryRowSource(ROWS), store=RegistryVectorStore(), provider=provider
        )
    assert report["state"] == "degraded" and report["reason"] == "refresh_failed:EmbeddingRequestError"
    assert "code=REGISTRY_SEMANTIC_SEARCH_DEGRADED" in caplog.text
    assert m.registry_retrieval_condition()["state"] == "degraded"


async def test_no_embedding_model_is_a_degraded_condition_never_silence(monkeypatch, caplog):
    from app.features.plan_generation.infrastructure import embedding_provider
    from app.features.plan_generation.infrastructure import registry_embedding_maintenance as m

    def refuse():
        raise embedding_provider.EmbeddingUnavailableError("no model")

    monkeypatch.setattr(embedding_provider, "build_embedding_provider", refuse)
    with caplog.at_level(logging.ERROR):
        report = await m.run_registry_embedding_maintenance()
    assert report["state"] == "degraded" and report["reason"] == "provider_unavailable:EmbeddingUnavailableError"
    assert "code=REGISTRY_SEMANTIC_SEARCH_DEGRADED" in caplog.text


def test_the_dispatcher_starts_and_stops_the_registry_embedding_maintenance(monkeypatch):
    from app.features.plan_generation.jobs import worker

    started: list[str] = []

    async def fake_loop():
        started.append("maintenance")
        await asyncio.sleep(3600)

    async def idle():
        await asyncio.sleep(3600)

    monkeypatch.setattr(worker, "_dispatcher_loop", idle)
    monkeypatch.setattr(worker, "_sweep_loop", idle)
    monkeypatch.setattr(worker, "_registry_embedding_loop", fake_loop)
    monkeypatch.setattr(worker, "_DISPATCHER_TASK", None)
    monkeypatch.setattr(worker, "_SWEEP_TASK", None)
    monkeypatch.setattr(worker, "_EMBEDDING_TASK", None, raising=False)

    async def run():
        worker.start_job_dispatcher()
        await asyncio.sleep(0)
        task = worker._EMBEDDING_TASK
        await worker.stop_job_dispatcher()
        return task

    task = asyncio.run(run())
    assert started == ["maintenance"] and task is not None and task.done()


# ── (c) partial / stale vectors are disclosed, never presented as "searched" ──


async def test_a_stale_vector_is_not_ranked_and_the_search_says_partial():
    from app.features.plan_generation.application.ports import QUERY_EMBEDDING_PURPOSE
    from app.features.plan_generation.infrastructure.registry_retrieval import RegistryRetrievalService

    fixture = FixtureEmbeddingProvider(dims=64)

    class Vectors:
        def __init__(self, rows):
            self._v = {r.exercise_id: fixture.vector(search_document(r)) for r in rows}
            self._h = {r.exercise_id: content_sha256(r) for r in rows}

        def vectors(self, *, model, version=PREPROCESSING_VERSION):
            return dict(self._v)

        def stored_hashes(self, *, model, version=PREPROCESSING_VERSION):
            return dict(self._h)

    class Embedder:
        model = fixture.model

        async def embed(self, texts, *, purpose):
            assert purpose == QUERY_EMBEDDING_PURPOSE
            return [fixture.vector(t) for t in texts]

    async def sync(fn):
        return fn()

    stored_for = [ROWS[0], ROWS[1]]  # C_CALF_001 has no vector
    edited = [_row("A_SIT_STAND_001", "Sit to Stand", aliases=("Chair rise",)), ROWS[1], ROWS[2]]
    service = RegistryRetrievalService(
        rows=StaticRegistryRowSource(edited), vectors=Vectors(stored_for), embedder=Embedder(),
        top_k=3, run_sync=sync,
    )
    result = await service.retrieve(["stair negotiation"])
    audit = result.audit
    assert audit["vector_state"] == "searched_partial"
    assert audit["rows_with_vectors"] == 1
    assert audit["rows_with_stale_vector"] == 1 and audit["rows_without_vector"] == 1
    ranked_by_vector = [c["exercise_id"] for c in audit["per_need"][0]["candidates"] if c["vector_rank"]]
    assert ranked_by_vector == ["B_STAIR_001"], "a vector of a document that no longer exists is not ranked"


def test_partial_and_lexical_only_searches_each_give_the_doctor_a_precise_finding():
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        REGISTRY_RETRIEVAL_LEXICAL_ONLY,
        REGISTRY_RETRIEVAL_PARTIAL,
        retrieval_condition_findings,
    )
    from app.features.plan_generation.application.review_localization import finding_detail

    assert retrieval_condition_findings({"vector_state": "searched"}) == []
    partial = retrieval_condition_findings(
        {"vector_state": "searched_partial", "eligible_rows": 10, "rows_with_vectors": 7}
    )
    assert [f["kind"] for f in partial] == [REGISTRY_RETRIEVAL_PARTIAL]
    assert "3 of 10" in partial[0]["detail"]
    lexical = retrieval_condition_findings(
        {"vector_state": "not_configured", "embedding_provider_state": "unavailable:EmbeddingUnavailableError"}
    )
    assert [f["kind"] for f in lexical] == [REGISTRY_RETRIEVAL_LEXICAL_ONLY]
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(partial[0], language), language
        assert finding_detail(lexical[0], language), language


async def test_a_degraded_search_in_a_generation_alerts_the_operator(caplog):
    from app.features.plan_generation.infrastructure.registry_retrieval import (
        RegistryRetrievalService,
        retrieve_registry_by_need,
    )

    service = RegistryRetrievalService(rows=StaticRegistryRowSource(ROWS), top_k=2)

    async def load(ids):
        return {}

    with caplog.at_level(logging.ERROR):
        out = await retrieve_registry_by_need(
            service, [{"need_id": "n1", "query": "stairs"}], plan_language="en", load_rows=load,
            provider_state="unavailable:EmbeddingUnavailableError",
        )
    assert out["audit"]["vector_state"] == "not_configured"
    assert "code=REGISTRY_SEMANTIC_SEARCH_DEGRADED" in caplog.text


def test_health_states_the_registry_retrieval_condition():
    from types import SimpleNamespace

    from app.core.config_contract import attestation

    class S(SimpleNamespace):
        model_fields = {}

    block = attestation(S(), alembic_head=None)
    condition = block.get("registry_retrieval")
    assert isinstance(condition, dict) and "state" in condition and "embedding_model" in condition


async def test_one_pass_is_bounded_and_names_the_rows_left_for_the_next(ledger_tables, monkeypatch, caplog):
    from app.features.plan_generation.infrastructure import registry_embedding_maintenance as m
    from app.features.plan_generation.infrastructure.registry_vector_store import RegistryVectorStore

    inner = _PaidDouble()
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")  # S1/ENV-1: the class decides
    provider = RecordingEmbeddingProvider(inner, provider_name="openai", usd_per_mtok=0.02)
    store = RegistryVectorStore()
    with caplog.at_level(logging.ERROR):
        first = await m.maintain_registry_embeddings(
            rows=StaticRegistryRowSource(ROWS), store=store, provider=provider, batch_size=2, max_requests=1
        )
    assert (first["requests"], first["embedded"], first["rows_with_current_vector"]) == (1, 2, 2)
    assert first["state"] == "degraded" and first["reason"] == "rows_pending_next_run"
    assert "code=REGISTRY_SEMANTIC_SEARCH_DEGRADED" in caplog.text
    second = await m.maintain_registry_embeddings(
        rows=StaticRegistryRowSource(ROWS), store=store, provider=provider, batch_size=2, max_requests=1
    )
    assert second["state"] == "current" and second["embedded"] == 1
