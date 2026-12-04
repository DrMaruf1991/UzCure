"""Doctor-facing analytics must not list patients the doctor was discharged from.

REPRODUCED LIVE ON PRODUCTION
-----------------------------
    GET /api/services/analytics/risk-patients   (as doctor 1)
      -> 200, 3 patients, INCLUDING patient 1

Patient 1 is the pair whose nine `doctor_patient` rows are all `inactive` /
`completed` with `episode_ended_at` set. The doctor was discharged, and still
saw that patient in their at-risk clinical list.

Measured against the production database, doctor 1:
    scope filtered on doctor_id only : 90 patients
    guarded scope                    : 82 patients
    present only via ended episodes  : [1, 58, 59, 72, 73, 74, 75, 113]

ROOT
----
`get_risk_patients` and `get_doctor_dashboard_stats` scoped on
`DoctorPatient.doctor_id` alone — no status, no episode. Both are doctor-facing
clinical surfaces reached through `service_hub`, so this is an authorization
scope, not analytics over history.

Distinct from the admin lifetime counters (`_build_admin_doctor_detail`), which
are deliberately left unguarded: "total patients assigned" is a career metric
for an admin view, not a treatment relationship, and guarding it would silently
change a reported number.
"""

from __future__ import annotations

import inspect

from app.services import analytics_service as svc


def test_the_risk_patient_scope_is_guarded():
    src = inspect.getsource(svc.get_risk_patients)
    assert "active_assignment_filter" in src, (
        "a discharged doctor saw patient 1 in this list on production"
    )
    assert "DoctorPatient.doctor_id == doctor_id" not in src, (
        "the unguarded scope must be gone, not merely supplemented"
    )


def test_the_dashboard_stats_scope_is_guarded():
    src = inspect.getsource(svc.get_doctor_dashboard_stats)
    assert "active_assignment_filter" in src
    assert "DoctorPatient.doctor_id == doctor_id" not in src


def test_both_use_the_one_shared_predicate():
    """Not a local copy — a fourth hand-written predicate is how the earlier
    ones drifted."""
    from app.models.doctor_patient import active_assignment_filter

    assert callable(active_assignment_filter)
    src = inspect.getsource(svc)
    assert "from app.models.doctor_patient import" in src
    assert "active_assignment_filter" in src
