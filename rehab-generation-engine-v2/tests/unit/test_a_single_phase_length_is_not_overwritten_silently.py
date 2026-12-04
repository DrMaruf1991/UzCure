"""A single phase's authored length that disagrees with the total is reported.

LEDGER OM-78. `derive_timeline` set a single phase's ``duration_days`` to
``total_duration_weeks * 7`` unconditionally. When the author wrote a phase
length that disagreed with the total, the authored number vanished and no
problem was recorded, so the timeline read VERIFIED over a contradiction
nobody saw (plan_metadata.py, the single-phase branch).

The schedule still reads the verified total (the single phase is the
programme); the authored number is kept in the record and the disagreement is
PHASE_SPLIT_DOES_NOT_MATCH_TOTAL, which puts the timeline in AWAITING_DOCTOR
with a doctor finding, exactly as a multi-phase split that does not add up.
"""

from __future__ import annotations

from app.features.plan_generation.application.pipeline.plan_metadata import derive_timeline


def _plan(days):
    phase = {"phase_number": 1, "duration": "", "exercises": []}
    if days is not None:
        phase["duration_days"] = days
    return {"plan_metadata": {"total_duration_weeks": 6}, "phases": [phase]}


def test_a_disagreeing_authored_length_is_kept_and_reported():
    derived, record = derive_timeline(_plan(10))
    assert derived["phases"][0]["duration_days"] == 42
    assert record["authored"] == {"phases.0.duration_days": 10}
    assert "PHASE_SPLIT_DOES_NOT_MATCH_TOTAL" in record["problems"]


def test_an_agreeing_or_absent_length_is_no_problem():
    for days in (42, None):
        derived, record = derive_timeline(_plan(days))
        assert derived["phases"][0]["duration_days"] == 42
        assert record["problems"] == [], days
        assert "authored" not in record
