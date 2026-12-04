"""Contract tests for /api/patient/about-safety and /api/patient/safety-reports.

TestClient plus dependency overrides — no DB, no network, matching
tests/api/test_adverse_events_endpoints.py.

What these lock in:

* A caregiver invite that was sent but never accepted, or one that was revoked,
  must never appear as someone who can see the patient's record. The fake
  session cannot execute SQL, so the query's WHERE clauses are captured and
  asserted directly — deleting either filter is the regression that would tell a
  patient the wrong people have access.
* `update_required` fails OPEN. No version, no floor, or an unparseable either
  side must never lock a patient out of a rehabilitation app.
* A safety report lands in AdverseEvent as untriaged (`severity="unknown"`,
  `status="reported"`), and a technical report lands in the support tables with
  a `sender_role` the CHECK constraint accepts.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints import about_safety
from app.core import rate_limit
from app.db.database import get_db
from app.models.adverse_event import AdverseEvent
from app.models.caregiver import CaregiverLink
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.support import SupportConversation, SupportMessage


# ── Fake session ───────────────────────────────────────────────────────


class _FakeQuery:
    def __init__(self, result: Any, key: Any, sink: Dict[Any, List[str]]):
        self._result = result if isinstance(result, list) else ([] if result is None else [result])
        self._key = key
        self._sink = sink

    def filter(self, *clauses):
        self._sink.setdefault(self._key, []).extend(str(c) for c in clauses)
        return self

    def outerjoin(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def all(self) -> List[Any]:
        return self._result

    def first(self):
        return self._result[0] if self._result else None


class _FakeDB:
    def __init__(self):
        self.added: list = []
        self.committed = False
        self.filters: Dict[Any, List[str]] = {}
        self._results: Dict[Any, Any] = {}
        self._next_id = 500

    def set_result(self, key, result):
        self._results[key] = result

    def query(self, *entities):
        key = entities[0] if len(entities) == 1 else entities
        return _FakeQuery(self._results.get(key, []), key, self.filters)

    def add(self, obj):
        self.added.append(obj)
        if getattr(obj, "id", None) is None:
            obj.id = self._next_id
            self._next_id += 1

    def flush(self):
        pass

    def commit(self):
        self.committed = True


def _patient(patient_id: int = 7, user_id: int = 10, clinic_id: int = 1):
    return SimpleNamespace(id=patient_id, user_id=user_id, clinic_id=clinic_id)


def _caregiver(name="Aziza", relation="spouse", **flags):
    defaults = dict(
        can_view_progress=True,
        can_view_exercises=True,
        can_view_pain_reports=False,
        can_view_observations=False,
        can_receive_alerts=True,
        can_log_exercises=False,
        can_message_doctor=False,
    )
    defaults.update(flags)
    return SimpleNamespace(
        caregiver_name=name,
        relation_type=relation,
        accepted_at=datetime(2026, 7, 2, tzinfo=timezone.utc),
        **defaults,
    )


def _build_client(db: _FakeDB, role: str = "patient", clinic_id: int = 1) -> TestClient:
    app = FastAPI()
    app.state.limiter = rate_limit.limiter
    app.include_router(about_safety.router, prefix="/api")

    def _db_dep():
        yield db

    async def _user_dep():
        return SimpleNamespace(id=10, role=role)

    def _clinic_dep():
        return clinic_id

    app.dependency_overrides[get_db] = _db_dep
    app.dependency_overrides[get_current_user] = _user_dep
    app.dependency_overrides[get_current_clinic_id] = _clinic_dep
    return TestClient(app)


# ── Pure helpers ───────────────────────────────────────────────────────


class TestUpdateRequired:
    def test_fails_open_on_every_uncertainty(self):
        # No floor, no client version, or unparseable either side -> never force.
        assert about_safety._update_required("2026.01.0", None) is False
        assert about_safety._update_required(None, "2026.08.0") is False
        assert about_safety._update_required("", "2026.08.0") is False
        assert about_safety._update_required("beta", "2026.08.0") is False
        assert about_safety._update_required("2026.08.0", "latest") is False

    def test_compares_numerically_not_lexically(self):
        # "2026.9" > "2026.10" as strings; the comparison must not be textual.
        assert about_safety._update_required("2026.9.0", "2026.10.0") is True
        assert about_safety._update_required("2026.10.0", "2026.9.0") is False
        assert about_safety._update_required("2026.08.0", "2026.08.0") is False

    def test_lang_defaults_to_uzbek(self):
        assert about_safety._pick_lang(None) == "uz"
        assert about_safety._pick_lang("de") == "uz"
        assert about_safety._pick_lang("RU") == "ru"
        assert about_safety._pick_lang("en-US") == "en"


# ── GET /about-safety ──────────────────────────────────────────────────


class TestAboutSafety:
    def test_returns_screen_payload_with_caregiver_permissions(self):
        db = _FakeDB()
        db.set_result(Patient, [_patient()])
        db.set_result((DoctorPatient, __import__("app.models.user", fromlist=["User"]).User), [])
        db.set_result(CaregiverLink, [_caregiver()])
        response = _build_client(db).get("/api/patient/about-safety?lang=en")

        assert response.status_code == 200, response.text
        body = response.json()

        caregiver = body["data_access"]["caregivers"][0]
        assert caregiver["name"] == "Aziza"
        assert caregiver["relation"] == "spouse"
        # Only the granted flags, and named for a patient rather than by column.
        assert set(caregiver["permissions"]) == {"progress", "exercises", "alerts"}

        assert body["ai"] == {"requires_doctor_approval": True}
        assert "research" not in body
        # No emergency numbers are served (owner decision 2026-10-08, "Remove all").
        assert body["emergency"]["numbers"] == []
        assert "emergency" in body["copy"]["emergency_title"].lower()
        assert body["copy_version"] == about_safety.COPY_VERSION

    def test_unaccepted_and_revoked_caregivers_are_excluded_by_the_query(self):
        db = _FakeDB()
        db.set_result(Patient, [_patient()])
        db.set_result(CaregiverLink, [])
        _build_client(db).get("/api/patient/about-safety")

        clauses = " ".join(db.filters.get(CaregiverLink, []))
        assert "is_active" in clauses
        assert "accepted_at IS NOT NULL" in clauses

    def test_the_screen_claims_no_patient_consent_for_ai_only_the_doctors_confirmation(self):
        """Owner decision 2026-10-09: there is no patient consent-for-AI record; the doctor's
        review and confirmation of the plan is the gate. The screen says exactly that, in every
        language, and reads no consent table to say it."""
        for lang in ("en", "ru", "uz"):
            db = _FakeDB()
            db.set_result(Patient, [_patient()])
            db.set_result(CaregiverLink, [])

            response = _build_client(db).get(f"/api/patient/about-safety?lang={lang}")

            assert response.status_code == 200, response.text
            body = response.json()
            assert body["ai"] == {"requires_doctor_approval": True}, body["ai"]
            assert "research" not in body
            assert "consent" not in response.text.lower(), response.text
            queried = {getattr(key, "__tablename__", None) for key in db.filters}
            assert queried <= {"patients", "caregiver_links", None}, queried

    def test_missing_patient_profile_is_404(self):
        db = _FakeDB()
        db.set_result(Patient, [])
        assert _build_client(db).get("/api/patient/about-safety").status_code == 404

    def test_non_patient_is_rejected(self):
        db = _FakeDB()
        db.set_result(Patient, [_patient()])
        assert _build_client(db, role="doctor").get("/api/patient/about-safety").status_code == 403


# ── POST /safety-reports ───────────────────────────────────────────────


class TestSafetyReports:
    def test_safety_report_creates_one_untriaged_adverse_event(self):
        db = _FakeDB()
        db.set_result(Patient, [_patient()])

        response = _build_client(db).post(
            "/api/patient/safety-reports",
            json={
                "kind": "safety",
                "message": "The exercise made my chest hurt.",
                "context": {"screen": "about_safety", "app_version": "2026.08"},
            },
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["routed_to"] == "clinical_review"
        assert body["report_id"].startswith("AE-")

        events = [o for o in db.added if isinstance(o, AdverseEvent)]
        assert len(events) == 1
        event = events[0]
        assert event.status == "reported"
        # Untriaged, NOT a real severity band that would inflate or bury it.
        assert event.severity == "unknown"
        assert event.reported_by_role == "patient"
        assert event.clinic_id == 1
        assert "chest hurt" in event.description
        assert "2026.08" in event.description
        assert db.committed is True

    def test_technical_report_goes_to_support_not_clinical_review(self):
        db = _FakeDB()
        db.set_result(Patient, [_patient()])

        response = _build_client(db).post(
            "/api/patient/safety-reports",
            json={"kind": "technical", "message": "The plan screen will not load."},
        )

        assert response.status_code == 201, response.text
        assert response.json()["routed_to"] == "support"

        assert not [o for o in db.added if isinstance(o, AdverseEvent)]
        conversations = [o for o in db.added if isinstance(o, SupportConversation)]
        messages = [o for o in db.added if isinstance(o, SupportMessage)]
        assert len(conversations) == 1
        assert len(messages) == 1
        # support_messages_sender_check allows only 'user' | 'ai'.
        assert messages[0].sender_role == "user"
        assert messages[0].conversation_id == conversations[0].id

    def test_unknown_kind_is_rejected(self):
        db = _FakeDB()
        db.set_result(Patient, [_patient()])
        response = _build_client(db).post(
            "/api/patient/safety-reports",
            json={"kind": "billing", "message": "hello"},
        )
        assert response.status_code == 422

    def test_blank_and_oversized_messages_are_rejected(self):
        db = _FakeDB()
        db.set_result(Patient, [_patient()])
        client = _build_client(db)

        assert (
            client.post(
                "/api/patient/safety-reports", json={"kind": "safety", "message": "   "}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/patient/safety-reports", json={"kind": "safety", "message": "x" * 2001}
            ).status_code
            == 422
        )
        assert not db.added
