"""A doctor's retry starts the job's 45-minute wall clock and its boundary
handoff count afresh, like ruling A's call cap (program C5, P2-T5 fix round 1,
review Important 3). Inside one episode both still run from its start."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.recovery import recover_orphaned_jobs
from app.features.plan_generation.jobs.recovery_budget import (
    BOUNDARY_EVENT,
    MAX_BOUNDARY_JOB_SECONDS,
    continuation_seconds_remaining,
)
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob

JOB = "an-hour-old-job"


def _an_hour_old_job_that_handed_off(factory, *, status: str = "failed") -> None:
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=JOB,
                doctor_id=7,
                clinic_id=11,
                request_payload={},
                request_hash="h",
                status=status,
                error_code="PROVIDER_TIMEOUT" if status == "failed" else None,
                attempt_count=2,
                created_at=now - timedelta(hours=1),
            )
        )
        # The first episode handed off once at a budget boundary.
        db.add(
            PlanGenerationEvent(
                job_id=JOB,
                from_state="running",
                to_state="queued",
                event_type=BOUNDARY_EVENT,
                at=now - timedelta(minutes=50),
            )
        )
        db.commit()


async def _retry_and_claim(db) -> SqlJobRepo:
    repo = SqlJobRepo(db)
    assert (
        await repo.requeue_for_manual_retry(
            job_id=JOB, doctor_id=7, clinic_id=11, max_manual_retries=2
        )
        == "queued"
    )
    assert await repo.mark_running(job_id=JOB) is True
    return repo


async def test_a_retry_of_a_job_that_once_handed_off_is_not_born_expired(factory):
    _an_hour_old_job_that_handed_off(factory)
    with factory() as db:
        repo = await _retry_and_claim(db)
        # What the worker reads for a re-claim (attempt > 1) before any dispatch.
        assert continuation_seconds_remaining(db, JOB) is None, (
            "the retry inherited the first episode's expired wall clock"
        )
        # The retry's own episode may hand off, and its clock starts at the retry.
        assert await repo.requeue_at_budget_boundary(job_id=JOB) is True
        assert continuation_seconds_remaining(db, JOB) > MAX_BOUNDARY_JOB_SECONDS - 60


async def test_recovery_resumes_a_retried_job_whose_first_episode_handed_off(factory):
    _an_hour_old_job_that_handed_off(factory)
    with factory() as db:
        await _retry_and_claim(db)
        db.query(PlanGenerationJob).filter_by(id=JOB).update(
            {"heartbeat_at": datetime.now(timezone.utc) - timedelta(hours=1)}
        )
        db.commit()
        scheduled: list[str] = []
        result = recover_orphaned_jobs(
            db, schedule=lambda job_id, _payload: scheduled.append(job_id), statuses=("running",)
        )
    assert (result.failed, scheduled) == ([], [JOB]), "terminal-failed on the old episode's clock"


def test_inside_one_episode_the_wall_clock_still_runs_from_its_start(factory):
    _an_hour_old_job_that_handed_off(factory, status="running")
    with factory() as db:
        remaining = continuation_seconds_remaining(db, JOB)
    assert remaining is not None and remaining < 0
