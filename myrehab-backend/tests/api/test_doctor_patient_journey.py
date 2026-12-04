from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.api.endpoints import doctor_dashboard


class _FakeQuery:
    def __init__(self, result):
        self._result = result

    def join(self, *args, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def group_by(self, *args, **kwargs):
        return self

    def all(self):
        return self._result


class _FakeDB:
    def __init__(self, query_results):
        self._query_results = query_results
        self._cursor = 0

    def query(self, *args, **kwargs):
        if self._cursor >= len(self._query_results):
            raise AssertionError("Unexpected extra query call")
        result = self._query_results[self._cursor]
        self._cursor += 1
        return _FakeQuery(result)


def test_doctor_patient_journey_route_registered():
    # fastapi >=0.135 wraps included routes in an opaque router object;
    # router.routes can no longer be traversed for paths. The OpenAPI
    # schema still resolves every route, so assert via it instead.
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(doctor_dashboard.router)
    assert "/patient-journey" in app.openapi()["paths"]


def test_doctor_patient_journey_returns_expected_metrics_and_progress():
    now = datetime.now(timezone.utc)
    assigned_rows = [
        SimpleNamespace(patient_id=1, name="Zafar", diagnosis="Stroke"),
        SimpleNamespace(patient_id=2, name="Ali", diagnosis="ACL rehab"),
    ]
    plan_rows = [
        SimpleNamespace(
            patient_id=1,
            status="active",
            duration_weeks=8,
            created_at=now,
            diagnosis="Stroke",
        ),
        SimpleNamespace(
            patient_id=1,
            status="completed",
            duration_weeks=6,
            created_at=now - timedelta(days=2),
            diagnosis="Old diagnosis",
        ),
        SimpleNamespace(
            patient_id=2,
            status="paused",
            duration_weeks=4,
            created_at=now,
            diagnosis="ACL rehab",
        ),
    ]
    current_rows = [
        SimpleNamespace(patient_id=1, total=10, completed=8),
        SimpleNamespace(patient_id=2, total=5, completed=1),
    ]
    previous_rows = [
        SimpleNamespace(patient_id=1, total=10, completed=6),
        SimpleNamespace(patient_id=2, total=5, completed=2),
    ]

    fake_db = _FakeDB([assigned_rows, plan_rows, current_rows, previous_rows])
    response = doctor_dashboard.get_doctor_patient_journey(
        current_user=SimpleNamespace(id=77),
        db=fake_db,
        clinic_id=1,
        search=None,
        page=1,
        page_size=20,
    )

    assert response["metrics"] == {
        "average_completion_percent": 60.0,
        "active_patients": 2,
        "average_recovery_weeks": 6.0,
    }
    assert response["pagination"] == {"page": 1, "page_size": 20, "total": 2}
    assert [item["patient_name"] for item in response["progress"]] == ["Ali", "Zafar"]
    assert response["progress"][0]["trend_delta_percent"] == -20.0
    assert response["progress"][1]["trend_delta_percent"] == 20.0
    assert response["progress"][0]["active_plan"] is True


def test_doctor_patient_journey_returns_empty_payload_when_no_assignments():
    fake_db = _FakeDB([[]])
    response = doctor_dashboard.get_doctor_patient_journey(
        current_user=SimpleNamespace(id=77),
        db=fake_db,
        clinic_id=1,
        search="any",
        page=1,
        page_size=10,
    )

    assert response == {
        "metrics": {
            "average_completion_percent": 0.0,
            "active_patients": 0,
            "average_recovery_weeks": 0.0,
        },
        "progress": [],
        "pagination": {"page": 1, "page_size": 10, "total": 0},
    }
