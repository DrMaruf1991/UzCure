"""Retry and restart preserve the immutable submission clock (2026-10-07)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.recovery import recover_orphaned_jobs
from app.features.plan_generation.jobs.recovery_budget import (
    BOUNDARY_EVENT,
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


async def test_expired_manual_retry_preserves_submission_budget(factory):
    _an_hour_old_job_that_handed_off(factory)
    with factory() as db:
        assert await SqlJobRepo(db).requeue_for_manual_retry(
            job_id=JOB, doctor_id=7, clinic_id=11, max_manual_retries=2
        ) == "not_retryable"
        assert db.get(PlanGenerationJob, JOB).status == "failed"


async def test_recovery_expires_old_submission_instead_of_refreshing_it(factory):
    _an_hour_old_job_that_handed_off(factory, status="running")
    with factory() as db:
        scheduled = []
        result = recover_orphaned_jobs(
            db, schedule=lambda job_id, _payload: scheduled.append(job_id), statuses=("running",)
        )
        assert (result.failed, scheduled) == ([JOB], [])
        assert db.get(PlanGenerationJob, JOB).error_code == "GENERATION_DEADLINE_EXPIRED"


def test_inside_one_episode_the_wall_clock_still_runs_from_its_start(factory):
    _an_hour_old_job_that_handed_off(factory, status="running")
    with factory() as db:
        remaining = continuation_seconds_remaining(db, JOB)
    assert remaining is not None and remaining < 0
