"""S9 (partial): no fail-open triage intake and no hardcoded disease templates at runtime.

Staging 2026-10-11 (staging-probes/S9/before.txt):
* POST /api/triage/ answered `{"status": "accepted", "message": "Triage request
  accepted"}` and stored nothing, routed nothing, showed nothing to any
  clinician (triage.py run_triage: "Process triage request here" and return);
  GET /api/triage/status answered a constant "No active triage request". A
  patient's symptom report was acknowledged and dropped: fail-open.
* GET /api/plans/templates served six hardcoded disease templates (stroke,
  TBI, SCI, TKR, cardiac) with fixed phase durations: a disease-template
  engine the product principle forbids. No web or mobile caller.

Invariant: no endpoint acknowledges a clinical report it does not record;
no disease template is served.
"""

from __future__ import annotations

from types import SimpleNamespace

from fastapi import HTTPException

from app.api.endpoints import plans, triage

PATIENT = SimpleNamespace(id=5, role="patient")


def _answer(call):
    """The handler's answer, the way the router would send it."""
    try:
        return 200, call()
    except HTTPException as exc:
        return exc.status_code, exc.detail


def test_a_triage_report_is_never_acknowledged_without_being_recorded(monkeypatch):
    # The pre-fix handler also required a complete profile; let it pass.
    monkeypatch.setattr(
        triage, "enforce_patient_profile_complete", lambda db, uid: SimpleNamespace(id=5), raising=False
    )
    status, body = _answer(
        lambda: triage.run_triage(
            **{k: v for k, v in dict(payload={"symptoms": "chest pain"}, token_data=PATIENT, db=None).items()
               if k in triage.run_triage.__code__.co_varnames}
        )
    )
    assert status == 410, body
    assert "accepted" not in str(body).lower()


def test_triage_status_is_not_a_constant_answer(monkeypatch):
    monkeypatch.setattr(
        triage, "enforce_patient_profile_complete", lambda db, uid: SimpleNamespace(id=5), raising=False
    )
    status, body = _answer(
        lambda: triage.get_triage_status(
            **{k: v for k, v in dict(token_data=PATIENT, db=None).items()
               if k in triage.get_triage_status.__code__.co_varnames}
        )
    )
    assert status == 410, body


def test_no_disease_templates_are_served():
    paths = {getattr(route, "path", None) for route in plans.router.routes}
    assert "/templates" not in paths
    assert not hasattr(plans, "get_plan_templates")
