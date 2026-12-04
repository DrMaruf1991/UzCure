"""A plan that becomes active again no longer carries its pause reason.

`pause_reason` is written by the patient's own pause (host POST /plans/{id}/pause) and
describes the CURRENT pause. It was never cleared on resume, so a later clinician pause
inherited the patient's earlier code and the patient's Today read "You paused your plan.
Reason: travel" for a pause they did not make. The `status` validator keeps every
status-derived field in sync for every code path (transition_to and raw assignment), so
it is where the reason ends.
"""

import pytest

from app.models.rehab_plan import PATIENT_PAUSE_REASONS, RehabPlan


def _paused(reason: str) -> RehabPlan:
    plan = RehabPlan()
    plan.status = "active"
    plan.status = "paused"
    plan.pause_reason = reason
    assert plan.is_paused is True and plan.pause_reason == reason
    return plan


@pytest.mark.parametrize("code", PATIENT_PAUSE_REASONS)
def test_raw_status_assignment_to_active_clears_the_reason(code):
    plan = _paused(code)
    plan.status = "active"
    assert plan.is_paused is False
    assert plan.pause_reason is None


def test_transition_to_active_clears_the_reason():
    plan = _paused("travel")
    assert plan.transition_to("active")
    assert plan.pause_reason is None


def test_a_status_that_is_not_active_keeps_the_current_pause_reason():
    plan = _paused("fatigue")
    plan.status = "paused"
    assert plan.pause_reason == "fatigue"


def test_the_patient_pause_codes_are_stable_codes_not_prose():
    assert PATIENT_PAUSE_REASONS == ("pain_flare", "work", "travel", "fatigue", "family", "mood", "medical", "other")
