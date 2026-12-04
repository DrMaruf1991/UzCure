"""Regression sourced from the read-only live case-4 event export."""

from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from app.features.plan_generation.infrastructure import clinical_stages as module


def as_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value


def test_actual_case4_keeps_two_measured_verification_intervals(monkeypatch):
    payload = json.loads(
        (Path(__file__).parents[1] / "fixtures" / "case4-retry-durable-events.json").read_text(encoding="utf-8")
    )
    events = [
        SimpleNamespace(**{**row, "at": as_time(row["at"]), "meta": row["boundary_meta"]})
        for row in payload["events"]
    ]
    monkeypatch.setattr(module, "_projection_events", lambda db, job_id: events)
    result = module.clinical_stages(None, payload["job"][0]["id"])
    verify = next(row for row in result if row["id"] == "verify_complete_artifact")
    intervals = verify.get("active_intervals")
    assert intervals is not None, (
        "Scalar first start / last end incorrectly includes the retry idle gap."
    )
    assert len(intervals) == 2
    measured = sum(
        (as_time(row["completed_at"]) - as_time(row["started_at"])).total_seconds()
        for row in intervals
    )
    assert measured == pytest.approx(226.943567, abs=0.000001)
    assert [as_time(row["completed_at"]).isoformat() for row in intervals] == [
        "2026-09-24T07:07:00.293604+00:00",
        "2026-09-24T07:48:04.003931+00:00",
    ]
    assert verify["state"] == "done"
    binding = next(row for row in result if row["id"] == "bind_demonstrations")
    assert binding["state"] == "failed"
    assert (
        as_time(binding["active_intervals"][0]["completed_at"]).isoformat()
        == "2026-09-24T07:48:04.018680+00:00"
    )


def test_legacy_without_actual_boundaries_does_not_invent_zero_duration(monkeypatch):
    monkeypatch.setattr(module, "_projection_events", lambda db, job_id: [])

    class EmptyQuery:
        def query(self, *args):
            return self

        def filter(self, *args):
            return self

        def first(self):
            return None

    assert module.clinical_stages(EmptyQuery(), "legacy") == []
