"""Task-scheduling must honor the MANUAL current phase, not the calendar.

Root bug (#5): `_get_phase_exercises` derived the phase from the calendar
(days_elapsed // weeks_per_phase), ignoring `plan.current_phase_number` — the
manually-controlled phase that advance_phase / regress_phase and the doctor
"unlock next phase" action set, and that `plan_slicer` already uses for
visibility. So a doctor who REGRESSED a struggling patient (or simply hasn't
unlocked the next phase yet) still had tasks generated for the harder calendar
phase, and `regenerate_after_phase_change` did NOT actually regenerate "under the
new phase" as its docstring claims. Task generation and visibility disagreed.
"""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from app.services.task_scheduler import _effective_phase_number

_TODAY = date(2026, 7, 16)


def _plan(*, current_phase_number, total_phases=3, duration_weeks=12, started_days_ago=30):
    return SimpleNamespace(
        current_phase_number=current_phase_number,
        total_phases=total_phases,
        duration_weeks=duration_weeks,
        actual_start_date=_TODAY - timedelta(days=started_days_ago),
        planned_start_date=None,
        created_at=_TODAY - timedelta(days=started_days_ago),
    )


def test_uses_manual_current_phase_not_calendar():
    # 30 days into a 12-week / 3-phase plan is calendar-phase 2, but the doctor
    # has NOT advanced the patient (current_phase_number=1). Tasks must be phase 1.
    assert _effective_phase_number(_plan(current_phase_number=1), _TODAY) == 1


def test_regressed_patient_gets_the_regressed_phase():
    # Calendar says phase 3 (60 days in), but the doctor regressed to phase 1.
    plan = _plan(current_phase_number=1, started_days_ago=60)
    assert _effective_phase_number(plan, _TODAY) == 1


def test_advanced_patient_gets_the_advanced_phase():
    # Doctor advanced to phase 3 on day 2 (calendar phase 1); tasks follow the manual phase.
    plan = _plan(current_phase_number=3, started_days_ago=2)
    assert _effective_phase_number(plan, _TODAY) == 3


def test_clamped_to_total_phases():
    plan = _plan(current_phase_number=9, total_phases=3)
    assert _effective_phase_number(plan, _TODAY) == 3


def test_defaults_to_one_when_unset():
    plan = _plan(current_phase_number=None)
    assert _effective_phase_number(plan, _TODAY) == 1
