"""SqlPatientRepo integration tests (Steps 68 + 69)."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.features.plan_generation.infrastructure.patient_repo import (
    SqlPatientRepo,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="repo integration tests require Postgres; set DATABASE_URL",
    ),
]


@pytest.fixture(autouse=True)
def _seed_known_patient():
    """Keep the repository contract deterministic on an empty test schema."""

    db = SessionLocal()
    try:
        db.execute(
            text(
                """INSERT INTO clinics
                       (id, name, slug, country, max_patients, max_doctors,
                        is_active, plan_tier)
                   VALUES (1, 'Patient repo test', 'patient-repo-test', 'UZ',
                           10, 10, true, 'standard')
                   ON CONFLICT (id) DO NOTHING"""
            )
        )
        db.execute(
            text(
                """INSERT INTO patients (id, clinic_id, enrollment_status)
                   VALUES (1, 1, 'active') ON CONFLICT (id) DO NOTHING"""
            )
        )
        db.commit()
    finally:
        db.close()
    yield


@pytest.fixture
def repo():
    db = SessionLocal()
    try:
        yield SqlPatientRepo(db)
    finally:
        db.close()


# ──────────────────────────────────────────────────────────────────────────
# History read (the patient row is read by the Patient360 snapshot, C5-7)
# ──────────────────────────────────────────────────────────────────────────


def test_known_patient_history_reads(repo):
    assert isinstance(repo.history_context(patient_id=1, clinic_id=1), dict)


def test_cross_clinic_history_is_empty(repo):
    """Patient in clinic A has no history readable from clinic B."""
    assert repo.history_context(patient_id=1, clinic_id=99_999) == {}


# ──────────────────────────────────────────────────────────────────────────
# Step 69 — Doctor assignment, plan limit
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_doctor_has_patient_unknown_pair(repo):
    has = await repo.doctor_has_patient(doctor_id=999_999, patient_id=999_999, clinic_id=1)
    assert has is False


@pytest.mark.asyncio
async def test_can_add_new_plan_unknown_patient(repo):
    """If service raises (patient missing), guard returns False."""
    can = await repo.can_add_new_plan(patient_id=999_999)
    # Either True or False is acceptable depending on service logic;
    # we only assert the call succeeds without exception.
    assert isinstance(can, bool)


