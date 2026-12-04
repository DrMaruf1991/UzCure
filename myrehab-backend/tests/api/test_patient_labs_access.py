"""Access-control regression tests for patient labs endpoints."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints import patient_labs


def test_patient_cannot_access_other_patient_labs(monkeypatch):
    mock_db = SimpleNamespace()

    # Authenticated patient belongs to patient_id=1, but requests patient_id=2
    monkeypatch.setattr(
        patient_labs,
        "_get_self_patient",
        lambda db, user, clinic_id: SimpleNamespace(id=1),
    )

    with pytest.raises(HTTPException) as exc:
        patient_labs._check_patient_access(
            db=mock_db,
            patient_id=2,
            user=SimpleNamespace(id=10, role="patient"),
            clinic_id=1,
        )

    assert exc.value.status_code == 403


def test_admin_is_refused_any_patient_labs():
    """Pinned the opposite until 2026-09-29. Lab results are clinical content;
    system administration is not clinical access (patient_access.py). The bare
    SimpleNamespace db proves the refusal happens before any lookup."""
    with pytest.raises(HTTPException) as exc:
        patient_labs._check_patient_access(
            db=SimpleNamespace(),
            patient_id=999,
            user=SimpleNamespace(id=1, role="admin"),
            clinic_id=1,
        )
    assert exc.value.status_code == 403

