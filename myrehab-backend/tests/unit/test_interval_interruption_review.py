"""Fail closed on unproven clinical timing across lifecycle boundaries."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from app.features.plan_generation.infrastructure import clinical_stages as module

BASE = datetime(2026, 9, 24, 7, tzinfo=timezone.utc)


def clinical(seq, seconds, state):
    return SimpleNamespace(
        id=seq,
        at=BASE + timedelta(seconds=seconds),
        event_type="clinical_stage",
        from_state="running",
        to_state="running",
        meta={"stage": "verify_complete_artifact", "state": state},
    )


def lifecycle(seq, seconds, event_type, from_state, to_state):
    return SimpleNamespace(
        id=seq,
        at=BASE + timedelta(seconds=seconds),
        event_type=event_type,
        from_state=from_state,
        to_state=to_state,
        meta={},
    )


def project(monkeypatch, events):
    monkeypatch.setattr(module, "_projection_events", lambda db, job: events)
    return next(
        row
        for row in module.clinical_stages(None, "synthetic-review")
        if row["id"] == "verify_complete_artifact"
    )


@pytest.mark.parametrize(
    "tail",
    [
        [clinical(3, 1000, "done")],
        [
            lifecycle(3, 990, "claimed", "queued", "running"),
            clinical(4, 995, "active"),
            clinical(5, 1000, "done"),
        ],
    ],
)
def test_later_terminal_cannot_certify_interrupted_interval(monkeypatch, tail):
    row = project(
        monkeypatch,
        [clinical(1, 0, "active"), lifecycle(2, 10, "released", "running", "queued"), *tail],
    )
    assert row["timing_complete"] is False
    assert row["active_seconds"] is None


@pytest.mark.parametrize(
    "events",
    [
        [clinical(1, 0, "active"), clinical(2, 5, "active"), clinical(3, 10, "done")],
        [clinical(1, 10, "done")],
        [clinical(1, 10, "active"), clinical(2, 5, "done")],
    ],
)
def test_ambiguous_or_invalid_boundary_is_unknown(monkeypatch, events):
    row = project(monkeypatch, events)
    assert row["timing_complete"] is False
    assert row["active_seconds"] is None


def test_new_claim_without_recorded_prior_release_cannot_bridge_open_interval(monkeypatch):
    row = project(
        monkeypatch,
        [
            lifecycle(1, 0, "claimed", "queued", "running"),
            clinical(2, 1, "active"),
            lifecycle(3, 1000, "claimed", "queued", "running"),
            clinical(4, 1010, "done"),
        ],
    )
    assert row["timing_complete"] is False
    assert row["active_seconds"] is None


def test_closed_failed_interval_plus_new_attempt_excludes_idle(monkeypatch):
    row = project(
        monkeypatch,
        [
            clinical(1, 0, "active"),
            clinical(2, 10, "failed"),
            lifecycle(3, 10, "failed", "running", "failed"),
            lifecycle(4, 1000, "claimed", "queued", "running"),
            clinical(5, 1001, "active"),
            clinical(6, 1005, "done"),
        ],
    )
    assert row["timing_complete"] is True
    assert row["active_seconds"] == 14
