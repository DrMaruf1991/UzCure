"""Regression contract for the territorial GP / patronage workspace.

Precondition reproduced on the deployed API: a valid GP workspace session could
open the React route but ``GET /api/territory/today`` returned 404.  The route
therefore rendered a static waiting panel instead of the user's authorised
territorial caseload.  This test deliberately asserts the protected endpoint
exists before its implementation is added.
"""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.db.database import get_db
from app.main import app
from app.api.endpoints.territory import _alert_response_items, _care_plan_response_items


class _EmptyQuery:
    def join(self, *_args, **_kwargs):
        return self

    def filter(self, *_args, **_kwargs):
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def all(self):
        return []

    def first(self):
        return None


class _EmptyDb:
    def query(self, *_args, **_kwargs):
        return _EmptyQuery()


def test_gp_today_contract_exists_and_returns_an_empty_authorized_queue():
    """A GP with no active assignment receives an empty *real* queue, not 404."""
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=71, role="gp")
    app.dependency_overrides[get_db] = lambda: _EmptyDb()
    try:
        with TestClient(app) as client:
            response = client.get("/api/territory/today")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "summary": {"total": 0}}


def test_non_community_role_cannot_open_territorial_caseload():
    """The new route must not turn a broad authenticated session into PHI access."""
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=72, role="doctor")
    app.dependency_overrides[get_db] = lambda: _EmptyDb()
    try:
        with TestClient(app) as client:
            response = client.get("/api/territory/today")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403


def test_gp_care_plan_contract_exists_and_returns_empty_authorized_queue():
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=71, role="gp")
    app.dependency_overrides[get_db] = lambda: _EmptyDb()
    try:
        with TestClient(app) as client:
            response = client.get("/api/territory/care-plans")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "summary": {"total": 0}}


def test_non_community_role_cannot_open_territorial_care_plans():
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=72, role="doctor")
    app.dependency_overrides[get_db] = lambda: _EmptyDb()
    try:
        with TestClient(app) as client:
            response = client.get("/api/territory/care-plans")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403


def test_care_plan_projection_joins_only_territorially_authorized_patients():
    assignments = [
        {
            "patient_id": 41,
            "patient_name": "Authorized patient",
            "access_basis": "territorial_membership",
        }
    ]
    visible = SimpleNamespace(
        id=9,
        patient_id=41,
        status="active",
        version_number=2.0,
        current_phase_number=2,
        total_phases=3,
        approved_at=None,
        delivered_at=None,
        updated_at=None,
        diagnosis="must not be projected",
        plan_text="must not be projected",
    )
    outside_grant = SimpleNamespace(**{**visible.__dict__, "id": 10, "patient_id": 99})

    result = _care_plan_response_items(assignments, [visible, outside_grant])

    assert len(result) == 1
    assert result[0]["patient_id"] == 41
    assert "diagnosis" not in result[0]
    assert "plan_text" not in result[0]


def test_gp_alert_contract_exists_and_returns_empty_authorized_queue():
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=71, role="gp")
    app.dependency_overrides[get_db] = lambda: _EmptyDb()
    try:
        with TestClient(app) as client:
            response = client.get("/api/territory/alerts")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "summary": {"total": 0}}


def test_non_community_role_cannot_open_territorial_alerts():
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=72, role="doctor")
    app.dependency_overrides[get_db] = lambda: _EmptyDb()
    try:
        with TestClient(app) as client:
            response = client.get("/api/territory/alerts")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403


def test_alert_projection_is_authorized_and_collapses_fanout_siblings():
    assignments = [
        {
            "patient_id": 41,
            "patient_name": "Authorized patient",
            "access_basis": "territorial_membership",
        }
    ]

    def alert(alert_id: int, patient_id: int, group: str):
        return SimpleNamespace(
            id=alert_id,
            patient_id=patient_id,
            template_params={
                "patient_id": patient_id,
                "alert_group": group,
                "alert_severity": "high",
            },
            notification_type="patient_reported_concern",
            body="Patient-provided concern",
            priority="high",
            acknowledged_at=None,
            created_at=None,
        )

    result = _alert_response_items(
        assignments,
        [alert(1, 41, "shared"), alert(2, 41, "shared"), alert(3, 99, "outside")],
    )

    assert len(result) == 1
    assert result[0]["alert_id"] == 1
    assert result[0]["patient_id"] == 41
    assert result[0]["severity"] == "high"


