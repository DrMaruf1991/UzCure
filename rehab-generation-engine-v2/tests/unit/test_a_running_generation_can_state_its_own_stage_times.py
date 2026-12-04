"""A doctor watching a three-minute authoring call is told nothing by the record.

THE REPRODUCTION. Measured on production, job 47aa4f96 (build 607857d,
2026-09-08), polled while `status == "running"`:

    progress_step: "author_grounded_rehabilitation_plan"
    stage_usage:   null
    phases:        null
    started_at:    "2026-09-08T02:49:25.778895+00:00"

`stage_usage` is the only per-stage timing the API offered, and `record_usage`
writes it once, in the worker's terminal `finally` block -- so it is null for
the whole life of the run and appears only after the doctor has stopped
watching. The same four production runs of 2026-09-07 spent 162-182 s inside
that single authoring call: on the English run the screen had nothing new to
report between 42 s and 198 s.

There are exactly two ways to fill that silence. One is a stopwatch in the
browser started when the step name changes -- which the brief forbids, and
which lies the moment the tab is reloaded, because when a browser noticed a
transition is not a fact about the run.

The other is already in the database. `plan_generation_calls` gets a row when a
call STARTS and the row is closed when it returns, so the durable record always
knows which stages finished, how long each took, and which one has been in
flight since when.

These tests fail on the tree before `stage_timeline`, because there is no
function to import.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.infrastructure.stage_timeline import stage_timeline
from tests.fixture_schema import create_tables

T0 = datetime(2026, 9, 8, 2, 49, 25, tzinfo=timezone.utc)


@pytest.fixture
def db():
    import app.models  # noqa: F401
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_job import PlanGenerationJob

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine, [PlanGenerationJob.__table__, PlanGenerationCall.__table__]
    )
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def _call(db, *, stage, start_s, end_s=None, latency_ms=None, outcome="completed"):
    from app.models.plan_generation_call import PlanGenerationCall

    db.add(
        PlanGenerationCall(
            job_id="run",
            stage=stage,
            started_at=T0 + timedelta(seconds=start_s),
            ended_at=None if end_s is None else T0 + timedelta(seconds=end_s),
            latency_ms=latency_ms,
            outcome=outcome,
        )
    )
    db.commit()


def test_a_stage_still_in_flight_is_reported_running_with_no_duration(db):
    """THE DEFECT ITSELF: mid-run, the screen must be able to say which stage is
    working and since when, without inventing how far along it is."""
    _call(db, stage="assess_patient_context", start_s=0, end_s=34, latency_ms=34_000)
    _call(db, stage="author_grounded_rehabilitation_plan", start_s=39)

    rows = stage_timeline(db, job_id="run")
    assert [r["stage"] for r in rows] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
    ]
    assert rows[0]["state"] == "complete" and rows[0]["seconds"] == 34.0
    running = rows[1]
    assert running["state"] == "running"
    # No duration and no end: the row is open, so any number here would be the
    # browser's guess dressed as a measurement.
    assert running["seconds"] is None and running["ended_at"] is None
    assert running["started_at"].startswith("2026-09-08T02:50:04")


def test_the_numbers_are_the_providers_measured_latency(db):
    """Seconds come from `latency_ms` when the provider reported it, so the
    figure on the screen is the same figure the cost ledger reconciles."""
    _call(db, stage="verify_complete_artifact", start_s=0, end_s=200, latency_ms=97_500)
    row = stage_timeline(db, job_id="run")[0]
    assert row["seconds"] == 97.5, "the row span is not the call's latency"


def test_a_row_with_no_latency_falls_back_to_its_own_span_not_to_zero(db):
    _call(db, stage="assess_patient_context", start_s=10, end_s=52, latency_ms=None)
    assert stage_timeline(db, job_id="run")[0]["seconds"] == 42.0


def test_repeated_calls_in_one_stage_accumulate_and_stay_one_row(db):
    """The bounded repair can run more than once. The doctor sees one stage with
    the time it actually cost, and the call count beside it."""
    _call(db, stage="repair_rejected_artifact_paths", start_s=0, end_s=20, latency_ms=20_000)
    _call(db, stage="repair_rejected_artifact_paths", start_s=25, end_s=39, latency_ms=14_000)
    rows = stage_timeline(db, job_id="run")
    assert len(rows) == 1
    assert rows[0]["seconds"] == 34.0 and rows[0]["calls"] == 2


def test_a_stage_whose_calls_all_ended_without_completing_reads_failed(db):
    """A doctor watching a retry must see that the first attempt ended. Silently
    dropping it would show a gap where a failure happened."""
    _call(db, stage="author_grounded_rehabilitation_plan", start_s=0, end_s=300,
          latency_ms=300_000, outcome="aborted")
    row = stage_timeline(db, job_id="run")[0]
    assert row["state"] == "failed" and row["seconds"] == 300.0


def test_a_job_with_no_calls_yet_reports_nothing_rather_than_zero(db):
    """A queued run has no timing. An empty list renders as no timing; a row of
    zeroes would render as work that took no time."""
    assert stage_timeline(db, job_id="run") == []


def test_nothing_reported_here_names_a_patient_or_a_condition(db):
    """This travels to the browser on every poll. It carries stage names,
    states, timestamps and counts -- and must never carry clinical content."""
    _call(db, stage="assess_patient_context", start_s=0, end_s=34, latency_ms=34_000)
    _call(db, stage="author_grounded_rehabilitation_plan", start_s=39)
    allowed = {"stage", "state", "started_at", "ended_at", "seconds", "wall_seconds", "calls"}
    for row in stage_timeline(db, job_id="run"):
        assert set(row) == allowed, set(row) - allowed


def test_a_row_that_outlived_its_job_is_not_reported_as_still_running(db):
    """THE SECOND REPRODUCTION, from production job 9ad3c0a6 (uz, 2026-09-08).

    That job SUCCEEDED and delivered a plan. `assess_patient_context` had two
    ledger rows and one of them was never closed -- no ended_at, no outcome --
    so the stage read "running" on a finished job and a doctor looking at a
    delivered plan would be told the case was still being read.
    """
    _call(db, stage="assess_patient_context", start_s=0, end_s=36, latency_ms=36_530)
    _call(db, stage="assess_patient_context", start_s=40, outcome="pending")  # never closed

    live = stage_timeline(db, job_id="run", job_status="running")[0]
    assert live["state"] == "running", "while the job runs, an open row IS a running call"

    done = stage_timeline(db, job_id="run", job_status="succeeded")[0]
    assert done["state"] == "complete"
    assert done["seconds"] == 36.53, "the closed row's measured time is what is reported"
    assert done["calls"] == 2, "the abandoned attempt is still counted"


def test_a_finished_stage_whose_calls_never_closed_reads_unknown_not_zero(db):
    """No call in the stage ever reported an outcome, so there is no duration to
    state. `unknown` renders as no timing; a zero would claim it took no time."""
    _call(db, stage="verify_complete_artifact", start_s=0, outcome="pending")
    row = stage_timeline(db, job_id="run", job_status="failed")[0]
    assert row["state"] == "unknown"
    assert row["seconds"] is None and row["ended_at"] is None


def test_every_terminal_status_stops_the_clock(db):
    _call(db, stage="assess_patient_context", start_s=0, outcome="pending")
    for status in ("succeeded", "failed", "needs_clinician_input", "cancelled", "expired"):
        assert stage_timeline(db, job_id="run", job_status=status)[0]["state"] != "running", status
    for status in ("running", "queued", "", None):
        assert stage_timeline(db, job_id="run", job_status=status)[0]["state"] == "running", status


def test_a_reviewed_job_stops_the_clock_too(db):
    """astra A05-3: the review states are past generation as well. An orphan row
    on an approving, approved or rejected plan is not a running call."""
    _call(db, stage="assess_patient_context", start_s=0, outcome="pending")
    for status in ("approving", "approved", "rejected"):
        assert stage_timeline(db, job_id="run", job_status=status)[0]["state"] != "running", status
