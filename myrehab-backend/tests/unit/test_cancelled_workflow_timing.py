from datetime import datetime
from app.features.plan_generation.infrastructure.stage_timeline import stage_timeline_from_rows


def dt(value):
    return datetime.fromisoformat(value)


def test_actual_cancel_duration_stops_at_accepted_cancellation_not_worker_cleanup():
    rows = [
        (
            161,
            "assess_patient_context",
            dt("2026-09-21T12:54:17.738643+00:00"),
            dt("2026-09-21T12:54:47.701221+00:00"),
            29950,
            "cancelled",
        )
    ]
    result = stage_timeline_from_rows(
        rows,
        job_status="cancelled",
        workflow_started_at="2026-09-21T12:54:17.555799+00:00",
        workflow_ended_at="2026-09-21T12:54:18.814827+00:00",
    )[0]
    assert result.get("workflow_seconds", result["seconds"]) == 1.08
    assert result["seconds"] == 29.95
    assert rows[0][4] == 29950


import pytest
from datetime import timedelta

BASE = dt("2026-09-21T00:00:00+00:00")


def call(i, a, b, stage="assess_patient_context"):
    return (
        i,
        stage,
        None if a is None else BASE + timedelta(seconds=a),
        None if b is None else BASE + timedelta(seconds=b),
        99000,
        "cancelled" if b is not None else "pending",
    )


@pytest.mark.parametrize(
    "spans,expected",
    [
        ([(2, 30)], 8),  # worker cleanup after cancellation excluded
        ([(2, None)], 8),  # accepted cancellation bounds an open call
        ([(11, None)], 0),  # no time before a post-cancellation start
        ([(-2, 3)], 3),  # earlier clock/start is clipped at job creation
        ([(1, 3), (4, 7)], 5),  # sequential retries, not entire containing span
        ([(1, 6), (3, 9)], 8),  # overlapping intervals union, not double-counted
        ([(None, 5)], None),  # absent boundary is unknown
        ([(1, 3), (None, 5)], None),  # partial timing is not complete duration
    ],
)
def test_cancelled_workflow_interval_semantics(spans, expected):
    rows = [call(i, a, b) for i, (a, b) in enumerate(spans, 1)]
    before = list(rows)
    result = stage_timeline_from_rows(
        rows,
        job_status="cancelled",
        workflow_started_at=BASE,
        workflow_ended_at=BASE + timedelta(seconds=10),
    )[0]
    assert result["workflow_seconds"] == expected
    assert rows == before


def test_episode_floor_applies_to_both_timing_views():
    rows = [call(1, 1, 4), call(2, 6, 20)]
    result = stage_timeline_from_rows(
        rows,
        job_status="cancelled",
        after_call_id=1,
        workflow_started_at=BASE,
        workflow_ended_at=BASE + timedelta(seconds=10),
    )[0]
    assert result["calls"] == 1 and result["seconds"] == 99
    assert result["workflow_seconds"] == 4


@pytest.mark.parametrize("status", ["running", "succeeded", "failed", "needs_clinician_input"])
def test_other_statuses_keep_existing_timing_contract(status):
    rows = [call(1, 1, 30)]
    assert stage_timeline_from_rows(rows, job_status=status) == stage_timeline_from_rows(
        rows,
        job_status=status,
        workflow_started_at=BASE,
        workflow_ended_at=BASE + timedelta(seconds=10),
    )


def test_missing_cancel_timestamp_is_explicit_unknown_and_empty_job_stays_empty():
    assert (
        stage_timeline_from_rows([call(1, 2, 30)], job_status="cancelled")[0]["workflow_seconds"]
        is None
    )
    assert stage_timeline_from_rows([], job_status="cancelled") == []
