"""Exact registry identities do not need purchased semantic interpretation."""

from app.features.plan_generation.infrastructure.registry_search_document import (
    RegistrySearchRow,
    StaticRegistryRowSource,
    content_sha256,
)
from app.features.plan_generation.infrastructure.registry_retrieval import (
    RegistryRetrievalService,
    RetrievalEligibility,
)
from tests.fixture_schema import create_tables

ROWS = [
    RegistrySearchRow(
        "EX-A",
        "Chair stand",
        names={"ru": "Вставание со стула"},
        aliases=("Sit to stand",),
        instruction_languages=frozenset({"en", "ru"}),
    ),
    RegistrySearchRow("EX-B", "Heel raise", instruction_languages=frozenset({"en"})),
]


class Embedder:
    model = "fixture-only"

    def __init__(self):
        self.sent = []

    async def embed(self, texts, *, purpose):
        self.sent.append(texts)
        return [[0.0, 1.0] for _ in texts]


class Vectors:
    def vectors(self, **kwargs):
        return {"EX-A": [1.0, 0.0], "EX-B": [0.0, 1.0]}

    def stored_hashes(self, **kwargs):
        return {row.exercise_id: content_sha256(row) for row in ROWS}


async def run_sync(fn):
    return fn()


def service(rows=None):
    embedder = Embedder()
    return RegistryRetrievalService(
        rows=rows or StaticRegistryRowSource(ROWS),
        top_k=2,
        vectors=Vectors(),
        embedder=embedder,
        run_sync=run_sync,
    ), embedder


async def test_exact_ids_use_batched_lookup_without_full_registry_or_vectors():
    class ExactSource:
        def __init__(self):
            self.lookups = []

        async def by_ids(self, identifiers):
            self.lookups.append(identifiers)
            return [row for row in ROWS if row.exercise_id in identifiers]

        async def rows(self):
            raise AssertionError("Exact IDs must not load the complete registry")

    source = ExactSource()
    lookup, embedder = service(source)
    result = await lookup.retrieve(["EX-A", "EX-B"])
    assert source.lookups == [["EX-A", "EX-B"]]
    assert embedder.sent == []
    assert [n.candidates[0].exercise_id for n in result.needs] == ["EX-A", "EX-B"]
    assert result.audit["vector_state"] == "not_needed_exact_identity"
    assert result.audit["vector_index_inspected"] is False
    assert result.audit["rows_without_vector"] is None
    assert [row["lookup_route"] for row in result.audit["per_need"]] == ["exact_id", "exact_id"]


async def test_complete_maintained_name_and_alias_precede_unrelated_vector_ranking():
    """REWRITTEN for FIT-1 (staging hip 092c21f0 chair_transfer): a maintained-name match used to skip the
    embedding and collapse the offer to that one row; it is now ranked by meaning so that
    alternatives fill the need. Only a stored id is resolved without an embedding."""
    lookup, embedder = service()
    result = await lookup.retrieve(["  chair   STAND ", "Вставание со стула", "Sit to stand"])
    assert embedder.sent == [["chair STAND", "Вставание со стула", "Sit to stand"]]
    # The named row still leads although the meaning ranking prefers EX-B; EX-B follows as the alternative.
    assert [[c.exercise_id for c in n.candidates] for n in result.needs] == [["EX-A", "EX-B"]] * 3
    assert result.audit["clinical_fit_assessed"] is False


async def test_only_stored_ids_skip_the_embedding_and_original_positions_survive():
    """REWRITTEN for FIT-1 (staging hip 092c21f0 chair_transfer): a maintained-name match used to skip the
    embedding and collapse the offer to that one row; it is now ranked by meaning so that
    alternatives fill the need. Only a stored id is resolved without an embedding."""
    lookup, embedder = service()
    result = await lookup.retrieve(["EX-A", "functional movement with assistance", "Heel raise"])
    assert embedder.sent == [["functional movement with assistance", "Heel raise"]]
    assert [n.need_index for n in result.needs] == [0, 1, 2]
    assert [n.candidates[0].exercise_id for n in result.needs] == ["EX-A", "EX-B", "EX-B"]
    assert result.audit["embedding_queries"] == 2


async def test_identity_lookup_cannot_bypass_source_language_or_exclusion():
    lookup, embedder = service()
    result = await lookup.retrieve(
        ["EX-B", "Heel raise"],
        eligibility=RetrievalEligibility(plan_language="ru", exclude_ids=frozenset({"EX-B"})),
    )
    assert embedder.sent == [["EX-B", "Heel raise"]]
    assert all(c.exercise_id != "EX-B" for n in result.needs for c in n.candidates)


async def test_no_false_degraded_search_warning_for_intentional_exact_lookup():
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        retrieval_condition_findings,
    )

    lookup, _ = service()
    result = await lookup.retrieve(["Chair stand"])
    assert retrieval_condition_findings(result.audit) == []


