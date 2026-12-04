"""A running generation never leaves a pooled connection idle in transaction
(durability review F2, A-DB-1). pg_stat_activity is the witness."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text

from app.db.database import SessionLocal
from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from app.features.plan_generation.jobs.worker import _claimed_attempt_no
from app.models.exercise_library import ExerciseLibrary
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in TEST_URL,
        reason="pg_stat_activity is a PostgreSQL view; set TEST_DATABASE_URL",
    ),
]


@pytest.fixture
def observer():
    engine = create_engine(TEST_URL, future=True, isolation_level="AUTOCOMMIT")
    yield engine
    engine.dispose()


def _idle_in_transaction(observer) -> list[int]:
    with observer.connect() as connection:
        return [
            row[0]
            for row in connection.execute(
                text(
                    "SELECT pid FROM pg_stat_activity WHERE datname = current_database() "
                    "AND state = 'idle in transaction' AND pid <> pg_backend_pid()"
                )
            )
        ]


@pytest.fixture
def seeded():
    with SessionLocal() as db:
        seed(db, clinics=[1], users=[7])
        db.add_all(
            [
                ExerciseLibrary(
                    exercise_id="IDLE_MSK_KNEE_1",
                    canonical_name="Knee extension",
                    specialty="msk",
                    is_active=True, approval_status="approved",
                    body_region="knee",
                    applicable_conditions=["knee"],
                    video_status="placeholder",
                ),
                ExerciseLibrary(
                    exercise_id="IDLE_GENERIC_KNEE_1",
                    canonical_name="Generic knee mobility",
                    specialty="generic",
                    is_active=True, approval_status="approved",
                    body_region="knee",
                    applicable_conditions=["knee"],
                    video_status="placeholder",
                ),
                PlanGenerationJob(
                    id="idle-job",
                    doctor_id=7,
                    clinic_id=1,
                    request_payload={},
                    request_hash="idle",
                    status="running",
                    attempt_count=1,
                ),
            ]
        )
        db.commit()
    yield


@pytest.mark.asyncio
async def test_the_job_session_is_never_idle_in_transaction_between_operations(seeded, observer):
    db = SessionLocal()
    try:
        repo = SqlExerciseRepo(db)
        assert (await repo.vocabulary()).specialties
        assert _idle_in_transaction(observer) == []
        assert await repo.pool_for(specialties=["msk"], condition_keywords=["knee"], limit=5)
        assert _idle_in_transaction(observer) == []
        assert await _claimed_attempt_no(db, "idle-job") == 1
        assert _idle_in_transaction(observer) == []
    finally:
        db.close()


@pytest.mark.asyncio
async def test_no_connection_is_idle_in_transaction_while_a_layer_is_in_flight(
    seeded, observer, monkeypatch
):
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_recovery import (
        CandidateRecoveryProvider,
    )
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        CheckpointEvidenceRetriever,
        CheckpointExerciseRepo,
    )
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint, no_sleep
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    provider = SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS))
    samples: list[tuple[str, list[int]]] = []

    class SamplesWhileInFlight:
        async def call_with_tool(self, req):
            samples.append((req.generation_stage, _idle_in_transaction(observer)))
            return await provider.call_with_tool(req)

    store = MemoryCheckpoint()
    job_db = SessionLocal()
    try:
        pipeline = CandidatePipeline(
            llm=CandidateRecoveryProvider(SamplesWhileInFlight(), store, sleep=no_sleep),
            evidence_retriever=CheckpointEvidenceRetriever(BenchEvidence(), store),
            exercise_repo=CheckpointExerciseRepo(SqlExerciseRepo(job_db), store),
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
            provider_name="bench",
        )
        await pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    finally:
        job_db.close()

    stages = [stage for stage, _ in samples]
    # The registry reads happen after layer 1 and before authoring
    # (candidate_pipeline.py:3892, :3913), so the authoring sample is the one
    # that catches a registry read left open.
    assert "author_grounded_rehabilitation_plan" in stages, (
        f"the run stopped before authoring: {stages}"
    )
    assert all(pids == [] for _, pids in samples), samples
