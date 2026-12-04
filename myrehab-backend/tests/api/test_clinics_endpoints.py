from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.api.endpoints import clinics
from app.models.clinic import Clinic
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient


class _FakeQuery:
    def __init__(self, result=None):
        self._result = result

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._result


class _FakeDB:
    def __init__(self, existing_clinic=None, commit_error: IntegrityError | None = None):
        self._existing_clinic = existing_clinic
        self._commit_error = commit_error
        self.added = []
        self.committed = False
        self.rolled_back = False
        self.refreshed = []

    def query(self, model):
        if model is Clinic:
            return _FakeQuery(result=self._existing_clinic)
        return _FakeQuery(result=None)

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        if self._commit_error is not None:
            raise self._commit_error
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def refresh(self, obj):
        self.refreshed.append(obj)
        if getattr(obj, "id", None) is None:
            obj.id = 2


def _admin_user():
    return SimpleNamespace(id=1, role="admin")


def test_create_clinic_returns_409_for_existing_slug():
    existing = Clinic(id=1, name="Existing", slug="existing")
    db = _FakeDB(existing_clinic=existing)
    req = clinics.ClinicCreate(name="New", slug="existing")

    with pytest.raises(HTTPException) as exc:
        clinics.create_clinic(req=req, db=db, current_user=_admin_user())

    assert exc.value.status_code == 409
    assert "already exists" in str(exc.value.detail)


def test_create_clinic_returns_409_for_slug_integrity_error():
    db_error = IntegrityError(
        "INSERT INTO clinics ...",
        {},
        Exception('duplicate key value violates unique constraint "clinics_slug_key"'),
    )
    db = _FakeDB(commit_error=db_error)
    req = clinics.ClinicCreate(name="Any", slug="dup-slug")

    with pytest.raises(HTTPException) as exc:
        clinics.create_clinic(req=req, db=db, current_user=_admin_user())

    assert db.rolled_back is True
    assert exc.value.status_code == 409
    assert "already exists" in str(exc.value.detail)


def test_create_clinic_returns_409_for_sequence_pk_integrity_error():
    db_error = IntegrityError(
        "INSERT INTO clinics ...",
        {},
        Exception('duplicate key value violates unique constraint "clinics_pkey"'),
    )
    db = _FakeDB(commit_error=db_error)
    req = clinics.ClinicCreate(name="Any", slug="safe-slug")

    with pytest.raises(HTTPException) as exc:
        clinics.create_clinic(req=req, db=db, current_user=_admin_user())

    assert db.rolled_back is True
    assert exc.value.status_code == 409
    assert "sequence is out of sync" in str(exc.value.detail)


class _DetachFakeQuery:
    def __init__(self, result=None):
        self._result = result

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        if isinstance(self._result, list):
            return self._result[0] if self._result else None
        return self._result

    def all(self):
        if isinstance(self._result, list):
            return self._result
        if self._result is None:
            return []
        return [self._result]


class _DetachFakeDB:
    def __init__(self, clinic_obj, membership_obj, assignments):
        self._clinic_obj = clinic_obj
        self._membership_obj = membership_obj
        self._assignments = assignments
        self.committed = False

    def query(self, model):
        if model is Clinic:
            return _DetachFakeQuery(result=self._clinic_obj)
        if model is DoctorClinicMembership:
            return _DetachFakeQuery(result=self._membership_obj)
        if model is DoctorPatient:
            return _DetachFakeQuery(result=self._assignments)
        return _DetachFakeQuery(result=None)

    def commit(self):
        self.committed = True


def test_detach_doctor_from_clinic_success():
    clinic_obj = SimpleNamespace(id=1)
    membership_obj = SimpleNamespace(status="active", left_at=None)
    assignment = SimpleNamespace(status="active", episode_ended_at=None, ended_reason=None)
    db = _DetachFakeDB(clinic_obj=clinic_obj, membership_obj=membership_obj, assignments=[assignment])

    result = clinics.detach_doctor_from_clinic(
        clinic_id=1,
        doctor_user_id=22,
        db=db,
        current_user=_admin_user(),
    )

    assert result["status"] == "doctor_detached"
    assert result["clinic_id"] == 1
    assert membership_obj.status == "left"
    assert membership_obj.left_at is not None
    assert assignment.status == "transferred"
    assert assignment.episode_ended_at is not None
    assert assignment.ended_reason == "doctor_removed_from_clinic"
    assert db.committed is True


