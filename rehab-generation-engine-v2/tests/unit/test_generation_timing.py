"""Lifecycle intervals and observational SLO: no clinical execution decisions."""

from datetime import UTC, datetime, timedelta

import pytest

from app.features.plan_generation.application.generation_timing import generation_timing

ORIGIN = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)


def at(seconds):
    return ORIGIN + timedelta(seconds=seconds)


def event(before, after, seconds, kind=None):
    return {
        "from_state": before,
        "to_state": after,
        "at": at(seconds),
        "event_type": kind or ("claimed" if after == "running" else "transition"),
    }


def timing(events, *, status="failed", end=150, now=150):
    return generation_timing(
        created_at=ORIGIN,
        completed_at=at(end) if end is not None else None,
        status=status,
        events=events,
        manual_retry_event="manual_retry",
        now=at(now),
    )


def test_initial_queue_and_repeated_recovery_are_separate_intervals():
    result = timing(
        [
            event("queued", "running", 10),
            event("running", "queued", 50),
            event("queued", "running", 60),
            event("running", "queued", 100),
            event("queued", "running", 120),
            event("running", "failed", 150),
        ]
    )
    assert result["intervals_known"]
    # Queue is only before the first dispatch; the requeues after it are
    # waits inside the generation (staging bbc6df55, 2026-10-10).
    assert result["queue_seconds"] == 10
    assert result["wait_seconds"] == 30
    assert result["generation_seconds"] == 140
    assert result["run_seconds"] == 110
    assert result["end_to_end_seconds"] == 150
    assert result["first_dispatch_at"] == at(10).isoformat()
    assert result["current_attempt_started_at"] == at(120).isoformat()
    assert result["current_attempt_run_seconds"] == 30
    assert not result["slo_exceeded"]


def test_manual_retry_scopes_episode_and_does_not_count_doctor_pause_as_queue():
    result = timing(
        [
            event("queued", "running", 10),
            event("running", "failed", 50),
            event("failed", "queued", 200, "manual_retry"),
            event("queued", "running", 210),
            event("running", "failed", 250),
        ],
        end=250,
    )
    # The objective is the 240 s attempt clock (decision D-1): the whole
    # history exceeds it, the retried episode does not.
    assert result["slo_objective_seconds"] == 240.0
    assert result["intervals_known"]
    assert (result["queue_seconds"], result["run_seconds"], result["end_to_end_seconds"]) == (
        10,
        80,
        250,
    )
    assert result["wait_seconds"] == 10
    assert (
        result["episode_queue_seconds"],
        result["episode_run_seconds"],
        result["episode_elapsed_seconds"],
    ) == (10, 40, 50)
    assert result["episode_started_at"] == at(200).isoformat()
    assert result["slo_exceeded"] and not result["episode_slo_exceeded"]


@pytest.mark.parametrize("status", ["failed", "cancelled", "succeeded", "approved"])
def test_terminal_row_bounds_event_append_latency(status):
    result = timing(
        [
            event("queued", "running", 10),
            event("running", "succeeded" if status == "approved" else status, 150.001),
        ],
        status=status,
    )
    assert result["intervals_known"]
    assert (result["queue_seconds"], result["run_seconds"]) == (10, 140)


@pytest.mark.parametrize("status", ["succeeded", "failed", "cancelled", "needs_clinician_input"])
def test_clinical_stage_completion_is_not_a_lifecycle_transition(status):
    # The terminal transaction sets completed_at, closes the clinical stage,
    # then appends the lifecycle transition. Stage append latency is not a
    # new running transition after completion.
    result = timing(
        [
            event("queued", "running", 10),
            event("running", "running", 150.001, "clinical_stage"),
            event("running", status, 150.002),
        ],
        status=status,
    )
    assert result["timing_issues"] == []
    assert (result["queue_seconds"], result["run_seconds"]) == (10, 140)


def test_real_lifecycle_transition_after_completion_remains_invalid():
    result = timing([
        event("queued", "running", 10),
        event("running", "queued", 150.001, "stale_requeued"),
        event("queued", "running", 150.002),
        event("running", "failed", 150.003),
    ])
    assert "transition_after_observation" in result["timing_issues"]
    assert result["queue_seconds"] is None


def test_cancelled_before_claim_has_measured_queue_without_execution():
    result = timing([event("queued", "cancelled", 50)], status="cancelled", end=50)
    assert (
        result["intervals_known"] and result["queue_seconds"] == 50 and result["run_seconds"] == 0
    )
    assert result["first_dispatch_at"] is None


@pytest.mark.parametrize(
    "status,events,queue,run",
    [
        ("queued", [event("created", "queued", 0, "enqueued")], 150, 0),
        ("running", [event("queued", "running", 10)], 10, 140),
        # The requeue after dispatch is a wait, not queue (staging bbc6df55).
        ("queued", [event("queued", "running", 10), event("running", "queued", 100)], 10, 90),
    ],
)
def test_nonterminal_observation_accounts_until_now(status, events, queue, run):
    result = timing(events, status=status, end=None)
    assert result["intervals_known"]
    assert (result["queue_seconds"], result["run_seconds"]) == (queue, run)


@pytest.mark.parametrize(
    "events,issue",
    [
        ([], "missing_event_history"),
        (
            [{"to_state": "running", "from_state": "queued", "event_type": "claimed", "at": None}],
            "missing_event_timestamp",
        ),
        (
            [event("queued", "running", 20), event("running", "queued", 10)],
            "event_timestamps_out_of_order",
        ),
        (
            [event("queued", "running", 10), event("queued", "running", 20)],
            "claim_without_queue_transition",
        ),
        ([event("running", "failed", 20)], "transition_source_mismatch"),
    ],
)
def test_incomplete_or_malformed_history_is_explicitly_unknown(events, issue):
    result = timing(events)
    assert not result["intervals_known"] and issue in result["timing_issues"]
    assert result["queue_seconds"] is None and result["run_seconds"] is None
    assert result["episode_elapsed_seconds"] is None
    assert (
        result["end_to_end_seconds"] == 150
    )  # Independent authoritative row timestamps remain known.


def test_missing_terminal_time_is_not_replaced_with_now():
    result = timing([event("queued", "running", 10)], end=None)
    assert result["end_to_end_seconds"] is None
    assert result["slo_exceeded"] is None
    assert "missing_terminal_timestamp" in result["timing_issues"]


def test_contradictory_terminal_state_is_unknown():
    result = timing([event("queued", "running", 10), event("running", "cancelled", 150)])
    assert not result["intervals_known"]
    assert "terminal_state_mismatch" in result["timing_issues"]
    assert result["queue_seconds"] is None
