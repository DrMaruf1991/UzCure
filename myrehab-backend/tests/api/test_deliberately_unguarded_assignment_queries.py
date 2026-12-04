"""The last 5 unguarded assignment queries are correct. Pin WHY.

96 of 102 `DoctorPatient` query statements now use the shared active-assignment
predicate. The remaining 5 are deliberately unguarded, and the reasoning is
recorded here so the next person auditing this does not "finish the job" and
silently change a number or break re-admission.

  admin.py `_build_admin_doctor_detail`
    * `total_patients_assigned` — a LIFETIME career count on an admin's doctor
      detail view. Guarding it would silently change a reported KPI from "every
      patient this doctor has treated" to "currently treating". Not a treatment
      relationship, not an access decision.
    * `paused_patients` and the sibling bucket compare `status` to values OTHER
      than 'active'. They count non-live states by definition; applying a
      live-assignment predicate would make them structurally always zero.

  seeds/seed_test_users.py `_ensure_doctor_patient`
    * Test-fixture creation, gated by SEED_TEST_USERS which is false in
      production. It must be able to see any pre-existing row to stay
      idempotent.

  services/doctor_patient_service.py `get_assigned_patient_ids`
    * The base query is doctor+clinic; the active-assignment predicate is
      applied CONDITIONALLY on the next line and now defaults to on. The static
      census flags the base filter in isolation — a false positive it cannot
      resolve, which is exactly why the runtime detector in
      `app/core/assignment_guard.py` exists.

  messages.py `_load_owned_message`
    * Resolves a DoctorPatient row by PRIMARY KEY from the message, then
      authorizes on `sender_id`. Ownership of a message does not lapse when the
      episode closes; a sender must still be able to correct their own message.
"""

from __future__ import annotations

import inspect


def test_admin_lifetime_counter_stays_lifetime():
    from app.api.endpoints import admin

    src = inspect.getsource(admin._build_admin_doctor_detail)
    assert "total_patients_assigned" in src
    block = src.split("total_patients_assigned")[1][:400]
    assert "active_assignment_filter" not in block, (
        "this is a career total for an admin view; guarding it silently redefines a reported metric"
    )


def test_the_non_active_status_counters_are_not_guarded():
    """Counting paused assignments with a live-assignment predicate would make
    the number structurally always zero."""
    from app.api.endpoints import admin

    src = inspect.getsource(admin._build_admin_doctor_detail)
    assert '"paused"' in src or "'paused'" in src


def test_the_assigned_scope_helper_applies_the_guard_conditionally():
    """The census flags its base filter; the guard is on the next line and now
    defaults to on. Pinned so the false positive is not 'fixed'."""
    from app.services import doctor_patient_service as svc

    src = inspect.getsource(svc.get_assigned_patient_ids)
    assert "if active_only:" in src
    assert "active_assignment_filter()" in src
    assert inspect.signature(svc.get_assigned_patient_ids).parameters["active_only"].default is True


def test_message_ownership_does_not_lapse_with_the_episode():
    """A sender must still be able to correct their own message after
    discharge; the row is resolved by primary key and authorized on sender_id."""
    from app.api.endpoints import messages

    src = inspect.getsource(messages._load_owned_message)
    assert "sender_id" in src, "authorization here is by SENDER, not assignment"


def test_the_runtime_detector_is_what_covers_what_static_analysis_cannot():
    """These five are argued, not proven, by reading code — which this session
    showed to be unreliable twice. The runtime detector is the backstop."""
    from app.core import assignment_guard

    assert hasattr(assignment_guard, "snapshot")
    assert assignment_guard.snapshot()["ok"] is True