def test_gp_care_plan_detail_outside_caseload_is_not_found():
    """A plan the caller's grant does not cover does not exist to them."""
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=71, role="gp")
    app.dependency_overrides[get_db] = lambda: _EmptyDb()
    try:
        with TestClient(app) as client:
            response = client.get("/api/territory/care-plans/9")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 404, response.text


def test_non_community_role_cannot_open_a_territorial_care_plan():
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=72, role="doctor")
    app.dependency_overrides[get_db] = lambda: _EmptyDb()
    try:
        with TestClient(app) as client:
            response = client.get("/api/territory/care-plans/9")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 403


def test_care_plan_detail_carries_phases_and_prescriptions_without_model_internals():
    from app.api.endpoints.territory import _care_plan_detail

    assignment = {"patient_id": 41, "patient_name": "Authorized patient", "access_basis": "territorial_membership"}
    plan = SimpleNamespace(
        id=9, patient_id=41, status="active", version_number=2.0, current_phase_number=2, total_phases=2,
        approved_at=None, delivered_at=None, updated_at=None, diagnosis="Right knee osteoarthritis",
        duration_weeks=8, duration_days=None, plan_text="MODEL TEXT", ai_raw_response={"secret": 1}, plan_hash="abc",
    )
    phases = [
        SimpleNamespace(phase_number=2, phase_name="Strength", clinical_goals="Stairs", entry_criteria="Pain < 4", exit_criteria="10 step-ups", regression_criteria="Swelling", expected_duration_days=28, is_current=True),
        SimpleNamespace(phase_number=1, phase_name="Protect", clinical_goals=None, entry_criteria=None, exit_criteria=None, regression_criteria=None, expected_duration_days=14, is_current=False),
    ]
    exercises = [
        SimpleNamespace(phase_number=2, sort_order=1, exercise_name="Step-ups", exercise_description="Onto a 10 cm block", target_area="knee", sets=3, reps=8, hold_seconds=None, duration_minutes=None, frequency="daily", days_per_week=6, stop_if_pain_exceeds=4, precautions="Rail", contraindications=None, video_url=None),
        SimpleNamespace(phase_number=1, sort_order=0, exercise_name="Quad sets", exercise_description=None, target_area=None, sets=3, reps=10, hold_seconds=5, duration_minutes=None, frequency="daily", days_per_week=7, stop_if_pain_exceeds=3, precautions=None, contraindications=None, video_url=None),
        SimpleNamespace(phase_number=3, sort_order=0, exercise_name="Orphan", exercise_description=None, target_area=None, sets=1, reps=1, hold_seconds=None, duration_minutes=None, frequency=None, days_per_week=None, stop_if_pain_exceeds=None, precautions=None, contraindications=None, video_url=None),
    ]
    detail = _care_plan_detail(plan, assignment, phases, exercises)
    assert detail["plan_id"] == 9 and detail["patient_name"] == "Authorized patient"
    assert detail["diagnosis"] == "Right knee osteoarthritis" and detail["duration_weeks"] == 8
    assert [ph["phase_number"] for ph in detail["phases"]] == [1, 2, 3]
    assert detail["phases"][1]["is_current"] is True
    assert detail["phases"][1]["exercises"][0]["name"] == "Step-ups"
    assert detail["phases"][1]["exercises"][0]["stop_if_pain_exceeds"] == 4
    assert detail["phases"][2]["exercises"][0]["name"] == "Orphan"  # a phase with no row is still shown
    dumped = repr(detail)
    for internal in ("MODEL TEXT", "secret", "plan_hash", "abc"):
        assert internal not in dumped
