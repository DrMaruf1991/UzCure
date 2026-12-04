"""`get_assigned_patient_ids` must exclude ended episodes BY DEFAULT.

THE DEFECT THIS PINS — REPRODUCED READ-ONLY AGAINST PRODUCTION
--------------------------------------------------------------
`active_only` defaulted to False, and `GET /api/plans/pending` — "all plans
pending approval for the current doctor's patients" — called it without the
flag. Measured against the production database 2026-07-27, doctor 1 / clinic 22:

    active_only=False  (what /plans/pending used)  -> 98 patients
    active_only=True   (what the dashboard uses)   -> 82 patients

    visible ONLY because the guard was missing: [1, 58, 59, 72, 73, 74, 75, 113]

Patient 1 is the pair whose nine assignments have all ended. So a doctor
discharged from a patient would see that patient's pending plan in their
approval queue — and approve it. No pending plan happened to exist that day, so
nothing surfaced; the exposure was one generated plan away.

ROOT: UNSAFE BY DEFAULT
-----------------------
The dangerous behaviour was the DEFAULT and the safe behaviour was opt-in, so
every future caller inherits the defect unless it remembers a flag. The one
caller that needed it did not pass it. Flipping the default is the root fix: a
caller that genuinely wants historical assignments now has to say so.
"""

from __future__ import annotations

import inspect

from app.services import doctor_patient_service as svc


def test_the_default_is_the_safe_one():
    """THE FIX. An authorization scope must not be opt-in."""
    sig = inspect.signature(svc.get_assigned_patient_ids)
    assert sig.parameters["active_only"].default is True, (
        "active_only must default to True; the dangerous behaviour was the "
        "default and /plans/pending inherited it"
    )


def test_the_scope_uses_the_shared_predicate():
    src = inspect.getsource(svc.get_assigned_patient_ids)
    assert "active_assignment_filter" in src


def test_the_pending_endpoint_gets_the_guarded_scope():
    """It must not silently rely on the default it previously mis-inherited —
    the intent is stated at the call site so a future default change is visible.
    """
    from app.api.endpoints import plan_approval

    src = inspect.getsource(plan_approval.get_pending_plans)
    assert "get_assigned_patient_ids" in src
    assert "active_only=True" in src, (
        "the pending-approval queue must state that it wants ACTIVE assignments"
    )


def test_history_is_still_reachable_but_must_be_asked_for():
    """Analytics over ended assignments stay possible — deliberately explicit."""
    sig = inspect.signature(svc.get_assigned_patient_ids)
    assert "active_only" in sig.parameters
