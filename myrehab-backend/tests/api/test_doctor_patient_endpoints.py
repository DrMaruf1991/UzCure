from datetime import datetime, timezone
from types import SimpleNamespace

from app.api.endpoints import doctor_patient


class _Query:
    def __init__(self, first_result=None, all_result=None):
        self._first_result = first_result
        self._all_result = all_result or []

    def filter(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def group_by(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def offset(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def subquery(self):
        return self

    def first(self):
        return self._first_result

    def all(self):
        return self._all_result


class _FakeDB:
    def __init__(self, query_results):
        self._query_results = list(query_results)
        self._cursor = 0
        self.added = []
        self.committed = False

    def query(self, *args, **kwargs):
        if self._cursor >= len(self._query_results):
            raise AssertionError("Unexpected extra query call")
        result = self._query_results[self._cursor]
        self._cursor += 1
        return result

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = 501
        if getattr(obj, "created_at", None) is None:
            obj.created_at = datetime.now(timezone.utc)

    def flush(self):
        pass


def _doctor_user() -> SimpleNamespace:
    return SimpleNamespace(id=7, role="doctor")


def test_doctor_patient_router_has_expected_endpoints():
    route_map = {(route.path, tuple(sorted(route.methods or []))) for route in doctor_patient.router.routes}

    assert ("/clinic-patients", ("GET",)) in route_map
    assert ("/my", ("GET",)) in route_map
    assert ("/patient/{patient_id}", ("GET",)) in route_map
    assert ("/assign", ("POST",)) in route_map
    assert ("/unassign/{patient_id}", ("DELETE",)) in route_map
    assert ("/check/{patient_id}", ("GET",)) in route_map
    assert ("/add-patient-with-plan", ("POST",)) in route_map


def test_assign_patient_resolves_patient_reference(monkeypatch):
    resolved_patient = SimpleNamespace(id=44)

    monkeypatch.setattr(doctor_patient, "get_active_doctor_membership", lambda db, doctor_user_id, clinic_id: object())
    monkeypatch.setattr(doctor_patient, "_resolve_or_enroll_patient", lambda db, patient_id, clinic_id: resolved_patient)

    db = _FakeDB([
        _Query(first_result=None),  # existing assignment
    ])

    result = doctor_patient.assign_patient_to_doctor(
        request=doctor_patient.AssignPatientRequest(patient_id=3001),
        current_user=_doctor_user(),
        db=db,
        clinic_id=1,
    )

    assert db.committed is True
    assert result.patient_id == 44
    assert result.doctor_id == 7
    assert isinstance(result.created_at, datetime)


def test_unassign_patient_resolves_patient_reference(monkeypatch):
    resolved_patient = SimpleNamespace(id=44)
    assignment = SimpleNamespace(
        doctor_id=7,
        patient_id=44,
        clinic_id=1,
        status="active",
        assigned_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
        episode_started_at=None,
        episode_ended_at=None,
        ended_reason=None,
    )

    monkeypatch.setattr(doctor_patient, "get_patient_or_404", lambda db, patient_id, clinic_id: resolved_patient)

    db = _FakeDB([
        _Query(all_result=[assignment]),
    ])

    result = doctor_patient.unassign_patient(
        patient_id=3001,
        current_user=_doctor_user(),
        db=db,
        clinic_id=1,
    )

    assert result["patient_id"] == 44
    assert assignment.status == "inactive"
    assert assignment.ended_reason == "unassigned"
    assert db.committed is True


def test_get_patient_detail_uses_resolved_patient_id_for_ownership(monkeypatch):
    patient = SimpleNamespace(id=44, user_id=101, name="Ali", phone="+998901111111", diagnosis="dx",
                              user=SimpleNamespace(full_name="Ali Karimov", phone="+998901111111"), display_name="Ali Karimov")
    link = SimpleNamespace(role="primary", created_at=datetime.now(timezone.utc))

    monkeypatch.setattr(doctor_patient, "get_patient_or_404", lambda db, patient_id, clinic_id: patient)
    monkeypatch.setattr(doctor_patient, "verify_doctor_owns_patient", lambda db, doctor_user_id, patient_id, clinic_id: link)

    result = doctor_patient.get_patient_detail(
        patient_id=3001,
        current_user=_doctor_user(),
        db=_FakeDB([]),
        clinic_id=1,
    )

    assert result.patient_id == 44
    assert result.assignment_role == "primary"


def test_check_ownership_uses_resolved_patient_id(monkeypatch):
    patient = SimpleNamespace(id=44)

    monkeypatch.setattr(doctor_patient, "get_patient_or_404", lambda db, patient_id, clinic_id: patient)

    db = _FakeDB([
        _Query(first_result=SimpleNamespace(role="primary")),
    ])

    result = doctor_patient.check_ownership(
        patient_id=3001,
        current_user=_doctor_user(),
        db=db,
        clinic_id=1,
    )

    assert result["patient_id"] == 44
    assert result["is_assigned"] is True


def test_get_my_patients_returns_assigned_list():
    now = datetime.now(timezone.utc)
    row = (
        SimpleNamespace(role="primary", created_at=now),
        SimpleNamespace(id=44, user_id=101, name="Ali", phone="+998901111111", diagnosis="dx"),
        SimpleNamespace(full_name="Ali Karimov", phone="+998901111111"),
    )
    db = _FakeDB([
        _Query(all_result=[row]),
    ])

    result = doctor_patient.get_my_patients(
        current_user=_doctor_user(),
        skip=0,
        limit=50,
        db=db,
        clinic_id=1,
    )

    assert len(result) == 1
    assert result[0].patient_id == 44
    assert result[0].assignment_role == "primary"
    assert result[0].name == "Ali Karimov"


def test_get_my_patients_uses_assigned_at_when_available():
    now_created = datetime.now(timezone.utc)
    now_assigned = datetime(2026, 4, 10, tzinfo=timezone.utc)
    row = (
        SimpleNamespace(role="primary", created_at=now_created, assigned_at=now_assigned),
        SimpleNamespace(id=45, user_id=102, name="Vali", phone="+998902222222", diagnosis="dx2"),
        SimpleNamespace(full_name="Vali Toshev", phone="+998902222222"),
    )
    db = _FakeDB([
        _Query(all_result=[row]),
    ])

    result = doctor_patient.get_my_patients(
        current_user=_doctor_user(),
        skip=0,
        limit=50,
        db=db,
        clinic_id=1,
    )

    assert len(result) == 1
    assert result[0].assigned_at == now_assigned


def test_get_my_patients_deduplicates_duplicate_active_links():
    now = datetime.now(timezone.utc)
    patient = SimpleNamespace(id=46, user_id=103, name="Sami", phone="+998903333333", diagnosis="dx3")
    user = SimpleNamespace(full_name="Sami Yusupov", phone="+998903333333")
    duplicate_rows = [
        (SimpleNamespace(role="primary", created_at=now, assigned_at=now), patient, user),
        (SimpleNamespace(role="consultant", created_at=now, assigned_at=now), patient, user),
    ]
    db = _FakeDB([
        _Query(all_result=duplicate_rows),
    ])

    result = doctor_patient.get_my_patients(
        current_user=_doctor_user(),
        skip=0,
        limit=50,
        db=db,
        clinic_id=1,
    )

    assert len(result) == 1
    assert result[0].patient_id == 46


