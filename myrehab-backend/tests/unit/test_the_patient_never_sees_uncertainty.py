"""The patient's plan detail never carries the plan's doctor-facing uncertainty (D7, 2026-10-24)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan


def _patient_plan(extra: dict) -> dict:
    from app.api.endpoints import plans as plans_mod

    import app.models  # noqa: F401
    from app.db.database import Base
    from tests.conftest_sqlite_helper import create_all_sqlite_safe

    engine = create_engine("sqlite://")
    create_all_sqlite_safe(engine, Base)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        patient = Patient(user_id=702, clinic_id=3)
        db.add(patient)
        db.flush()
        raw = {
            "phases": [{"phase_number": 1, "phase_name": "Early", "goal": "Stand", "exercises": []}],
            **extra,
        }
        db.add(
            RehabPlan(
                patient_id=patient.id, doctor_id=9, clinic_id=3, diagnosis="Knee osteoarthritis",
                status="delivered", is_approved=True, is_current_version=True, version_number=1.0,
                output_language="en", delivered_at=datetime.now(timezone.utc) - timedelta(days=1),
                ai_raw_response=raw, red_flags=None, current_phase_number=1, total_phases=1,
            )
        )
        db.commit()
        result = plans_mod.get_current_patient_plan(
            token_data=SimpleNamespace(id=702), db=db, clinic_id=3, plan_id=None
        )
        return result["plan"]
    finally:
        db.close()
        engine.dispose()


def test_patient_plan_detail_serves_no_uncertainty():
    plan = _patient_plan({"uncertainty": ["Doctor-facing caveat"]})
    assert plan["uncertainty"] == []


def test_patient_plan_detail_serves_red_flags_from_the_approved_result():
    plan = _patient_plan({"red_flags": ["Sudden calf pain"]})
    assert plan["red_flags"] == ["Sudden calf pain"]
