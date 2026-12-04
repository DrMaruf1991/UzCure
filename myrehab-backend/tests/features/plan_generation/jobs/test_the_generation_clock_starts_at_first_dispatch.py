"""The 180 s generation clock starts at the episode's first dispatch.

Queue time waiting for capacity is not generation time: a job that queued
under load must still get its whole budget, not have its first call refused.
A resumed attempt (a re-claim inside the same episode) keeps the clock of the
first dispatch; a doctor's retry opens a new episode and a new clock.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from app.features.plan_generation.application.dispatch_budget import (
    GENERATION_DEADLINE_SECONDS,
    generation_deadline_monotonic,
)
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.recovery_budget import generation_started_at
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob

JOB = "a-job-that-queued"


def _job(factory, *, created_ago: timedelta, status: str = "queued") -> None:
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=JOB,
                doctor_id=7,
                clinic_id=11,
                request_payload={},
                request_hash="h",
                status=status,
                attempt_count=0,
                created_at=datetime.now(timezone.utc) - created_ago,
            )
        )
        db.commit()


def _remaining(started_at: datetime | None) -> float:
    return generation_deadline_monotonic(started_at) - time.monotonic()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def test_queue_time_is_not_charged_to_the_generation_budget(factory):
    # Created ten minutes ago, first claimed now: a creation clock would leave
    # nothing, and the assess call would be refused.
    _job(factory, created_ago=timedelta(minutes=10))
    with factory() as db:
        assert await SqlJobRepo(db).mark_running(job_id=JOB) is True
        started = generation_started_at(db, JOB)
    assert started is not None
    assert _remaining(_aware(started)) > GENERATION_DEADLINE_SECONDS - 10


async def test_a_resumed_attempt_keeps_the_first_dispatch_clock(factory):
    _job(factory, created_ago=timedelta(minutes=5), status="queued")
    first = datetime.now(timezone.utc) - timedelta(seconds=100)
    with factory() as db:
        # The first dispatch, 100 s ago, then a handoff back to the queue.
        db.add(PlanGenerationEvent(job_id=JOB, from_state="queued", to_state="running", event_type="claimed", at=first))
        db.add(PlanGenerationEvent(job_id=JOB, from_state="running", to_state="queued", event_type="released_for_shutdown", at=first + timedelta(seconds=40)))
        db.commit()
        # The re-claim now must not restart the clock.
        assert await SqlJobRepo(db).mark_running(job_id=JOB) is True
        started = generation_started_at(db, JOB)
    assert started is not None
    assert abs((_aware(started) - first).total_seconds()) < 1
    assert _remaining(_aware(started)) < GENERATION_DEADLINE_SECONDS - 95


async def test_a_doctors_retry_starts_a_new_clock(factory):
    _job(factory, created_ago=timedelta(minutes=30), status="failed")
    with factory() as db:
        db.add(PlanGenerationEvent(job_id=JOB, from_state="queued", to_state="running", event_type="claimed", at=datetime.now(timezone.utc) - timedelta(minutes=29)))
        db.query(PlanGenerationJob).filter_by(id=JOB).update({"error_code": "PROVIDER_TIMEOUT", "attempt_count": 1})
        db.commit()
        repo = SqlJobRepo(db)
        assert await repo.requeue_for_manual_retry(job_id=JOB, doctor_id=7, clinic_id=11, max_manual_retries=2) == "queued"
        assert await repo.mark_running(job_id=JOB) is True
        started = generation_started_at(db, JOB)
    assert started is not None
    assert _remaining(_aware(started)) > GENERATION_DEADLINE_SECONDS - 10
