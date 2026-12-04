"""S4: one plan-approval authority. The legacy POST /api/plans/save is retired (410).

Staging 2026-10-11 (staging-probes/S4/before.txt): POST /api/plans/save is
mounted on the web API and answers a doctor's request (404 for an unknown
patient, i.e. it reached the handler). The handler wrote a RehabPlan draft from
a client-posted plan body outside every v2 gate (no generation, verification,
findings or approval readiness) and derived `fall_risk` / `bleeding_risk` by
keyword ("fall", "bleed", "anticoagul" in the posted text), flags the patient
snapshot then carried into the next generation's ASSESS. No web caller exists
(apps/web calls /plans/jobs); the mobile service never mounted it.

Invariant: the route answers 410 for every caller and writes nothing; no
keyword-derived clinical risk remains in it.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import require_verified_doctor
from app.api.endpoints import plan_save


def _client():
    app = FastAPI()
    app.include_router(plan_save.router, prefix="/api/plans")
    app.dependency_overrides[require_verified_doctor()] = lambda: SimpleNamespace(id=7, role="doctor")
    return TestClient(app)


def test_the_legacy_save_answers_gone_and_writes_nothing():
    body = {
        "patient_id": 1,
        "generated_plan": {
            "diagnosis": "Synthetic fixture",
            "risk_stratification": {"overall_risk": "fall risk"},
            "medications": ["anticoagulant"],
            "rehabilitation_plan": {"phases": [{"phase_number": 1, "exercises": []}]},
        },
    }
    response = _client().post("/api/plans/save", json=body)
    assert response.status_code == 410
    assert "LEGACY_PLAN_SAVE_RETIRED" in response.text


def test_no_keyword_derived_risk_remains_in_the_module():
    code_lines = [
        line for line in inspect.getsource(plan_save).splitlines() if not line.lstrip().startswith("#")
    ]
    source = " ".join(code_lines)
    for keyword in ('"fall" in', '"bleed" in', '"anticoagul" in', "fall_risk=", "bleeding_risk="):
        assert keyword not in source, keyword


def test_the_retired_handler_takes_no_database_session():
    """Nothing can be written: the handler has no session to write with."""
    assert "db" not in inspect.signature(plan_save.save_generated_plan).parameters
