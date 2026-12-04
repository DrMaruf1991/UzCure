from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints import admin


class _Query:
    def __init__(self, first_result=None, all_result=None):
        self._first_result = first_result
        self._all_result = all_result if all_result is not None else []
        self.updated_payload = None

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self._first_result

    def all(self):
        return self._all_result

    def update(self, payload, synchronize_session=False):
        self.updated_payload = payload
        return 1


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

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        self.refreshed.append(obj)


def test_get_clinic_admin_detail_returns_resolved_payload(monkeypatch):
    user = SimpleNamespace(id=41, role="clinic_admin")
    db = _FakeDB([_Query(first_result=user)])

    monkeypatch.setattr(
        admin,
        "_build_clinic_admin_response",
        lambda db, user, clinic_id=None: {
            "id": user.id,
            "full_name": "Clinic Admin",
            "phone": "+998901111111",
            "clinic_id": 7,
            "clinic_name": "Main",
            "is_active": True,
            "created_at": None,
        },
    )

    result = admin.get_clinic_admin_detail(user_id=41, db=db, _=SimpleNamespace(role="admin"))

    assert result["id"] == 41
    assert result["clinic_id"] == 7


def test_get_clinic_admin_detail_raises_404_for_missing_user():
    db = _FakeDB([_Query(first_result=None)])

    with pytest.raises(HTTPException) as exc:
        admin.get_clinic_admin_detail(user_id=999, db=db, _=SimpleNamespace(role="admin"))

    assert exc.value.status_code == 404


def test_update_clinic_admin_updates_core_fields_and_clinic(monkeypatch):
    user = SimpleNamespace(id=51, role="clinic_admin", full_name="Old", phone="+998900000001", is_active=True)
    clinic = SimpleNamespace(id=3, name="Clinic 3")
    membership = None

    membership_bulk_query = _Query()
    db = _FakeDB(
        [
            _Query(first_result=user),  # user lookup
            _Query(first_result=None),  # phone uniqueness lookup
            _Query(first_result=clinic),  # clinic lookup
            _Query(first_result=membership),  # membership lookup in target clinic
            membership_bulk_query,  # disable other primary memberships
        ]
    )

    monkeypatch.setattr(
        admin,
        "_build_clinic_admin_response",
        lambda db, user, clinic_id=None: {
            "id": user.id,
            "full_name": user.full_name,
            "phone": user.phone,
            "clinic_id": clinic_id or 0,
            "clinic_name": "Clinic 3" if clinic_id == 3 else None,
            "is_active": user.is_active,
            "created_at": None,
        },
    )

    payload = admin.UpdateClinicAdminRequest(
        full_name="New Name",
        phone="+998901234567",
        clinic_id=3,
        is_active=False,
    )

    result = admin.update_clinic_admin(
        user_id=51,
        payload=payload,
        db=db,
        _=SimpleNamespace(role="admin"),
    )

    assert db.committed is True
    assert user.full_name == "New Name"
    assert user.phone == "+998901234567"
    assert user.is_active is False
    # update_clinic_admin now also writes a security audit row (P0-4),
    # so db.added holds the new membership AND exactly one AuditLog.
    from app.models.audit_log import AuditLog
    from app.models.doctor_clinic_membership import DoctorClinicMembership

    assert sum(isinstance(x, DoctorClinicMembership) for x in db.added) == 1
    assert sum(isinstance(x, AuditLog) for x in db.added) == 1
    # A clinic_admin administers exactly one clinic — other active memberships
    # are deactivated (status='left'), not merely demoted from primary.
    assert membership_bulk_query.updated_payload["status"] == "left"
    assert membership_bulk_query.updated_payload["is_primary_membership"] is False
    assert "left_at" in membership_bulk_query.updated_payload
    assert result["clinic_id"] == 3

