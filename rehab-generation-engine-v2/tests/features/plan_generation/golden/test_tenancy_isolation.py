"""Tenancy isolation E2E (Step 122).

Doctor in clinic A creates a job; doctor (or admin) in clinic B cannot
read or cancel it. Patient lookup is also clinic-scoped.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.infrastructure.patient_repo import SqlPatientRepo
from tests._reference_rows import seed

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="tenancy isolation requires Postgres",
    ),
]


_CLINIC_A = 1
_CLINIC_B = 2
_DOCTOR_X = 7
_DOCTOR_Y = 999_999  # nonexistent — used to assert cross-doctor isolation


@pytest.fixture
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture(autouse=True)
def _cleanup(db):
    db.execute(
        text(
            "DELETE FROM plan_generation_jobs "
            "WHERE doctor_id IN (:dx, :dy)"
        ),
        {"dx": _DOCTOR_X, "dy": _DOCTOR_Y},
    )
    seed(db, clinics=[_CLINIC_A, _CLINIC_B], users=[_DOCTOR_X])
    db.commit()
    yield
    db.execute(
        text(
            "DELETE FROM plan_generation_jobs "
            "WHERE doctor_id IN (:dx, :dy)"
        ),
        {"dx": _DOCTOR_X, "dy": _DOCTOR_Y},
    )
    db.commit()


@pytest.mark.asyncio
async def test_cross_clinic_cannot_read(db):
    repo = SqlJobRepo(db)
    rec = await repo.create(
        doctor_id=_DOCTOR_X, clinic_id=_CLINIC_A,
        request_payload={"x": 1}, request_hash="hash-tenancy-1",
    )
    fetched = await repo.get(
        job_id=rec.job_id, doctor_id=_DOCTOR_X, clinic_id=_CLINIC_B
    )
    assert fetched is None


@pytest.mark.asyncio
async def test_cross_doctor_same_clinic_cannot_read(db):
    repo = SqlJobRepo(db)
    rec = await repo.create(
        doctor_id=_DOCTOR_X, clinic_id=_CLINIC_A,
        request_payload={}, request_hash="hash-tenancy-2",
    )
    fetched = await repo.get(
        job_id=rec.job_id, doctor_id=_DOCTOR_Y, clinic_id=_CLINIC_A
    )
    assert fetched is None


@pytest.mark.asyncio
async def test_cross_clinic_cancel_fails(db):
    repo = SqlJobRepo(db)
    rec = await repo.create(
        doctor_id=_DOCTOR_X, clinic_id=_CLINIC_A,
        request_payload={}, request_hash="hash-tenancy-3",
    )
    cancelled = await repo.cancel(
        job_id=rec.job_id, doctor_id=_DOCTOR_X, clinic_id=_CLINIC_B
    )
    assert cancelled is False


def test_patient_history_clinic_scoped(db):
    patient_repo = SqlPatientRepo(db)
    assert patient_repo.history_context(patient_id=1, clinic_id=99_999) == {}  # nonexistent clinic


@pytest.mark.asyncio
async def test_doctor_assignment_clinic_scoped(db):
    patient_repo = SqlPatientRepo(db)
    has = await patient_repo.doctor_has_patient(
        doctor_id=_DOCTOR_X, patient_id=1, clinic_id=99_999
    )
    assert has is False
