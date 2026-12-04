"""Contract tests for /api/adverse-events/* (SaMD/FDA reporting).

These tests use FastAPI TestClient plus dep overrides to exercise the
handler code directly (no DB, no network). They lock in the post-audit
behaviour:

* ``AIAuditLog`` uses the real column schema (audit_id UUID, action_type,
  user_id, input_summary) instead of the pre-fix crash-on-first-call
  kwargs (action_details, performed_by_id).
* Every endpoint resolves the patient through ``get_current_clinic_id``
  so cross-clinic reads / writes are impossible.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, List, Optional

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints import adverse_events
from app.db.database import get_db
from app.models.adverse_event import AdverseEvent
from app.models.ai_audit_log import AIAuditLog
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient


# ── Mocks ──────────────────────────────────────────────────────────────

class _FakeQuery:
    def __init__(self, result: Any = None):
        self._result = result

    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def all(self) -> List[Any]:
        if self._result is None:
            return []
        return self._result if isinstance(self._result, list) else [self._result]

    def first(self):
        if self._result is None:
            return None
        return self._result[0] if isinstance(self._result, list) and self._result else self._result


class _FakeDB:
    def __init__(self):
        self.added: list = []
        self.committed = False
        self.refreshed: list = []
        self._results: dict = {}
        self._next_id = 100

    def set_result(self, model, result):
        self._results[model] = result

    def query(self, model):
        return _FakeQuery(self._results.get(model, []))

    def add(self, obj):
        self.added.append(obj)
        if hasattr(obj, "id") and getattr(obj, "id", None) is None:
            obj.id = self._next_id
            self._next_id += 1

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        self.refreshed.append(obj)
        # Simulate DB-populated timestamps on refresh (model uses onset_date)
        for field in ("reported_at", "onset_date"):
            if getattr(obj, field, None) is None:
                setattr(obj, field, datetime.now(timezone.utc))


def _patient(patient_id: int = 1, clinic_id: int = 1, user_id: int = 10, name: Optional[str] = "Test Patient"):
    return SimpleNamespace(id=patient_id, user_id=user_id, clinic_id=clinic_id, name=name)


def _token_data(user_id: int = 10, role: str = "patient"):
    return SimpleNamespace(id=user_id, role=role)


def _build_client(
    db: _FakeDB,
    patient: SimpleNamespace | None = None,
    clinic_id: int = 1,
    token=None,
) -> TestClient:
    app = FastAPI()
    app.include_router(adverse_events.router, prefix="/api/adverse-events")

    def _db_dep():
        yield db

    def _user_dep():
        return token or _token_data()

    def _clinic_dep():
        return clinic_id

    app.dependency_overrides[get_db] = _db_dep
    app.dependency_overrides[get_current_user] = _user_dep
    app.dependency_overrides[get_current_clinic_id] = _clinic_dep

    # Seed the patient lookup unless test overrides explicitly
    if patient is not None:
        db.set_result(Patient, [patient])
    return TestClient(app)


# ── Tests ──────────────────────────────────────────────────────────────

class TestReportAdverseEvent:
    """POST /api/adverse-events/"""

    def test_creates_event_and_audit_log(self):
        db = _FakeDB()
        patient = _patient()
        db.set_result(DoctorPatient, None)  # no active doctor assignment
        client = _build_client(db, patient=patient)

        response = client.post(
            "/api/adverse-events/",
            json={
                "event_type": "fall",
                "severity": "moderate",
                "description": "Patient slipped during balance exercise, no injury.",
            },
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["event_type"] == "fall"
        assert body["severity"] == "moderate"
        assert body["status"] == "reported"

        # Adverse event + audit log should both be staged
        events = [o for o in db.added if isinstance(o, AdverseEvent)]
        audits = [o for o in db.added if isinstance(o, AIAuditLog)]
        assert len(events) == 1
        assert len(audits) == 1
        assert db.committed is True

        # Audit log uses the correct schema (was the production crash)
        audit = audits[0]
        assert audit.action_type == "adverse_event_reported"
        assert audit.user_id == patient.user_id
        assert audit.audit_id  # UUID generated
        assert "fall" in (audit.input_summary or "")
        assert "moderate" in (audit.input_summary or "")
        # requires_review should be 'false' for non-severe
        assert audit.requires_review == "false"

    def test_severe_event_flags_audit_requires_review(self):
        db = _FakeDB()
        db.set_result(DoctorPatient, None)
        client = _build_client(db, patient=_patient())

        response = client.post(
            "/api/adverse-events/",
            json={
                "event_type": "adverse_reaction",
                "severity": "severe",
                "description": "Anaphylactic reaction to new medication.",
            },
        )
        assert response.status_code == 201

        audit = next(o for o in db.added if isinstance(o, AIAuditLog))
        assert audit.requires_review == "true"

    def test_description_too_short_rejected(self):
        client = _build_client(_FakeDB(), patient=_patient())
        response = client.post(
            "/api/adverse-events/",
            json={"event_type": "fall", "severity": "mild", "description": "short"},
        )
        assert response.status_code == 422

    def test_missing_required_fields_rejected(self):
        client = _build_client(_FakeDB(), patient=_patient())
        response = client.post(
            "/api/adverse-events/",
            json={"event_type": "fall"},  # missing severity & description
        )
        assert response.status_code == 422

    def test_patient_in_wrong_clinic_returns_404(self):
        """Clinic isolation — caller's clinic does not match the patient."""
        db = _FakeDB()
        # No patient seeded for this clinic → Patient query returns []
        client = _build_client(db, patient=None)

        response = client.post(
            "/api/adverse-events/",
            json={
                "event_type": "fall",
                "severity": "mild",
                "description": "Tripped on rug, no injury sustained.",
            },
        )
        assert response.status_code == 404

    def test_explicit_occurred_at_is_preserved(self):
        db = _FakeDB()
        db.set_result(DoctorPatient, None)
        client = _build_client(db, patient=_patient())

        earlier = datetime(2026, 3, 1, 10, 30, tzinfo=timezone.utc)
        response = client.post(
            "/api/adverse-events/",
            json={
                "event_type": "pain_increase",
                "severity": "moderate",
                "description": "Sharp pain returned after shoulder exercise.",
                "occurred_at": earlier.isoformat(),
            },
        )
        assert response.status_code == 201

        event = next(o for o in db.added if isinstance(o, AdverseEvent))
        # API maps occurred_at -> model.onset_date; the original column is
        # intentionally distinct from the public field name.
        assert event.onset_date == earlier

    def test_event_code_is_generated(self):
        db = _FakeDB()
        db.set_result(DoctorPatient, None)
        client = _build_client(db, patient=_patient())

        response = client.post(
            "/api/adverse-events/",
            json={
                "event_type": "fall",
                "severity": "mild",
                "description": "Tripped during gait training, steadied self.",
            },
        )
        assert response.status_code == 201

        event = next(o for o in db.added if isinstance(o, AdverseEvent))
        assert event.event_code, "event_code is NOT NULL on the model — handler must populate it"
        assert event.event_code.startswith("AE-"), f"unexpected event_code format: {event.event_code}"

    def test_related_exercise_id_maps_to_exercise_id_column(self):
        db = _FakeDB()
        db.set_result(DoctorPatient, None)
        client = _build_client(db, patient=_patient())

        response = client.post(
            "/api/adverse-events/",
            json={
                "event_type": "adverse_reaction",
                "severity": "moderate",
                "description": "Mild skin rash noticed after warm-up.",
                "related_exercise_id": 77,
            },
        )
        assert response.status_code == 201

        event = next(o for o in db.added if isinstance(o, AdverseEvent))
        # Wire field `related_exercise_id` must be persisted to model.exercise_id
        assert event.exercise_id == 77
        # Response echoes the public field name
        assert response.json()["related_exercise_id"] == 77


