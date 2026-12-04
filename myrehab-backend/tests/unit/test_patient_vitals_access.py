import pytest
from fastapi import HTTPException

from app.api.endpoints.patient_vitals import _check_patient_access
from app.models.user import User


class _MissingPatientQuery:
    def filter(self, *_args):
        return self

    def first(self):
        return None


class _DB:
    def query(self, _model):
        return _MissingPatientQuery()


def test_system_admin_is_refused_vitals_before_any_patient_lookup():
    """Until 2026-09-29 the admin was admitted to any patient of the clinic and
    this test only pinned the 404 for a patient outside it. Vitals are clinical
    content: the admin is now refused outright (403), before the lookup, so the
    status code cannot reveal which patient ids exist."""
    admin = User(id=99, role="admin", is_active=True)

    with pytest.raises(HTTPException) as exc:
        _check_patient_access(_DB(), patient_id=700, user=admin, clinic_id=4)

    assert exc.value.status_code == 403
