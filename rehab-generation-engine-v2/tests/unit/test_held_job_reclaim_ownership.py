"""A held job's next attempt may be claimed by any worker (staging 05d9d0e9, 2026-10-09).

LIVE: staging job 05d9d0e9 (engine e6fb709c) was held SOURCE_PERMISSION_REQUIRED
by worker ...:13, went back to the queue (`waiting_for_ai_service`), and its next
attempt was claimed by worker ...:12. Every condition record after that logged
`generation_contract_violated violations=['multiple_workers:...12...,...13...']`
at ERROR, although no two workers ever held the job at once: the wait released
the claim (status queued, worker_id NULL) before the second claim.

`generation_condition` already treats a wait as the start of a new attempt chain
for the call contract ("exactly like a doctor's retry"); its ownership rule split
only on a doctor's retry, so the same wait was a boundary for one rule and not
for the other. These tests pin ONE episode definition for both rules, and keep
the real invariant: two claimants inside one attempt chain are still a violation.

The second half: the claim LOSER of a two-process race computed and logged the
job's condition record (from its `finally`), for a job it never ran, mid-flight
of the winner. The logged ERROR above came from the loser. A process states the
condition only of an attempt it actually claimed.
"""

from __future__ import annotations

import asyncio
import logging

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.application.generation_condition import generation_condition
from tests.fixture_schema import create_tables

JOB = "held-reclaim-job-000000000000000001"


@pytest.fixture
def db():
    import app.models  # noqa: F401
    from app.models.llm_usage_log import LLMUsageLog
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [
            PlanGenerationJob.__table__,
            LLMUsageLog.__table__,
            PlanGenerationCall.__table__,
            PlanGenerationEvent.__table__,
        ],
    )
    with sessionmaker(bind=engine)() as session:
        session.add(
            PlanGenerationJob(
                id=JOB, doctor_id=1, clinic_id=1, request_hash="h",
                request_payload={}, status="running", attempt_count=1,
            )
        )
        session.commit()
        yield session
    engine.dispose()


def _claimed_by(db, worker: str) -> None:
    """The event `SqlJobRepo.mark_running` writes with a successful claim."""
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    row = db.get(PlanGenerationJob, JOB)
    row.status, row.worker_id = "running", worker
    db.add(PlanGenerationEvent(job_id=JOB, from_state="queued", to_state="running",
                               event_type="claimed", meta={"worker_id": worker}))
    db.commit()


def _held(db) -> None:
    """The production hold: the real wait transition, as `hold_for_operator` makes it."""
    from app.features.plan_generation.jobs.ai_service_wait import move_to_waiting

    assert move_to_waiting(db, job_id=JOB, code="SOURCE_PERMISSION_REQUIRED") is True


def _ownership(db) -> list[str]:
    return [v for v in generation_condition(db, JOB)["violations"] if v.startswith("multiple_workers")]


def test_a_held_jobs_next_attempt_claimed_by_another_worker_is_not_multiple_workers(db):
    _claimed_by(db, "f0af411f9f58:13:b091781d")
    _held(db)
    _claimed_by(db, "f0af411f9f58:12:7a95066e")
    assert _ownership(db) == []
    # The lineage is still reported, just not as a violation.
    condition = generation_condition(db, JOB)
    assert condition["persistence"]["distinct_workers"] == [
        "f0af411f9f58:12:7a95066e", "f0af411f9f58:13:b091781d",
    ]


def test_two_claimants_inside_one_attempt_chain_are_still_multiple_workers(db):
    _claimed_by(db, "w-a")
    _held(db)
    _claimed_by(db, "w-b")
    _claimed_by(db, "w-c")  # a second owner with no release in between
    assert _ownership(db) == ["multiple_workers:w-b,w-c"]


def test_the_call_contract_and_the_ownership_rule_share_one_episode_definition():
    from app.features.plan_generation.application import generation_condition as gc

    assert gc.EPISODE_BOUNDARY_EVENTS == frozenset({gc.MANUAL_RETRY_EVENT, "waiting_for_ai_service"})


# --- the claim loser states nothing -----------------------------------------


class _LosingRepo:
    """A claim that another process won (`mark_running` -> False)."""

    claimed_attempt = None

    def __init__(self, _db):
        pass

    async def mark_running(self, *, job_id, worker_id):
        return False

    async def record_usage(self, *, job_id, totals):
        return None

    async def update_progress(self, *, job_id, step):
        return True


@pytest.mark.asyncio
async def test_a_process_that_lost_the_claim_never_states_the_jobs_condition(db, monkeypatch, caplog):
    from app.features.plan_generation.application import generation_condition as gc
    from app.features.plan_generation.jobs import worker

    computed: list[str] = []
    real = gc.generation_condition

    def spy(session, job_id):
        computed.append(job_id)
        return real(session, job_id)

    monkeypatch.setattr(gc, "generation_condition", spy)
    monkeypatch.setattr(worker, "SqlJobRepo", _LosingRepo)
    monkeypatch.setattr(worker, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    caplog.set_level(logging.INFO)

    await worker._run_job_inner(job_id=JOB, payload={})

    assert "plan_job_claim_lost" in caplog.text
    assert computed == [], "the loser computed the condition of a job it never ran"
    assert "generation_condition_" not in caplog.text
    assert "generation_contract_violated" not in caplog.text