async def test_wired_need_identity_restrictions_and_no_degradation_are_preserved(monkeypatch):
    from app.features.plan_generation.infrastructure.registry_retrieval import (
        retrieve_registry_by_need,
    )
    from app.features.plan_generation.application import operator_alert as alerts

    captured = []
    monkeypatch.setattr(alerts, "operator_alert", lambda *args, **kwargs: captured.append(args))
    lookup, embedder = service()

    async def load(ids):
        return {key: object() for key in ids}

    needs = [
        {
            "need_id": "n1/c1",
            "parent_need_id": "n1",
            "component_id": "c1",
            "query": "EX-A",
            "origin_ids": ["fact-1"],
            "restrictions": [{"source_id": "fact-1", "text": "Case restriction"}],
        }
    ]
    result = await retrieve_registry_by_need(
        lookup, needs, plan_language="en", load_rows=load, provider_state="disabled"
    )
    assert captured == []
    assert embedder.sent == []
    assert result["needs"][0]["origin_ids"] == ["fact-1"]
    assert result["needs"][0]["restrictions"] == needs[0]["restrictions"]
    # REG-1: each candidate states its condition fit; no case keys were given.
    assert result["needs"][0]["candidates"] == [{"exercise_id": "EX-A", "rank": 1, "condition_fit": "not_assessed"}]
    assert result["audit"]["per_need"][0]["lookup_route"] == "exact_id"


def test_retrieval_algorithm_contract_invalidates_older_checkpoint_identity(monkeypatch):
    from app.features.plan_generation.infrastructure import candidate_checkpoint as checkpoint
    from app.features.plan_generation.infrastructure import registry_retrieval as retrieval

    original = checkpoint.candidate_contract_hash()
    monkeypatch.setattr(retrieval, "RETRIEVAL_CONTRACT_VERSION", "changed-fixture-only")
    assert checkpoint.candidate_contract_hash() != original


async def test_pg_exact_id_adapter_uses_bounded_sql_and_offerable_rows_only():
    import os
    from uuid import uuid4
    import pytest
    from sqlalchemy import create_engine, text, event
    from sqlalchemy.orm import Session
    from app.models.exercise_library import ExerciseLibrary
    from app.features.plan_generation.infrastructure.registry_search_document import (
        SqlRegistryRowSource,
    )

    from tests.conftest import assert_safe_destructive_target

    # The gate's own disposable database (one variable, TEST_DATABASE_URL). A
    # private REGISTRY_LOOKUP_TEST_DATABASE_URL was never set by any gate, so
    # this PostgreSQL proof had been skipped since 31631c6. Everything below
    # runs in a throwaway schema inside a transaction that is rolled back.
    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("disposable PostgreSQL TEST_DATABASE_URL required")
    engine = create_engine(url)
    assert_safe_destructive_target(engine)
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            schema = "registry_lookup_test_" + uuid4().hex
            connection.execute(text(f"create schema {schema}"))
            connection.execute(text(f"set local search_path to {schema}"))
            create_tables(connection, ExerciseLibrary)
            with Session(
                bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
            ) as db:
                for identity, active, approval in (
                    ("EX-A", True, "approved"),
                    ("EX-B", True, "approved"),
                    ("EX-H", True, None),
                    ("EX-I", False, "approved"),
                ):
                    db.add(
                        ExerciseLibrary(
                            exercise_id=identity,
                            canonical_name=identity,
                            specialty="fixture",
                            body_system="fixture",
                            is_active=active,
                            approval_status=approval,
                            display_name={"en": identity},
                            instructions={"en": "Stored reviewed text"},
                        )
                    )
                db.commit()
                queries = []

                def capture(conn, cursor, statement, parameters, context, executemany):
                    if statement.lstrip().upper().startswith("SELECT"):
                        queries.append(statement)

                event.listen(connection, "before_cursor_execute", capture)
                try:
                    source = SqlRegistryRowSource(db)
                    exact = await source.by_ids(["EX-A", "EX-H", "EX-I"])
                    assert [row.exercise_id for row in exact] == ["EX-A"]
                    assert len(queries) == 1 and "exercise_library.exercise_id IN" in queries[0]
                    queries.clear()
                    lookup, embedder = service(source)
                    result = await lookup.retrieve(["EX-A"])
                    assert result.candidate_ids() == ["EX-A"]
                    assert len(queries) == 1 and "exercise_library.exercise_id IN" in queries[0]
                    assert embedder.sent == []
                finally:
                    event.remove(connection, "before_cursor_execute", capture)
        finally:
            transaction.rollback()
    engine.dispose()


async def test_unresolved_embedding_failure_preserves_exact_matches_and_lexical_fallback():
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        retrieval_condition_findings,
    )

    lookup, embedder = service()

    async def fail(texts, *, purpose):
        embedder.sent.append(texts)
        raise RuntimeError("fixture provider unavailable")

    embedder.embed = fail
    result = await lookup.retrieve(["EX-A", "heel movement training"])
    assert embedder.sent == [["heel movement training"]]
    assert result.needs[0].candidates[0].exercise_id == "EX-A"
    assert result.needs[1].candidates[0].exercise_id == "EX-B"
    assert result.audit["vector_state"] == "unavailable:RuntimeError"
    assert retrieval_condition_findings(result.audit)
