"""Registry semantic retrieval: embedding port, ledger, vector store, hybrid search.

Offline: every embedder here is the fixture or a local double. The OpenAI adapter
is exercised with a fake client object; the socket guard in tests/conftest.py
refuses any real connection.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from app.db.database import SessionLocal, engine
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.ports import (
    QUERY_EMBEDDING_PURPOSE,
    REGISTRY_EMBEDDING_PURPOSE,
    EmbeddingProvider,
)
from app.features.plan_generation.infrastructure.embedding_provider import (
    EmbeddingRequestError,
    EmbeddingUnavailableError,
    FixtureEmbeddingProvider,
    OpenAIEmbeddingProvider,
    RecordingEmbeddingProvider,
    UnledgeredEmbeddingError,
    build_embedding_provider,
)
from app.features.plan_generation.infrastructure.registry_retrieval import (
    RegistryRetrievalService,
    RetrievalEligibility,
    reciprocal_rank_fusion,
)
from app.features.plan_generation.infrastructure.registry_search_document import (
    PREPROCESSING_VERSION,
    RegistrySearchRow,
    StaticRegistryRowSource,
    content_sha256,
    search_document,
)
from app.features.plan_generation.infrastructure.registry_vector_store import (
    RegistryVectorStore,
    refresh_registry_embeddings,
)
from app.models.exercise_registry_embedding import ExerciseRegistryEmbedding
from app.models.plan_generation_call import PlanGenerationCall
from app.models.retrieval_embedding_call import RetrievalEmbeddingCall
from tests.fixture_schema import create_tables

ROOT = Path(__file__).resolve().parents[4]
PG = bool(os.environ.get("TEST_DATABASE_URL"))


def _row(exercise_id: str, name: str, **extra) -> RegistrySearchRow:
    values = dict(
        exercise_id=exercise_id,
        canonical_name=name,
        names={"en": name, "ru": f"ru {name}", "uz-Latn": f"uz {name}", "uz-Cyrl": f"cy {name}"},
        instruction_en=f"Do the {name} slowly.",
        body_region="LOWER_EXTREMITY",
        instruction_languages=frozenset({"en", "ru", "uz", "uz-cyrl"}),
    )
    values.update(extra)
    return RegistrySearchRow(**values)


ROWS = [
    _row("A_SIT_STAND_001", "Sit to Stand", aliases=("Chair stand",), equipment=("chair",)),
    _row("B_STAIR_001", "Stair Negotiation Training"),
    _row("C_CALF_001", "Calf Stretch - Wall"),
    _row("D_WALK_001", "Home Walking Program", instruction_languages=frozenset({"en"})),
]


# Every stored vector belongs to a registry row (fk_registry_embedding_exercise,
# v1212, ON DELETE RESTRICT): production embeds only rows it read from
# exercise_library, so the rows these tests embed exist there first.
_REGISTRY_IDS = (*(row.exercise_id for row in ROWS), "PG_ROW_001")


@pytest.fixture
def ledger_tables():
    from app.models.exercise_library import ExerciseLibrary

    tables = [RetrievalEmbeddingCall.__table__, ExerciseRegistryEmbedding.__table__, PlanGenerationCall.__table__]
    create_tables(engine, tables)
    # v1212: every registry vector references an exercise_library row; the PG ranking
    # test's synthetic ids need theirs too (resolved here, after _pg_rank_rows is defined).
    ids = (*_REGISTRY_IDS, *_pg_rank_rows(), "PG_RANK_Z")
    with SessionLocal() as db:
        present = {eid for (eid,) in db.query(ExerciseLibrary.exercise_id)
                   .filter(ExerciseLibrary.exercise_id.in_(ids))}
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


class _Inner:
    """A paid-adapter double: records what it was sent."""

    def __init__(self, model="test-embedding-model", fail=False, tokens=11, dims=4):
        self.model = model
        self.sent: list[list[str]] = []
        self._fail = fail
        self._tokens = tokens
        self._dims = dims

    async def embed_batch(self, texts):
        from app.features.plan_generation.infrastructure.embedding_provider import EmbeddingBatch

        self.sent.append(list(texts))
        if self._fail:
            raise EmbeddingRequestError("vendor said no")
        return EmbeddingBatch(
            vectors=[[float(len(t) % 7), 1.0, 0.0, float(i)] for i, t in enumerate(texts)],
            model=self.model,
            input_tokens=self._tokens,
            request_id="req_abc",
        )


# ── search document ──────────────────────────────────────────────────────


def test_search_document_is_the_rows_own_fields_in_a_fixed_order():
    row = ROWS[0]
    doc = search_document(row)
    assert doc == search_document(row)
    assert doc.splitlines()[0] == "name: Sit to Stand"
    for value in ("ru Sit to Stand", "uz Sit to Stand", "cy Sit to Stand", "Chair stand", "chair",
                  "LOWER_EXTREMITY", "Do the Sit to Stand slowly."):
        assert value in doc
    # Nothing that is not a field of the row is written in.
    words = set(doc.replace(":", " ").replace(";", " ").split())
    field_words = set(" ".join([
        row.canonical_name, *row.names.values(), *row.aliases, *row.equipment, row.body_region, row.instruction_en,
    ]).split())
    labels = {"name", "en", "ru", "uz-Latn", "uz-Cyrl", "aliases", "body", "region", "equipment", "instructions"}
    assert words <= field_words | labels


def test_content_hash_moves_with_the_document_and_names_the_version():
    row = ROWS[1]
    assert content_sha256(row) == content_sha256(_row("B_STAIR_001", "Stair Negotiation Training"))
    assert content_sha256(row) != content_sha256(_row("B_STAIR_001", "Stair Negotiation Training", aliases=("x",)))
    assert PREPROCESSING_VERSION == "registry-search-doc-v1"


# ── fixture provider and settings guards ─────────────────────────────────


def test_fixture_embedder_is_deterministic_normalised_and_test_only(monkeypatch):
    fixture = FixtureEmbeddingProvider(dims=64)
    v = fixture.vector("sit to stand")
    assert v == fixture.vector("sit to stand") and len(v) == 64
    assert abs(sum(x * x for x in v) - 1.0) < 1e-9
    monkeypatch.setenv("DEPLOYMENT_CLASS", "production")  # S1/ENV-1: the class decides
    with pytest.raises(EmbeddingUnavailableError):
        FixtureEmbeddingProvider()


def test_fixture_embedding_setting_is_refused_outside_development(monkeypatch):
    from pydantic import ValidationError

    from app.features.plan_generation.settings import PlanV2Settings

    monkeypatch.setenv("ENVIRONMENT", "development")  # staging's label; S1/ENV-1: inert
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")
    with pytest.raises(ValidationError, match="PLAN_GENERATION_EMBEDDING_FIXTURE"):
        PlanV2Settings(PLAN_V2_MODEL="m", PLAN_GENERATION_EMBEDDING_FIXTURE=True)
    monkeypatch.setenv("DEPLOYMENT_CLASS", "test")
    assert PlanV2Settings(PLAN_V2_MODEL="m", PLAN_GENERATION_EMBEDDING_FIXTURE=True).PLAN_GENERATION_EMBEDDING_FIXTURE


def test_no_embedding_model_means_no_provider(monkeypatch):
    """An operator who empties the model gets no paid provider. The DEFAULT is the
    measured model (SILENT-1: tests/unit/test_registry_semantic_search_is_never_silently_off.py)."""
    from app.features.plan_generation.settings import get_plan_v2_settings

    monkeypatch.setenv("PLAN_GENERATION_EMBEDDING_MODEL", "")
    monkeypatch.delenv("PLAN_GENERATION_EMBEDDING_FIXTURE", raising=False)
    get_plan_v2_settings.cache_clear()
    try:
        with pytest.raises(EmbeddingUnavailableError, match="PLAN_GENERATION_EMBEDDING_MODEL"):
            build_embedding_provider()
    finally:
        get_plan_v2_settings.cache_clear()


def test_fixture_setting_builds_the_fixture_behind_the_ledger_leaf(monkeypatch):
    from app.features.plan_generation.settings import get_plan_v2_settings

    monkeypatch.setenv("PLAN_GENERATION_EMBEDDING_FIXTURE", "true")
    get_plan_v2_settings.cache_clear()
    try:
        provider = build_embedding_provider()
    finally:
        get_plan_v2_settings.cache_clear()
    assert isinstance(provider, RecordingEmbeddingProvider) and provider.is_fixture
    assert isinstance(provider, EmbeddingProvider)


# ── OpenAI adapter (fake client, no network) ─────────────────────────────


async def test_openai_adapter_orders_vectors_and_reports_usage_and_request_id():
    class _Embeddings:
        def __init__(self):
            self.kwargs = None

        async def create(self, **kwargs):
            self.kwargs = kwargs
            response = SimpleNamespace(
                data=[SimpleNamespace(index=1, embedding=[0.0, 1.0]), SimpleNamespace(index=0, embedding=[1.0, 0.0])],
                usage=SimpleNamespace(prompt_tokens=9),
                model="m-1",
            )
            response._request_id = "req_1"
            return response

    embeddings = _Embeddings()
    adapter = OpenAIEmbeddingProvider(model="m-1", client=SimpleNamespace(embeddings=embeddings))
    batch = await adapter.embed_batch(["a", "b"])
    assert embeddings.kwargs == {"model": "m-1", "input": ["a", "b"], "encoding_format": "float"}
    assert batch.vectors == [[1.0, 0.0], [0.0, 1.0]]
    assert (batch.input_tokens, batch.request_id, batch.model) == (9, "req_1", "m-1")


def test_openai_adapter_refuses_without_model_or_credential():
    with pytest.raises(EmbeddingUnavailableError):
        OpenAIEmbeddingProvider(model="", client=object())
    with pytest.raises(EmbeddingUnavailableError):
        OpenAIEmbeddingProvider(model="m", client=None)


# ── the ledger ───────────────────────────────────────────────────────────


async def test_no_ledger_no_embedding_request(ledger_tables):
    inner = _Inner()
    provider = RecordingEmbeddingProvider(inner, provider_name="openai", usd_per_mtok=0.5)
    with pytest.raises(UnledgeredEmbeddingError):
        await provider.embed(["q"], purpose=QUERY_EMBEDDING_PURPOSE)
    assert inner.sent == []
    with SessionLocal() as db:
        assert db.query(RetrievalEmbeddingCall).count() == 0


async def test_every_physical_request_is_ledgered_with_purpose_tokens_and_cost(ledger_tables):
    inner = _Inner(tokens=2_000_000)
    provider = RecordingEmbeddingProvider(inner, provider_name="openai", usd_per_mtok=0.5)
    key = call_ledger.begin_embedding_run("registry-test", cap=2)
    await provider.embed(["doc one", "doc two"], purpose=REGISTRY_EMBEDDING_PURPOSE)
    await provider.embed(["doc three"], purpose=REGISTRY_EMBEDDING_PURPOSE)
    with pytest.raises(UnledgeredEmbeddingError, match="limit is 2"):
        await provider.embed(["doc four"], purpose=REGISTRY_EMBEDDING_PURPOSE)
    assert len(inner.sent) == 2
    with SessionLocal() as db:
        rows = db.query(RetrievalEmbeddingCall).order_by(RetrievalEmbeddingCall.request_index).all()
    assert [(r.ledger_key, r.job_id, r.purpose, r.request_index, r.outcome) for r in rows] == [
        (key, None, REGISTRY_EMBEDDING_PURPOSE, 0, "completed"),
        (key, None, REGISTRY_EMBEDDING_PURPOSE, 1, "completed"),
    ]
    first = rows[0]
    assert (first.input_count, first.input_chars, first.input_tokens, first.dims) == (2, 14, 2_000_000, 4)
    assert float(first.estimated_cost_usd) == 1.0
    assert first.provider_request_id == "req_abc" and first.model == "test-embedding-model"
    assert first.latency_ms is not None and first.ended_at is not None
    # The texts themselves are never stored.
    assert len(first.inputs_sha256) == 64


async def test_a_failed_request_is_finalised_and_unpriced_cost_stays_unknown(ledger_tables):
    call_ledger.begin_embedding_run("registry-fail")
    with pytest.raises(EmbeddingRequestError):
        await RecordingEmbeddingProvider(_Inner(fail=True), provider_name="openai", usd_per_mtok=None).embed(
            ["x"], purpose=REGISTRY_EMBEDDING_PURPOSE
        )
    await RecordingEmbeddingProvider(_Inner(), provider_name="openai", usd_per_mtok=None).embed(
        ["y"], purpose=REGISTRY_EMBEDDING_PURPOSE
    )
    with SessionLocal() as db:
        rows = db.query(RetrievalEmbeddingCall).order_by(RetrievalEmbeddingCall.id).all()
    assert [(r.outcome, r.error_class) for r in rows] == [("provider_error", "EmbeddingRequestError"), ("completed", None)]
    assert rows[1].input_tokens == 11 and rows[1].estimated_cost_usd is None


async def test_purpose_must_be_named(ledger_tables):
    with pytest.raises(ValueError):
        await RecordingEmbeddingProvider(_Inner(), provider_name="openai", usd_per_mtok=0).embed(["x"], purpose="other")


# ── vector store: incremental refresh ────────────────────────────────────


class _CountingFixture:
    def __init__(self):
        self._fixture = FixtureEmbeddingProvider(dims=32)
        self.model = self._fixture.model
        self.batches: list[list[str]] = []

    async def embed(self, texts, *, purpose):
        assert purpose == REGISTRY_EMBEDDING_PURPOSE
        self.batches.append(list(texts))
        return [self._fixture.vector(t) for t in texts]


async def test_refresh_embeds_only_rows_whose_document_changed(ledger_tables):
    store = RegistryVectorStore()
    provider = _CountingFixture()
    first = await refresh_registry_embeddings(ROWS, store=store, provider=provider, batch_size=3)
    assert (first.embedded, first.unchanged, first.requests, first.dims) == (4, 0, 2, 32)
    assert provider.batches[0][0] == search_document(ROWS[0])

    again = await refresh_registry_embeddings(ROWS, store=store, provider=provider, batch_size=3)
    assert (again.embedded, again.unchanged, again.requests) == (0, 4, 0)

    edited = [*ROWS[:2], _row("C_CALF_001", "Calf Stretch - Wall", aliases=("Wall calf stretch",)), ROWS[3]]
    third = await refresh_registry_embeddings(edited[:3], store=store, provider=provider)
    assert (third.embedded, third.embedded_ids, third.stored_without_row) == (1, ["C_CALF_001"], ["D_WALK_001"])
    stored = store.vectors(model=provider.model)
    assert set(stored) == {r.exercise_id for r in ROWS} and len(stored["C_CALF_001"]) == 32
    assert store.stored_hashes(model=provider.model)["C_CALF_001"] == content_sha256(edited[2])
    assert store.vectors(model="another-model") == {}


# ── hybrid retrieval ─────────────────────────────────────────────────────


class _RecordingEmbedder:
    def __init__(self, fail=False):
        self._fixture = FixtureEmbeddingProvider(dims=64)
        self.model = self._fixture.model
        self.sent: list[list[str]] = []
        self._fail = fail

    async def embed(self, texts, *, purpose):
        assert purpose == QUERY_EMBEDDING_PURPOSE
        self.sent.append(list(texts))
        if self._fail:
            raise EmbeddingRequestError("down")
        return [self._fixture.vector(t) for t in texts]


class _Vectors:
    def __init__(self, model, rows):
        fixture = FixtureEmbeddingProvider(dims=64)
        self._model = model
        self._vectors = {r.exercise_id: fixture.vector(search_document(r)) for r in rows}
        self._hashes = {r.exercise_id: content_sha256(r) for r in rows}

    def vectors(self, *, model, version=PREPROCESSING_VERSION):
        return self._vectors if model == self._model and version == PREPROCESSING_VERSION else {}

    def stored_hashes(self, *, model, version=PREPROCESSING_VERSION):
        return self._hashes if model == self._model and version == PREPROCESSING_VERSION else {}


async def _sync(fn):
    return fn()


def _service(embedder=None, rows=ROWS, top_k=2, vectors=True):
    return RegistryRetrievalService(
        rows=StaticRegistryRowSource(rows),
        vectors=_Vectors(embedder.model, rows) if (embedder is not None and vectors) else None,
        embedder=embedder,
        top_k=top_k,
        run_sync=_sync,
    )


async def test_only_the_need_queries_leave_the_server_never_the_registry():
    """REWRITTEN for FIT-1 (staging hip 092c21f0 chair_transfer: a maintained-name need was
    offered its one named row and never ranked by meaning). The named row still leads; the
    need text is embedded like any other query so alternatives fill the offer. Only need
    queries leave the server."""
    embedder = _RecordingEmbedder()
    result = await _service(embedder).retrieve(["sit to stand", "stairs with a handrail"])
    assert embedder.sent == [["sit to stand", "stairs with a handrail"]]
    assert result.audit["vector_state"] == "searched"
    assert len(result.needs[0].candidates) > 1 and len(result.needs[1].candidates) == 2
    assert result.needs[0].candidates[0].exercise_id == "A_SIT_STAND_001"
    assert result.needs[1].candidates[0].exercise_id == "B_STAIR_001"
    top = result.needs[0].candidates[0]
    assert top.provenance[0] == "exact_maintained_identity" and top.identity_match == "exact_maintained_identity"
    assert all(c.identity_match is None for c in result.needs[0].candidates[1:])
    # The audit carries ids, ranks and hashes; no need text.
    dumped = json.dumps(result.audit)
    assert "sit to stand" not in dumped and "handrail" not in dumped
    assert result.audit["scores_are_confidence"] is False


async def test_aliases_and_translated_names_are_lexically_searchable():
    result = await _service(None).retrieve(["chair stand", "ru Calf Stretch"])
    assert result.needs[0].candidates[0].exercise_id == "A_SIT_STAND_001"
    assert result.needs[1].candidates[0].exercise_id == "C_CALF_001"
    assert result.audit["vector_state"] == "not_configured"


async def test_language_eligibility_and_exclusions_filter_before_ranking():
    result = await _service(_RecordingEmbedder(), top_k=4).retrieve(
        ["home walking program"], eligibility=RetrievalEligibility(plan_language="ru", exclude_ids=frozenset({"B_STAIR_001"}))
    )
    ids = [c.exercise_id for c in result.needs[0].candidates]
    assert "D_WALK_001" not in ids and "B_STAIR_001" not in ids
    assert result.audit["eligible_rows"] == 2
    with pytest.raises(ValueError):
        await _service(None).retrieve(["x"], eligibility=RetrievalEligibility(plan_language="de"))


async def test_a_failed_query_embedding_degrades_to_lexical_and_says_so():
    result = await _service(_RecordingEmbedder(fail=True)).retrieve(["stair negotiation"])
    assert result.audit["vector_state"] == "unavailable:EmbeddingRequestError"
    assert result.needs[0].candidates[0].exercise_id == "B_STAIR_001"
    assert result.needs[0].candidates[0].provenance == ("lexical",)


async def test_no_stored_vectors_for_the_model_is_disclosed_and_no_query_is_embedded():
    embedder = _RecordingEmbedder()
    service = RegistryRetrievalService(
        rows=StaticRegistryRowSource(ROWS), vectors=_Vectors("other-model", ROWS), embedder=embedder, top_k=2, run_sync=_sync
    )
    result = await service.retrieve(["stair"])
    assert result.audit["vector_state"] == "no_stored_vectors_for_model"
    assert embedder.sent == []


class _FixedQueryEmbedder:
    model = "fixed-model"

    async def embed(self, texts, *, purpose):
        return [[1.0, 0.0] for _ in texts]


class _FixedVectors:
    def __init__(self, vectors):
        self._vectors = vectors

    def vectors(self, *, model, version=PREPROCESSING_VERSION):
        return self._vectors if model == _FixedQueryEmbedder.model else {}

    def stored_hashes(self, *, model, version=PREPROCESSING_VERSION):
        current = {r.exercise_id: content_sha256(r) for r in ROWS}
        return {i: current[i] for i in self._vectors} if model == _FixedQueryEmbedder.model else {}


async def test_a_lexical_match_never_outranks_a_closer_meaning_match():
    """Measured 2026-10-05, text-embedding-3-small over the 2,461 rows, 44 needs judged blind: equal-weight RRF put
    a row both arms list (mid vector rank + any lexical rank) above the vector arm's first row whenever the lexical
    arm missed that row ("walking with a walking aid": vector rank 1 -> fused rank 12). Hit@1 39/44 vector-only,
    32/44 fused; no variant beat vector-only at any k. The meaning ranking orders; lexical rows follow it."""
    vectors = {"C_CALF_001": [1.0, 0.0], "A_SIT_STAND_001": [0.9, 0.44], "B_STAIR_001": [0.6, 0.8],
               "D_WALK_001": [0.0, 1.0]}
    service = RegistryRetrievalService(
        rows=StaticRegistryRowSource(ROWS), vectors=_FixedVectors(vectors), embedder=_FixedQueryEmbedder(),
        top_k=4, run_sync=_sync)
    result = await service.retrieve(["stair negotiation"])  # the lexical arm lists B_STAIR_001 only
    assert result.audit["vector_state"] == "searched"
    assert [c.exercise_id for c in result.needs[0].candidates] == [
        "C_CALF_001", "A_SIT_STAND_001", "B_STAIR_001", "D_WALK_001"]
    assert result.needs[0].candidates[2].provenance == ("vector", "lexical")
    # REG-1 (7667c96) groups the fused ranking by condition_fit; these rows record no conditions, so the
    # meaning order above is unchanged and only the audit name of the method gained its last stage.
    assert result.audit["ranking"]["method"] == "exact_identity_then_vector_cosine_then_lexical_by_condition_fit"


async def test_a_lexical_row_without_a_stored_vector_still_follows_the_vector_ranking():
    vectors = {"C_CALF_001": [1.0, 0.0], "A_SIT_STAND_001": [0.9, 0.44]}
    service = RegistryRetrievalService(
        rows=StaticRegistryRowSource(ROWS), vectors=_FixedVectors(vectors), embedder=_FixedQueryEmbedder(),
        top_k=3, run_sync=_sync)
    result = await service.retrieve(["stair negotiation"])
    assert [c.exercise_id for c in result.needs[0].candidates] == ["C_CALF_001", "A_SIT_STAND_001", "B_STAIR_001"]
    assert result.needs[0].candidates[2].provenance == ("lexical",)


class _DatabaseRankingVectors(_Vectors):
    """A store that compares document versions and ranks where the vectors live (PostgreSQL in production).

    It never hands over a vector or the stored hashes: the service sends the document hash it read for each
    eligible row, and the store answers with counts (coverage) and with a ranking over exactly the rows whose
    stored vector was embedded from that document (rank), in one statement each."""

    def __init__(self, model, rows, *, can_rank=True):
        super().__init__(model, rows)
        self.can_rank = can_rank
        self.rank_calls: list[dict] = []
        self.full_reads = 0
        self.hash_reads = 0
        self.changed_after_coverage: dict[str, str] = {}

    def vectors(self, *, model, version=PREPROCESSING_VERSION):
        self.full_reads += 1
        if self.can_rank:
            raise AssertionError("a store that ranks in the database must never be asked for every vector")
        return super().vectors(model=model, version=version)

    def stored_hashes(self, *, model, version=PREPROCESSING_VERSION):
        self.hash_reads += 1
        if self.can_rank:
            raise AssertionError("a store that compares versions in the database never transfers its hashes")
        return super().stored_hashes(model=model, version=version)

    def coverage(self, *, model, version, expected):
        if not self.can_rank:
            return None
        stored = super().stored_hashes(model=model, version=version)
        current = sum(1 for i, h in expected.items() if stored.get(i) == h)
        present = sum(1 for i in expected if i in stored)
        return {"current": current, "stale": present - current, "missing": len(expected) - present}

    def rank(self, *, model, version, expected, query_vectors, depth):
        from app.features.plan_generation.infrastructure.registry_retrieval import _exact_cosine

        self.rank_calls.append({"expected": dict(expected), "queries": len(query_vectors), "depth": depth})
        if not self.can_rank:
            return None
        stored = super().stored_hashes(model=model, version=version)
        stored = {**stored, **self.changed_after_coverage}  # a refresh between coverage and ranking
        ids = [i for i, h in expected.items() if stored.get(i) == h]
        names = [f"q{i}" for i in range(len(query_vectors))]
        vectors = super().vectors(model=model, version=version)
        present = sum(1 for i in expected if i in stored)  # the partition of this same read
        return [ranking[:depth] for ranking in _exact_cosine(ids, vectors, names, query_vectors)], {
            "current": len(ids), "stale": present - len(ids), "missing": len(expected) - present}


async def test_a_store_that_ranks_in_the_database_never_transfers_vectors_or_hashes():
    """Staging 2026-10-09 (e6fb709): each retrieval read all 2,461 stored vectors (45 MB of pgvector text,
    vectors_read_ms 479 live; 183-228 MB traced Python peak per read) and, separately, every stored hash, to
    rank 50 per need in the process. The store compares versions and ranks by exact cosine where the vectors
    are; the service sends only the document hashes it read and the query vectors; the ranking is unchanged."""
    embedder = _RecordingEmbedder()
    plain = await _service(embedder, top_k=4).retrieve(["stair negotiation", "walking at home"])
    store = _DatabaseRankingVectors(embedder.model, ROWS)
    service = RegistryRetrievalService(rows=StaticRegistryRowSource(ROWS), vectors=store, embedder=_RecordingEmbedder(),
                                       top_k=4, run_sync=_sync)
    ranked = await service.retrieve(["stair negotiation", "walking at home"])
    assert ranked.audit["vector_state"] == "searched" and store.full_reads == 0 and store.hash_reads == 0
    assert ranked.audit["vector_ranking"] == "database_exact_cosine"
    assert [[c.exercise_id for c in n.candidates] for n in ranked.needs] == [
        [c.exercise_id for c in n.candidates] for n in plain.needs]
    assert [[c.vector_cosine for c in n.candidates] for n in ranked.needs] == [
        [c.vector_cosine for c in n.candidates] for n in plain.needs]
    # One ranking request for the retrieval, keyed by the document versions this retrieval read.
    assert len(store.rank_calls) == 1 and store.rank_calls[0]["queries"] == 2
    assert store.rank_calls[0]["expected"] == {r.exercise_id: content_sha256(r) for r in ROWS}


async def test_ranking_never_includes_an_ineligible_or_stale_row():
    edited = [*ROWS[:3], _row("D_WALK_001", "Home Walking Program (edited)", instruction_languages=frozenset({"en"}))]
    store = _DatabaseRankingVectors(_RecordingEmbedder().model, ROWS)  # D_WALK's vector is of the old document
    service = RegistryRetrievalService(rows=StaticRegistryRowSource(edited), vectors=store, embedder=_RecordingEmbedder(),
                                       top_k=4, run_sync=_sync)
    result = await service.retrieve(["walking"], eligibility=RetrievalEligibility(exclude_ids=frozenset({"B_STAIR_001"})))
    assert sorted(store.rank_calls[0]["expected"]) == ["A_SIT_STAND_001", "C_CALF_001", "D_WALK_001"]
    ranked = {c.exercise_id for c in result.needs[0].candidates if c.vector_rank}
    assert ranked <= {"A_SIT_STAND_001", "C_CALF_001"}
    assert result.audit["rows_with_stale_vector"] == 1 and result.audit["vector_state"] == "searched_partial"


async def test_a_vector_refreshed_between_coverage_and_ranking_is_never_ranked_against_another_version():
    """One consistent versioned read: the ranking statement itself admits only vectors embedded from the
    document this retrieval read, so a refresh in between can never pair a new vector with an old row."""
    store = _DatabaseRankingVectors(_RecordingEmbedder().model, ROWS)
    store.changed_after_coverage = {"C_CALF_001": "f" * 64}
    service = RegistryRetrievalService(rows=StaticRegistryRowSource(ROWS), vectors=store, embedder=_RecordingEmbedder(),
                                       top_k=4, run_sync=_sync)
    result = await service.retrieve(["calf stretch"])
    assert "C_CALF_001" not in {c.exercise_id for c in result.needs[0].candidates if c.vector_rank}
    # The audit states what the ranking statement actually ranked, not the earlier count.
    assert result.audit["rows_with_vectors"] == 3 and result.audit["vector_state"] == "searched_partial"


async def test_a_store_that_cannot_rank_keeps_the_exact_process_ranking():
    """No pgvector column (a real[] deployment) or no database: the exact in-process cosine still ranks."""
    embedder = _RecordingEmbedder()
    plain = await _service(embedder, top_k=4).retrieve(["stair negotiation"])
    store = _DatabaseRankingVectors(embedder.model, ROWS, can_rank=False)
    service = RegistryRetrievalService(rows=StaticRegistryRowSource(ROWS), vectors=store, embedder=_RecordingEmbedder(),
                                       top_k=4, run_sync=_sync)
    result = await service.retrieve(["stair negotiation"])
    assert result.audit["vector_ranking"] == "process_exact_cosine" and store.full_reads == 1
    assert [c.exercise_id for c in result.needs[0].candidates] == [c.exercise_id for c in plain.needs[0].candidates]


async def test_no_current_vector_means_no_ranking_request_and_no_query_embedding():
    embedder = _RecordingEmbedder()
    store = _DatabaseRankingVectors("other-model", ROWS)
    service = RegistryRetrievalService(rows=StaticRegistryRowSource(ROWS), vectors=store, embedder=embedder,
                                       top_k=2, run_sync=_sync)
    result = await service.retrieve(["stair"])
    assert result.audit["vector_state"] == "no_stored_vectors_for_model"
    assert embedder.sent == [] and store.rank_calls == [] and store.full_reads == 0


def test_reciprocal_rank_fusion_rewards_agreement():
    scores = reciprocal_rank_fusion([["a", "b", "c"], ["b", "a", "d"]], k=60)
    assert scores["a"] == scores["b"] > scores["c"] == scores["d"]


async def test_need_count_is_bounded():
    from app.features.plan_generation.infrastructure.registry_retrieval import MAX_NEEDS

    result = await _service(None).retrieve(["stair"] * (MAX_NEEDS + 3))
    assert len(result.needs) == MAX_NEEDS and result.audit["needs_dropped_over_limit"] == 3


# ── acceptance evaluation (offline) ──────────────────────────────────────


def test_acceptance_ids_are_registry_rows():
    import csv

    with (ROOT / "data/registry-import/exercise_registry_v5_2461.csv").open(encoding="utf-8-sig", newline="") as fh:
        ids = {r["ExerciseID"] for r in csv.DictReader(fh)}
    from scripts.registry_retrieval_eval import acceptance

    cases = acceptance()
    assert len(cases) == 7
    assert {i for c in cases for i in c["acceptable_ids"]} <= ids
    from scripts.registry_retrieval_eval import judged

    graded = judged()
    assert len(graded) == 44 and all(c["relevant"] for c in graded)
    assert {i for c in graded for i in (*c["relevant"], *c["borderline"])} <= ids
    assert not any(set(c["relevant"]) & set(c["borderline"]) for c in graded)


def test_benchmark_labels_are_registry_rows_in_five_input_forms():
    """The 2026-10-09 benchmark (scripts/registry_retrieval_benchmark.py) stays measurable: every judged id is
    a registry row, a row is never both relevant and contraindicated for a need, and every need carries the
    English-master query and the same need in en/ru/uz-Latn/uz-Cyrl."""
    import csv

    with (ROOT / "data/registry-import/exercise_registry_v5_2461.csv").open(encoding="utf-8-sig", newline="") as fh:
        ids = {r["ExerciseID"] for r in csv.DictReader(fh)}
    fixture = ROOT / "tests/fixtures/registry_retrieval_benchmark_2026-10-09.json"
    needs = json.loads(fixture.read_text(encoding="utf-8"))["needs"]
    assert len(needs) == 50 and len({n["id"] for n in needs}) == 50
    for need in needs:
        assert all(need[form].strip() for form in ("norm", "en", "ru", "uz", "uzc"))
        assert set(need["rel2"]) | set(need["rel1"]) | set(need["ci"]) <= ids
        assert not (set(need["rel2"]) | set(need["rel1"])) & set(need["ci"])
    assert sum(1 for n in needs if not (n["rel2"] or n["rel1"])) == 3  # genuinely absent from the registry


def test_recall_at_k_lexical_pool_versus_hybrid(capsys):
    """Measures recall@k on the acceptance set; prints the report.

    pool_for (today) offers no acceptable row for a need given alone, and at
    most three of seven with every specialty in scope. The fixture hybrid is
    plumbing only; REGISTRY_RETRIEVAL_VECTORS=<file> adds real embeddings.
    """
    from scripts.registry_retrieval_eval import evaluate

    vectors = os.environ.get("REGISTRY_RETRIEVAL_VECTORS")
    report = evaluate(vectors_path=Path(vectors) if vectors else None)
    with capsys.disabled():
        print("\nregistry retrieval recall:", json.dumps(report, indent=1))
    assert report["registry_rows"] == 2461 and report["needs"] == 7
    assert report["pool_for_need_alone"]["recall@40"] == 0.0
    assert report["pool_for_all_specialties_in_scope"]["recall@40"] <= round(3 / 7, 4)
    assert report["hybrid_fixture"]["vector_state"] == "searched"
    assert report["hybrid_fixture"]["recall@40"] >= report["pool_for_all_specialties_in_scope"]["recall@40"]
    if vectors:
        assert isinstance(report["hybrid_real"], dict) and "recall@5" in report["hybrid_real"]
        # 44 blind-judged needs: the engine's ranking never trails equal-weight RRF of the same arms
        # (measured 2026-10-05: hit@1 39 vs 32, hit@3 43 vs 40, hit@5 43 vs 42, hit@10 44 vs 43).
        graded = report["judged_needs"]
        for k in report["k"]:
            assert graded["engine_real"]["strict"][f"hit@{k}"] >= graded["rrf_equal_same_arms"]["strict"][f"hit@{k}"]
        assert graded["engine_real"]["strict"]["hit@5"] >= 43
    # SPEC-ORCHESTRATOR: the WIRED path (Call 1 needs -> retrieve_registry_by_need, plan
    # language en, no embedding provider) is the service's lexical arm, unchanged by the wiring.
    wired = report["wired_registry_by_need_lexical_en"]
    assert wired["vector_state"] == "not_configured"
    assert wired["first_acceptable_rank"] == report["hybrid_lexical_arm_only"]["first_acceptable_rank"]
    assert wired["recall@40"] >= report["pool_for_all_specialties_in_scope"]["recall@40"]


# ── migration ────────────────────────────────────────────────────────────

_MIGRATION = ROOT / "alembic/versions/v1180_registry_semantic_retrieval.py"


def _migration(connection):
    spec = importlib.util.spec_from_file_location("v1180", _MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.op = Operations(MigrationContext.configure(connection))
    return module


def test_one_alembic_head_and_v1180_is_on_its_chain():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory(str(ROOT / "alembic"))
    assert len(script.get_heads()) == 1
    chain = {r.revision for r in script.walk_revisions()}
    assert "v1180_registry_semantic_retrieval" in chain
    assert script.get_revision("v1180_registry_semantic_retrieval").down_revision == "v1173_plan_job_schema_hygiene"


def test_migration_upgrade_is_idempotent_and_downgrade_removes_both_tables():
    sqlite = create_engine("sqlite://")
    try:
        with sqlite.begin() as connection:
            migration = _migration(connection)
            for _ in range(2):
                migration.upgrade()
                tables = set(inspect(connection).get_table_names())
                assert {"exercise_registry_embedding", "retrieval_embedding_calls"} <= tables
            columns = {c["name"] for c in inspect(connection).get_columns("exercise_registry_embedding")}
            assert columns == {c.name for c in ExerciseRegistryEmbedding.__table__.columns}
            ledger = {c["name"] for c in inspect(connection).get_columns("retrieval_embedding_calls")}
            # Columns a LATER migration adds (v1206: the build identity) are
            # not this migration's; it stays immutable.
            later = {"engine_commit", "image_id"}
            assert ledger == {c.name for c in RetrievalEmbeddingCall.__table__.columns} - later
            migration.downgrade()
            tables = set(inspect(connection).get_table_names())
            assert not ({"exercise_registry_embedding", "retrieval_embedding_calls"} & tables)
            migration.downgrade()  # a second downgrade changes nothing
    finally:
        sqlite.dispose()


# ── PostgreSQL gate (pending: no PostgreSQL in this environment) ─────────


@pytest.mark.skipif(not PG, reason="PG gate pending: needs TEST_DATABASE_URL (pgvector column and exercise_library ARRAY rows)")
async def test_pg_vector_column_round_trips_through_the_store(ledger_tables):
    store = RegistryVectorStore()
    store.upsert([("PG_ROW_001", "a" * 64, [0.25, -0.5, 1.0])], model="pg-test")
    assert store.vectors(model="pg-test") == {"PG_ROW_001": [0.25, -0.5, 1.0]}
    # IA-05: one statement returns each vector with the hash it was embedded from.
    assert store.snapshot(model="pg-test") == ({"PG_ROW_001": [0.25, -0.5, 1.0]}, {"PG_ROW_001": "a" * 64})


def _pg_rank_rows():
    """Vectors with exact cosine ties and ids whose locale collation differs from code-point order."""
    import math

    base = {
        "PG_RANK_B": [1.0, 0.0, 0.0, 0.0], "PG_RANK_A_2": [1.0, 0.0, 0.0, 0.0], "PG_RANK_A2": [1.0, 0.0, 0.0, 0.0],
        "PG_RANK_a1": [0.8, 0.6, 0.0, 0.0], "PG_RANK_C": [0.0, 1.0, 0.0, 0.0], "PG_RANK_D": [-1.0, 0.0, 0.0, 0.0],
        "PG_RANK_E": [0.3, 0.3, 0.9, 0.1], "PG_RANK_F": [2.0, 0.0, 0.0, 0.0],  # unnormalised: cosine, not dot
    }
    for i in range(40):
        base[f"PG_RANK_N{i:02d}"] = [math.cos(i / 7), math.sin(i / 7), (i % 5) / 5, 0.25]
    return base


@pytest.mark.skipif(not PG, reason="PG gate: needs TEST_DATABASE_URL with pgvector")
async def test_pg_store_ranks_by_exact_cosine_in_postgres_like_the_process(ledger_tables):
    from app.features.plan_generation.infrastructure.registry_retrieval import _exact_cosine

    vectors = _pg_rank_rows()
    store = RegistryVectorStore()
    store.upsert([(i, "h" * 64, v) for i, v in vectors.items()], model="pg-rank")
    store.upsert([("PG_RANK_E", "e" * 64, vectors["PG_RANK_E"])], model="pg-rank")  # a newer document version
    # PG_RANK_N03 is ineligible (absent); PG_RANK_E was read at an older version; PG_RANK_Z has no vector.
    expected = {i: "h" * 64 for i in vectors if i != "PG_RANK_N03"} | {"PG_RANK_Z": "h" * 64}
    assert store.coverage(model="pg-rank", version=PREPROCESSING_VERSION, expected=expected) == {
        "current": len(vectors) - 2, "stale": 1, "missing": 1}
    queries = [[1.0, 0.0, 0.0, 0.0], [0.2, 0.9, 0.1, 0.0], [0.5, 0.5, 0.5, 0.5]]
    ranked, partition = store.rank(model="pg-rank", version=PREPROCESSING_VERSION, expected=expected,
                                   query_vectors=queries, depth=12)
    ids = sorted(set(vectors) - {"PG_RANK_N03", "PG_RANK_E"})
    want = _exact_cosine(ids, store.vectors(model="pg-rank"), ["q0", "q1", "q2"], queries)
    # The ranking read states its own partition (A2): the same rows the coverage count names.
    assert partition == {"current": len(ids), "stale": 1, "missing": 1} and len(ranked) == 3
    for got, exact in zip(ranked, want):
        assert [i for i, _ in got] == [i for i, _ in exact[:12]]
        assert all(abs(a - b) < 1e-5 for (_, a), (_, b) in zip(got, exact))
    assert not {"PG_RANK_N03", "PG_RANK_E"} & {i for got in ranked for i, _ in got}
    # Exact ties resolve by exercise_id in code-point order, as the process does (never by locale collation).
    assert [i for i, _ in ranked[0][:4]] == ["PG_RANK_A2", "PG_RANK_A_2", "PG_RANK_B", "PG_RANK_F"]
    with pytest.raises(ValueError):
        store.rank(model="pg-rank", version=PREPROCESSING_VERSION, expected=expected, query_vectors=[[1.0, 0.0]], depth=5)
    assert store.rank(model="pg-rank", version=PREPROCESSING_VERSION, expected={}, query_vectors=queries,
                      depth=5) == ([[], [], []], {"current": 0, "stale": 0, "missing": 0})


@pytest.mark.skipif(not PG, reason="PG gate: needs TEST_DATABASE_URL with pgvector")
async def test_pg_retrieval_never_transfers_the_vector_table_or_its_hashes(ledger_tables, monkeypatch):
    """Recurrence guard: on a pgvector column a retrieval sends document versions and query vectors and reads
    counts and a ranking; it never reads every vector or every stored hash."""
    fixture = FixtureEmbeddingProvider(dims=64)
    store = RegistryVectorStore()
    store.upsert([(r.exercise_id, content_sha256(r), fixture.vector(search_document(r))) for r in ROWS],
                 model=fixture.model)
    plain = await RegistryRetrievalService(
        rows=StaticRegistryRowSource(ROWS), vectors=_Vectors(fixture.model, ROWS), embedder=_RecordingEmbedder(),
        top_k=4, run_sync=_sync).retrieve(["stair negotiation"])

    def refuse(*_a, **_k):
        raise AssertionError("retrieval transferred the whole vector table or its hashes")

    monkeypatch.setattr(store, "vectors", refuse)
    monkeypatch.setattr(store, "stored_hashes", refuse)
    result = await RegistryRetrievalService(
        rows=StaticRegistryRowSource(ROWS), vectors=store, embedder=_RecordingEmbedder(), top_k=4,
        run_sync=_sync).retrieve(["stair negotiation"])
    assert result.audit["vector_state"] == "searched" and result.audit["vector_ranking"] == "database_exact_cosine"
    assert [c.exercise_id for c in result.needs[0].candidates] == [c.exercise_id for c in plain.needs[0].candidates]


@pytest.mark.skipif(not PG, reason="PG gate pending: needs TEST_DATABASE_URL with exercise_library rows")
async def test_pg_sql_row_source_reads_only_offerable_rows():
    from app.features.plan_generation.infrastructure.registry_search_document import SqlRegistryRowSource
    from app.models.exercise_library import ExerciseLibrary

    with SessionLocal() as db:
        db.add_all([
            ExerciseLibrary(exercise_id="PG_OFFER_001", canonical_name="Offered", specialty="msk",
                            body_system="X", body_region="KNEE", is_active=True, approval_status="approved",
                            display_name={"en": "Offered"}, instructions={"en": "Do it."}),
            ExerciseLibrary(exercise_id="PG_HIDDEN_001", canonical_name="Hidden", specialty="msk",
                            body_system="X", body_region="KNEE", is_active=True, approval_status=None),
        ])
        db.commit()
        rows = await SqlRegistryRowSource(db).rows()
    assert [r.exercise_id for r in rows] == ["PG_OFFER_001"]
    assert rows[0].instruction_languages == frozenset({"en"})
