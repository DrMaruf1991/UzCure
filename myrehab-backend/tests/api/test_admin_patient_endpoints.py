from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints import admin


class _Query:
    def __init__(self, first_result=None, all_result=None):
        self._first_result = first_result
        self._all_result = all_result if all_result is not None else []

    def filter(self, *args, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def offset(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def all(self):
        return self._all_result

    def first(self):
        return self._first_result


class _FakeDB:
    def __init__(self, query_results):
        self._query_results = list(query_results)
        self._cursor = 0
        self.added = []
        self.committed = False
        self.refreshed = []

    def query(self, *args, **kwargs):
        if self._cursor >= len(self._query_results):
            raise AssertionError("Unexpected extra query call")
        result = self._query_results[self._cursor]
        self._cursor += 1
        return result

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        for idx, obj in enumerate(self.added, start=1):
            if getattr(obj, "id", None) is None:
                obj.id = 1000 + idx

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        self.refreshed.append(obj)
        if getattr(obj, "id", None) is None:
            obj.id = 2000 + len(self.refreshed)


def test_create_admin_patient_creates_user_and_patient(monkeypatch):
    from unittest.mock import MagicMock
    clinic = SimpleNamespace(id=7)
    db = _FakeDB(
        [
            _Query(first_result=clinic),  # clinic exists
            _Query(first_result=None),  # phone uniqueness
            _Query(first_result=None),  # pending registration
        ]
    )

    monkeypatch.setattr(admin, "_normalize_uz_phone", lambda phone: "+998901111111")
    monkeypatch.setattr(admin, "enqueue_sms", MagicMock())

    payload = admin.AdminPatientCreateRequest(
        clinic_id=7,
        full_name="Patient One",
        phone="+998901111111",
    )

    result = admin.create_admin_patient(payload=payload, _=SimpleNamespace(role="admin"), db=db)

    assert db.committed is True
    assert result.clinic_id == 7
    assert result.full_name == "Patient One"
    assert result.enrollment_status == "active"
    assert result.sms_dispatched is True


def test_admin_patient_payloads_carry_no_diagnosis():
    """System administration is not clinical access (2026-09-29): the admin
    enrolment and update payloads refuse a diagnosis instead of dropping it,
    and the item the admin reads back has no diagnosis field at all."""
    import pydantic

    assert "diagnosis" not in admin.AdminPatientItemResponse.model_fields
    with pytest.raises(pydantic.ValidationError):
        admin.AdminPatientCreateRequest(
            clinic_id=7, full_name="P", phone="+998901111111", diagnosis="dx"
        )
    with pytest.raises(pydantic.ValidationError):
        admin.AdminPatientUpdateRequest(diagnosis="dx")


def test_delete_admin_patient_soft_deletes_without_physical_delete():
    patient = SimpleNamespace(
        id=44,
        user_id=90,
        enrollment_status="active",
        discharged_at=None,
    )
    user = SimpleNamespace(id=90, is_active=True)
    db = _FakeDB(
        [
            _Query(first_result=patient),
            _Query(first_result=user),
        ]
    )

    response = admin.delete_admin_patient(patient_id=44, _=SimpleNamespace(role="admin"), db=db)

    assert response["status"] == "deleted"
    assert response["patient_id"] == 44
    assert response["soft_deleted"] is True
    assert patient.enrollment_status == "discharged"
    assert isinstance(patient.discharged_at, datetime)
    assert user.is_active is False
    assert db.committed is True


def test_delete_admin_patient_raises_404_when_missing():
    db = _FakeDB([_Query(first_result=None)])

    with pytest.raises(HTTPException) as exc:
        admin.delete_admin_patient(patient_id=999, _=SimpleNamespace(role="admin"), db=db)

    assert exc.value.status_code == 404