def test_detach_doctor_from_clinic_missing_active_membership():
    clinic_obj = SimpleNamespace(id=1)
    db = _DetachFakeDB(clinic_obj=clinic_obj, membership_obj=None, assignments=[])

    with pytest.raises(HTTPException) as exc:
        clinics.detach_doctor_from_clinic(
            clinic_id=1,
            doctor_user_id=999,
            db=db,
            current_user=_admin_user(),
        )

    assert exc.value.status_code == 404
    assert "Active doctor membership not found" in str(exc.value.detail)


def test_delete_clinic_soft_deactivates_clinic():
    clinic_obj = Clinic(id=5, name="Delete Me", slug="delete-me", is_active=True)
    db = _FakeDB(existing_clinic=clinic_obj)

    response = clinics.delete_clinic(clinic_id=5, db=db, current_user=_admin_user())

    assert response["status"] == "deleted"
    assert response["clinic_id"] == 5
    assert clinic_obj.is_active is False
    assert db.committed is True


def test_delete_clinic_raises_404_when_missing():
    db = _FakeDB(existing_clinic=None)

    with pytest.raises(HTTPException) as exc:
        clinics.delete_clinic(clinic_id=999, db=db, current_user=_admin_user())

    assert exc.value.status_code == 404
    assert "Clinic not found" in str(exc.value.detail)


