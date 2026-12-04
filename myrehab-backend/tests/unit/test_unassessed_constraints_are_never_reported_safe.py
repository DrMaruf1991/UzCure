"""RC-025: an unassessed medication/comorbidity constraint is never reported as safe.

The legacy constraint service (`app.services.medication_constraints`) holds no
drug or comorbidity knowledge by design (universal evidence directive: no
hardcoded medication, interaction or comorbidity tables). Its answers are
therefore "not assessed", and every consumer must say so explicitly:

* /api/constraints/check-exercise returns `safe: null` with
  `assessment_status: "UNASSESSED"`, never the old `safe: true` default;
* /analyze-context, /medication/{name} and /comorbidity/{condition} carry the same
  explicit state instead of zero counts and empty constraint lists read as none;
* (POST /api/plans/save, which reported the unassessed state for a saved plan,
  is retired: S4, 410; plans are generated and approved through /api/plans/jobs.)

A verdict is given only for a result that explicitly states it was assessed.
No assertion here introduces or expects any clinical rule. Synthetic inputs only.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import constraints

DRUG = "synthetic-unknown-drug-x"
CONDITION = "synthetic-unknown-condition-y"
UNASSESSED = {
    "assessment_status": "UNASSESSED",
    "code": "PATIENT_SPECIFIC_ASSESSMENT_REQUIRED",
    "clinician_review_required": True,
}


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(constraints.router, prefix="/api/constraints")
    doctor = SimpleNamespace(id=7, role="doctor", is_active=True)
    for route in constraints.router.routes:
        for dependency in route.dependant.dependencies:
            app.dependency_overrides[dependency.call] = lambda: doctor
    with TestClient(app) as test_client:
        yield test_client


def assert_unassessed(body):
    for key, value in UNASSESSED.items():
        assert body.get(key) == value, (key, body)


def test_an_unassessed_exercise_check_is_not_safe(client):
    response = client.post(
        "/api/constraints/check-exercise",
        json={
            "exercise_name": "synthetic resisted exercise",
            "patient_medications": [DRUG],
            "patient_comorbidities": [CONDITION],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["safe"] is None
    assert body["contraindications"] == []
    assert_unassessed(body)


def test_an_unassessed_context_reports_no_counts(client):
    response = client.post(
        "/api/constraints/analyze-context",
        json={"medications": [DRUG], "comorbidities": [CONDITION]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["critical_count"] is None
    assert body["warning_count"] is None
    assert_unassessed(body)


@pytest.mark.parametrize("path", [f"/api/constraints/medication/{DRUG}", f"/api/constraints/comorbidity/{CONDITION}"])
def test_unassessed_lookups_say_so(client, path):
    response = client.get(path)
    assert response.status_code == 200
    body = response.json()
    assert body["constraints"] == []
    assert_unassessed(body)


@pytest.mark.parametrize(
    "contraindications,expected_safe",
    [
        ([{"severity": "critical", "reason": "Fixture assessed finding"}], False),
        ([{"severity": "warning", "reason": "Fixture assessed finding"}], True),
        ([], True),
    ],
)
def test_only_an_explicitly_assessed_result_yields_a_verdict(
    client, monkeypatch, contraindications, expected_safe
):
    """The other direction: the endpoint can still report a verdict, but only for
    a result that states it was assessed (none exists in the shipped service)."""
    monkeypatch.setattr(
        constraints,
        "analyze_patient_constraints",
        lambda **kwargs: {"exercise_flags": {}, "assessment_status": "ASSESSED"},
    )
    monkeypatch.setattr(
        constraints, "get_exercise_contraindications", lambda **kwargs: contraindications
    )

    body = client.post(
        "/api/constraints/check-exercise",
        json={"exercise_name": "synthetic resisted exercise", "patient_medications": [DRUG]},
    ).json()

    assert body["assessment_status"] == "ASSESSED"
    assert body["safe"] is expected_safe
    assert body["contraindications"] == contraindications

