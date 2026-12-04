"""Contract tests for /api/caregiver/patients — the caregiver's own screens.

What these lock in:

* A withheld section is `null`, never `[]`. An empty progress list says "they
  did nothing this week" and would send a family member to the phone; a
  withheld one says "that is not mine to see". If those two ever collapse into
  the same payload the app starts making the first claim on the patient's
  behalf every time they mean the second.
* Each section is gated on its OWN flag. Before this, `can_view_pain_reports`,
  `can_view_observations`, `can_message_doctor` and the new labs flag were read
  nowhere in `app/` — eight switches on the patient's privacy screen, four of
  which moved nothing.
* Revoking access removes the patient from scope immediately, on the same
  `active_caregiver_link_filter` the list and the per-patient gate both use, so
  the two cannot disagree about who is in scope.
* Lab rows carry values, not the clinician's notes. "Test results" is the
  numbers and whether they are in range; `notes` is what a doctor wrote for
  other doctors.
"""

from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.endpoints import caregiver_scope
from app.db.database import get_db
from app.models.caregiver import CaregiverAlert, CaregiverLink
from app.models.daily_task import DailyTask
from app.models.gamification import PatientPoints
from app.models.patient_lab_result import PatientLabResult
from app.models.user import User

CREATED = datetime(2026, 7, 20, 9, 0, tzinfo=timezone.utc)
PATIENT = SimpleNamespace(id=7, user_id=10, clinic_id=1)


class _FakeQuery:
    def __init__(self, result: Any):
        self._result = result if isinstance(result, list) else ([] if result is None else [result])

    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def group_by(self, *a, **k):
        return self

    def limit(self, *a, **k):
        return self

    def all(self) -> List[Any]:
        return self._result

    def first(self):
        return self._result[0] if self._result else None


class _FakeDB:
    def __init__(self):
        self._results: Dict[Any, Any] = {}

    def set_result(self, key, result):
        self._results[key] = result

    def query(self, *entities):
        # The only multi-entity query here is the (link_id, COUNT(*)) rollup
        # behind `unread_alerts`; everything else is keyed by its model.
        if len(entities) > 1:
            return _FakeQuery(self._results.get("unread_counts", []))
        return _FakeQuery(self._results.get(entities[0], []))


def _link(**overrides) -> CaregiverLink:
    link = CaregiverLink(patient_id=7, caregiver_name="Kamola", relation_type="daughter")
    defaults = dict(
        id=12,
        caregiver_user_id=99,
        accepted_at=CREATED,
        created_at=CREATED,
        is_active=True,
        can_view_progress=True,
        can_view_exercises=True,
        can_view_pain_reports=True,
        can_view_observations=True,
        can_receive_alerts=True,
        can_log_exercises=True,
        can_message_doctor=False,
        can_view_labs=False,
    )
    defaults.update(overrides)
    for field, value in defaults.items():
        setattr(link, field, value)
    link.patient = PATIENT
    return link


def _task(id_=1, completed=False) -> SimpleNamespace:
    return SimpleNamespace(
        id=id_,
        exercise_name="Bridge",
        exercise_description=None,
        prescribed_sets=3,
        prescribed_reps=10,
        prescribed_duration_minutes=5,
        is_completed=completed,
        scheduled_date=date(2026, 9, 5),
    )


def _lab() -> SimpleNamespace:
    return SimpleNamespace(
        test_name="hba1c",
        value=7.4,
        unit="%",
        reference_min=4.0,
        reference_max=5.6,
        is_abnormal=True,
        collected_at=CREATED,
        notes="Discuss insulin titration with endocrinology",
        is_current=True,
    )


def _db(link=None, *, tasks=(), labs=(), alerts=(), points=None, unread=()) -> _FakeDB:
    db = _FakeDB()
    db.set_result(CaregiverLink, [link] if link is not None else [])
    db.set_result(User, [SimpleNamespace(id=10, full_name="Anvar")])
    db.set_result(DailyTask, list(tasks))
    db.set_result(PatientLabResult, list(labs))
    db.set_result(CaregiverAlert, list(alerts))
    db.set_result(PatientPoints, [points] if points is not None else [])
    db.set_result("unread_counts", list(unread))
    return db


def _client(db: _FakeDB, role: str = "caregiver") -> TestClient:
    app = FastAPI()
    app.include_router(caregiver_scope.router, prefix="/api")

    def _db_dep():
        yield db

    async def _user_dep():
        return SimpleNamespace(id=99, role=role)

    app.dependency_overrides[get_db] = _db_dep
    app.dependency_overrides[get_current_user] = _user_dep
    return TestClient(app)