class _ClinicDetailQuery:
    def __init__(self, first_result=None, all_result=None):
        self._first_result = first_result
        self._all_result = all_result or []

    def filter(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self._first_result

    def all(self):
        return self._all_result


class _ClinicDetailDB:
    def __init__(self, clinic_obj, admin_rows):
        self._clinic_obj = clinic_obj
        self._admin_rows = admin_rows

    def query(self, *models):
        if models == (Clinic,):
            return _ClinicDetailQuery(first_result=self._clinic_obj)
        if len(models) == 2:
            return _ClinicDetailQuery(all_result=self._admin_rows)
        return _ClinicDetailQuery(first_result=None)


def test_get_clinic_detail_returns_clinic_and_admins():
    clinic_obj = SimpleNamespace(
        id=11,
        name="Shifo Clinic",
        slug="shifo",
        address="Yunusobod",
        city="Tashkent",
        country="UZ",
        phone="+998901234567",
        email="admin@shifo.uz",
        license_number="LIC-001",
        max_patients=300,
        max_doctors=40,
        is_active=True,
        plan_tier="premium",
        created_at=None,
        updated_at=None,
    )
    admin_user = SimpleNamespace(id=77, full_name="Clinic Admin", phone="+998900000001", is_active=True)
    membership = SimpleNamespace(status="active", title="Manager", is_primary_membership=True, joined_at=None)
    db = _ClinicDetailDB(clinic_obj=clinic_obj, admin_rows=[(admin_user, membership)])

    response = clinics.get_clinic_detail(
        clinic_id=11,
        include_clinic_admins=True,
        db=db,
        current_user=_admin_user(),
    )

    assert response["clinic"]["id"] == 11
    assert response["admins_included"] is True
    assert len(response["clinic_admins"]) == 1
    assert response["clinic_admins"][0]["id"] == 77
    assert response["clinic_admins"][0]["membership_status"] == "active"


def test_get_clinic_detail_can_skip_admins_list():
    clinic_obj = SimpleNamespace(
        id=12,
        name="Care Clinic",
        slug="care",
        address=None,
        city=None,
        country="UZ",
        phone=None,
        email=None,
        license_number=None,
        max_patients=500,
        max_doctors=50,
        is_active=True,
        plan_tier="standard",
        created_at=None,
        updated_at=None,
    )
    db = _ClinicDetailDB(clinic_obj=clinic_obj, admin_rows=[(SimpleNamespace(id=1), SimpleNamespace())])

    response = clinics.get_clinic_detail(
        clinic_id=12,
        include_clinic_admins=False,
        db=db,
        current_user=_admin_user(),
    )

    assert response["clinic"]["id"] == 12
    assert response["admins_included"] is False
    assert response["clinic_admins"] == []


class _DomainQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self._rows


class _DomainDB:
    def __init__(self, rows):
        self._rows = rows

    def query(self, model):
        return _DomainQuery(self._rows)


def test_list_clinic_domains_returns_expected_shape():
    rows = [
        SimpleNamespace(id=1, domain="primary.clinic.uz", is_primary=True, is_active=True),
        SimpleNamespace(id=2, domain="alt.clinic.uz", is_primary=False, is_active=True),
    ]
    db = _DomainDB(rows)

    response = clinics.list_clinic_domains(
        clinic_id=2,
        db=db,
        current_user=_admin_user(),
    )

    assert isinstance(response, list)
    assert response[0]["domain"] == "primary.clinic.uz"
    assert response[0]["is_primary"] is True
    assert response[1]["domain"] == "alt.clinic.uz"


class _ListClinicsQuery:
    def __init__(self, rows, *, scalar_value=None):
        self._rows = rows
        self._scalar_value = scalar_value
        self._offset = 0
        self._limit = None

    def order_by(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def group_by(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        # Doctor counts join users.role since backend-o4-clinics-network-doctor-count.
        return self

    def offset(self, value):
        self._offset = value
        return self

    def limit(self, value):
        self._limit = value
        return self

    def count(self):
        return len(self._rows)

    def all(self):
        rows = self._rows[self._offset:]
        if self._limit is not None:
            rows = rows[:self._limit]
        return rows

    def scalar(self):
        return self._scalar_value


class _ListClinicsDB:
    def __init__(self, clinics_rows, doctor_count_rows, patient_count_rows):
        self._clinics_rows = clinics_rows
        self._doctor_count_rows = doctor_count_rows
        self._patient_count_rows = patient_count_rows

    def query(self, *models):
        if len(models) == 1 and models[0] is Clinic:
            return _ListClinicsQuery(self._clinics_rows)

        first = models[0] if models else None
        first_str = str(first)
        if "count(doctor_clinic_memberships.id)" in first_str:
            return _ListClinicsQuery([], scalar_value=sum(count for _, count in self._doctor_count_rows))
        if "count(patients.id)" in first_str:
            return _ListClinicsQuery([], scalar_value=sum(count for _, count in self._patient_count_rows))

        owner_class = getattr(first, "class_", None)
        if owner_class is DoctorClinicMembership:
            return _ListClinicsQuery(self._doctor_count_rows)
        if owner_class is clinics.Patient:
            return _ListClinicsQuery(self._patient_count_rows)

        return _ListClinicsQuery([])


def test_list_clinics_includes_active_doctors_and_patients():
    clinic_rows = [
        SimpleNamespace(
            id=1,
            name="First Clinic",
            slug="first",
            city="Tashkent",
            country="UZ",
            is_active=True,
            plan_tier="standard",
            max_patients=500,
            max_doctors=50,
        ),
        SimpleNamespace(
            id=2,
            name="Second Clinic",
            slug="second",
            city="Samarkand",
            country="UZ",
            is_active=True,
            plan_tier="standard",
            max_patients=200,
            max_doctors=20,
        ),
    ]
    db = _ListClinicsDB(
        clinics_rows=clinic_rows,
        doctor_count_rows=[(1, 7)],
        patient_count_rows=[(1, 33), (2, 4)],
    )

    response = clinics.list_clinics(db=db, current_user=_admin_user())

    assert response["total_count"] == 2
    assert response["total_active_clinics"] == 2
    assert response["total_active_doctors"] == 7
    assert response["total_active_patients"] == 37
    assert response["page"] == 1
    assert response["limit"] == 20
    assert response["total_pages"] == 1
    assert response["clinics"][0]["active_doctors"] == 7
    assert response["clinics"][0]["active_patients"] == 33
    assert response["clinics"][1]["active_doctors"] == 0
    assert response["clinics"][1]["active_patients"] == 4