class TestGetMyAdverseEvents:
    """GET /api/adverse-events/"""

    def test_returns_patient_events(self):
        db = _FakeDB()
        events = [
            SimpleNamespace(
                id=1,
                patient_id=1,
                event_type="fall",
                severity="moderate",
                description="Slipped on wet floor",
                exercise_id=None,
                onset_date=datetime(2026, 4, 1, tzinfo=timezone.utc),
                reported_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
                status="reported",
            ),
        ]
        db.set_result(AdverseEvent, events)
        client = _build_client(db, patient=_patient())

        response = client.get("/api/adverse-events/")
        assert response.status_code == 200
        body = response.json()
        assert len(body) == 1
        assert body[0]["event_type"] == "fall"

    def test_empty_result_returns_empty_list(self):
        db = _FakeDB()
        db.set_result(AdverseEvent, [])
        client = _build_client(db, patient=_patient())

        response = client.get("/api/adverse-events/")
        assert response.status_code == 200
        assert response.json() == []

    def test_cross_clinic_patient_returns_404(self):
        db = _FakeDB()
        client = _build_client(db, patient=None)  # no patient in this clinic

        response = client.get("/api/adverse-events/")
        assert response.status_code == 404


class TestGetAdverseEventById:
    """GET /api/adverse-events/{event_id}"""

    def test_returns_event_when_owned_by_patient(self):
        db = _FakeDB()
        event = SimpleNamespace(
            id=42,
            patient_id=1,
            event_type="adverse_reaction",
            severity="severe",
            description="Allergic rash after new medication",
            exercise_id=None,
            onset_date=datetime(2026, 4, 2, tzinfo=timezone.utc),
            reported_at=datetime(2026, 4, 2, tzinfo=timezone.utc),
            status="reported",
        )
        db.set_result(AdverseEvent, event)
        client = _build_client(db, patient=_patient())

        response = client.get("/api/adverse-events/42")
        assert response.status_code == 200
        assert response.json()["id"] == 42

    def test_returns_404_when_event_not_found(self):
        db = _FakeDB()
        db.set_result(AdverseEvent, None)
        client = _build_client(db, patient=_patient())

        response = client.get("/api/adverse-events/999")
        assert response.status_code == 404

    def test_returns_404_when_patient_outside_clinic(self):
        db = _FakeDB()
        client = _build_client(db, patient=None)
        response = client.get("/api/adverse-events/1")
        assert response.status_code == 404