# ── The list ───────────────────────────────────────────────────────────


class TestScopeList:
    def test_lists_the_patients_who_share_with_this_caregiver(self):
        response = _client(_db(_link())).get("/api/caregiver/patients")
        assert response.status_code == 200

        patient = response.json()["patients"][0]
        assert patient["patient_id"] == 7
        assert patient["name"] == "Anvar"
        assert patient["relation"] == "daughter"
        assert patient["added_at"] == "2026-07-20"
        assert patient["permissions"]["progress"] is True
        assert patient["permissions"]["labs"] is False

    def test_unread_alerts_are_counted_per_patient(self):
        db = _db(_link(), unread=[(12, 3)])
        patient = _client(db).get("/api/caregiver/patients").json()["patients"][0]
        assert patient["unread_alerts"] == 3

    def test_a_patient_with_nothing_unread_reports_zero(self):
        patient = _client(_db(_link())).get("/api/caregiver/patients").json()["patients"][0]
        assert patient["unread_alerts"] == 0

    def test_a_caregiver_with_no_links_gets_an_empty_list(self):
        assert _client(_db(None)).get("/api/caregiver/patients").json() == {"patients": []}

    def test_only_caregivers_may_call_it(self):
        assert (
            _client(_db(_link()), role="patient").get("/api/caregiver/patients").status_code == 403
        )
        assert (
            _client(_db(_link()), role="doctor").get("/api/caregiver/patients").status_code == 403
        )


# ── The by-id bundle ───────────────────────────────────────────────────


class TestScopedPatientDetail:
    def test_granted_sections_are_present(self):
        db = _db(
            _link(can_view_labs=True),
            tasks=[_task(1, completed=True), _task(2)],
            labs=[_lab()],
            points=SimpleNamespace(current_streak=4, total_points=120, level=2),
        )
        body = _client(db).get("/api/caregiver/patients/7").json()

        assert body["today"]["total"] == 2
        assert body["today"]["completed"] == 1
        assert body["today"]["tasks"][0]["exercise_name"] == "Bridge"
        assert body["progress"]["current_streak"] == 4
        assert body["labs"][0]["test_name"] == "hba1c"
        assert body["alerts"] == []

    def test_a_withheld_section_is_null_not_empty(self):
        # The distinction the whole endpoint is built around.
        db = _db(_link(can_view_progress=False, can_view_exercises=False))
        body = _client(db).get("/api/caregiver/patients/7").json()

        assert body["progress"] is None
        assert body["today"] is None
        # Granted-and-empty still reads as a list, so the client can tell them
        # apart without consulting `permissions`.
        assert body["alerts"] == []

    def test_labs_are_withheld_by_default(self):
        # `can_view_labs` defaults FALSE (migration v1104): an existing family
        # member must not inherit the patient's bloodwork.
        db = _db(_link(), labs=[_lab()])
        assert _client(db).get("/api/caregiver/patients/7").json()["labs"] is None

    def test_labs_carry_values_not_clinician_notes(self):
        db = _db(_link(can_view_labs=True), labs=[_lab()])
        response = _client(db).get("/api/caregiver/patients/7")

        assert "endocrinology" not in response.text
        lab = response.json()["labs"][0]
        assert lab["value"] == 7.4
        assert lab["reference_max"] == 5.6
        assert lab["is_abnormal"] is True

    def test_permissions_are_reported_alongside_the_nulls(self):
        # So the client renders "not shared" rather than guessing from a null.
        db = _db(_link(can_view_progress=False))
        body = _client(db).get("/api/caregiver/patients/7").json()
        assert body["permissions"]["progress"] is False
        assert body["progress"] is None

    def test_every_section_flag_is_a_real_permission_key(self):
        from app.models.caregiver import PERMISSION_COLUMNS

        assert {"exercises", "progress", "alerts", "labs"} <= set(PERMISSION_COLUMNS)

    def test_a_revoked_link_is_out_of_scope(self):
        # `_db(None)` is what the shared active-link filter returns once
        # `is_active` flips, for both the list and this gate.
        assert _client(_db(None)).get("/api/caregiver/patients/7").status_code == 403

    def test_another_caregivers_patient_is_403_not_404(self):
        assert _client(_db(None)).get("/api/caregiver/patients/12345").status_code == 403
