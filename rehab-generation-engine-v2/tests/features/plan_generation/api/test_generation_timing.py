# ruff: noqa: F401,F811
"""Retained timing contract must not relabel prior running time as queued."""

from datetime import UTC, datetime, timedelta

from app.features.plan_generation.application.generation_condition import generation_condition
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.api.test_generation_request_receipts import (
    _disable_rate_limit,
    _pg_truncate_between_tests,
    _seed_fk_targets,
    assigned,
    client,
    db_session,
    post,
    pytestmark,
)


def test_reclaimed_job_queue_seconds_excludes_its_previous_execution(client, db_session):
    db = db_session
    response = post(client, "timing-fixture")
    assert response.status_code == 202, response.text
    JOB = response.json()["job_id"]
    origin = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
    db.query(PlanGenerationEvent).filter_by(job_id=JOB).update({"at": origin})
    job = db.get(PlanGenerationJob, JOB)
    job.created_at = origin
    job.started_at = origin + timedelta(seconds=120)
    job.completed_at = origin + timedelta(seconds=150)
    job.attempt_count = 2
    job.status = "failed"
    for before, after, kind, offset in [
        ("queued", "running", "claimed", 10),
        ("running", "queued", "released_for_shutdown", 100),
        ("queued", "running", "claimed", 120),
    ]:
        db.add(
            PlanGenerationEvent(
                job_id=JOB,
                from_state=before,
                to_state=after,
                event_type=kind,
                at=origin + timedelta(seconds=offset),
            )
        )
    db.commit()
    timing = generation_condition(db, JOB)["timing"]
    print("measured_timing", timing)
    # Queue is only the 10 s before the first dispatch; the 20 s requeue after the
    # first execution is a wait inside the generation (bbc6df55, 2026-10-10). The
    # 90 s first execution is neither.
    assert timing["queue_seconds"] == 10, timing
    assert timing["wait_seconds"] == 20, timing
    assert timing["run_seconds"] == 120
    response = client.get("/api/plans/jobs/" + JOB)
    assert response.status_code == 200, response.text
    projected = response.json()["timing"]
    assert projected["queue_seconds"] == 10 and projected["wait_seconds"] == 20 and projected["run_seconds"] == 120
    assert projected["end_to_end_seconds"] == 150
    assert projected["intervals_known"]
