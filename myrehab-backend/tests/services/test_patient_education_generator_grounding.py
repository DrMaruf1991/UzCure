"""Patient education fails closed until applicable evidence is retrieved."""

from datetime import datetime

import pytest

from app.db.database import Base, engine, SessionLocal
from tests.conftest_sqlite_helper import create_all_sqlite_safe
from app.models.patient import Patient
from tests.support import ensure_referenced_rows

# Postgres-only, and marked so the SQLite gate deselects it.
#
# Its patient carries a NOT NULL foreign key to clinics, and its plan to patients.
# create_all_sqlite_safe omits 25 of the 185 tables — those whose PostgreSQL-only
# column types have no SQLite variant — so on SQLite the referenced table does
# not exist and the assertion could never be checked against it.
pytestmark = pytest.mark.integration
from app.models.rehab_plan import RehabPlan
from app.models.baseline_assessment import BaselineAssessment
from app.models.patient_allergy import PatientAllergy
import app.services.patient_education_generator as gen
from app.services.patient_education_generator import (
    _build_patient_context,
    generate_cards_for_patient,
)


@pytest.fixture()
def db():
    create_all_sqlite_safe(engine, Base)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def _seed_knee_oa_diabetic(db):
    ensure_referenced_rows(db, clinic_id=1, user_id=8801)
    pat = Patient(
        user_id=8801,
        clinic_id=1,
        enrollment_status="active",
        date_of_birth=datetime(1968, 4, 1),
        gender_identity="male",
    )
    db.add(pat)
    db.flush()
    db.add(
        RehabPlan(
            patient_id=pat.id,
            clinic_id=1,
            status="active",
            diagnosis="Bilateral knee osteoarthritis",
            diagnosis_icd_code="M17.0",
            is_current_version=True,
            current_phase_number=2,
            total_phases=4,
        )
    )
    db.add(
        BaselineAssessment(
            patient_id=pat.id,
            primary_diagnosis="Bilateral knee osteoarthritis",
            functional_level="moderate",
            comorbidities=["Type 2 diabetes", "Hypertension"],
        )
    )
    db.add(PatientAllergy(patient_id=pat.id, allergy_type="DRUG", allergen="penicillin"))
    db.commit()
    return pat


def test_context_carries_full_history_without_invented_guidelines(db):
    pat = _seed_knee_oa_diabetic(db)
    ctx = _build_patient_context(db, pat)

    assert ctx["diagnosis_icd_code"] == "M17.0"
    assert "Type 2 diabetes" in ctx["comorbidities"]
    assert "Hypertension" in ctx["comorbidities"]
    assert "penicillin" in ctx["allergies"]
    assert ctx["age_years"] and ctx["age_years"] > 50

    assert ctx["guideline_sources"] == []


def test_generation_is_withheld_without_retrieved_evidence(db, monkeypatch):
    pat = _seed_knee_oa_diabetic(db)

    class _FakeRouter:
        async def generate_subtask(self, prompt, **kwargs):
            raise AssertionError("LLM must not be called without retrieved evidence")

    monkeypatch.setattr(gen, "get_llm_router", lambda: _FakeRouter())

    import asyncio

    assert asyncio.run(generate_cards_for_patient(db, pat.id, slot="morning", count=1)) == []
