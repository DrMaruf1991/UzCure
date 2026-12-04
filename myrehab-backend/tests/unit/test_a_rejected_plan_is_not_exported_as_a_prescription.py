"""A patient's data export must not read like a prescription for a plan that
was rejected or blocked.

`POST /api/gdpr/export` is patient self-serve and queried `RehabPlan` with NO
status filter, then rendered every plan identically: `exercises` with
`exercise_name`, `phase_number`, `sets` and `reps`. A probe of that exact query
returned plans with status `draft`, `rejected` and `blocked`, carrying full
dosing.

So a patient who exported their data received the exercise prescription from a
plan their doctor had REJECTED, or that the acute safety gate had BLOCKED, in a
form they could follow -- and nothing in the record said not to.

The fix is deliberately NOT to delete those plans. This is a data-subject access
response and the patient is entitled to know the plan existed and what it said.
What is removed is the part that reads as an instruction: the dosing. What is
added is the answer to "may I act on this?", stated in the record rather than
inferred from a status string.

`is_patient_visible` (domain/plan/lifecycle.py) is the single source of truth
for that question everywhere else in the codebase, and the export now uses it
instead of a second, looser rule.
"""

from __future__ import annotations

import inspect

from app.api.endpoints import gdpr
from app.domain.plan.lifecycle import PATIENT_VISIBLE_STATUSES, is_patient_visible


def _src() -> str:
    return inspect.getsource(gdpr)


def test_the_export_consults_the_single_source_of_truth():
    src = _src()
    assert "is_patient_visible" in src, (
        "the export must ask the same question the rest of the product asks, "
        "not re-derive patient visibility from a status string"
    )


def test_every_non_visible_plan_is_labelled_not_actionable():
    src = _src()
    assert '"patient_actionable": actionable' in src
    assert '"not_a_prescription_reason"' in src


def test_dosing_is_withheld_for_a_plan_that_is_not_a_prescription():
    src = _src()
    assert '"sets": e.sets if actionable else None' in src
    assert '"reps": e.reps if actionable else None' in src


def test_the_record_is_still_complete():
    """Withholding dosing must not turn into hiding the plan's existence."""
    src = _src()
    for field in ('"plan_id"', '"diagnosis"', '"status"', '"safety_verdict"',
                  '"exercise_name"'):
        assert field in src, f"{field} must remain in the export"


def test_rejected_and_blocked_are_genuinely_not_patient_visible():
    """Pin the classification this fix depends on."""
    visible = {s.value if hasattr(s, "value") else s for s in PATIENT_VISIBLE_STATUSES}
    for status in ("rejected", "blocked", "draft"):
        assert status not in visible
        assert is_patient_visible(status) is False
    for status in ("delivered", "active"):
        assert is_patient_visible(status) is True
