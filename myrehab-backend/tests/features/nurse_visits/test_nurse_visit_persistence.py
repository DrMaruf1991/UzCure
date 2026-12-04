"""Regression: nurse-visit action endpoints must persist to REAL columns.

Why this exists
---------------
The start/complete/vitals/location endpoints historically assigned attributes
that are NOT mapped columns on NurseVisit:
    visit.actual_start_time   (no column)  -> silently dropped
    visit.actual_end_time     (no column)  -> silently dropped
    visit.vitals_recorded     (no column)  -> recorded vitals NEVER saved to the visit
    visit.location            (no column)  -> dropped; lat/long never written
SQLAlchemy silently ignores writes to non-mapped attributes, so every call
returned HTTP 200 while the data evaporated. The web nurse dashboard calls these
endpoints, so the bug surfaced as "Record vitals succeeds but the visit shows no
vitals."

This test calls the real endpoint functions and asserts the real columns
(started_at, completed_at, vitals, nurse_latitude, nurse_longitude) actually
persist after a re-query. It also asserts the PatientVitalSign sync still works.

Postgres-only: NurseVisit.vitals is JSON and the app's encrypted columns do not
render on SQLite.
"""
import datetime
import os
import types

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="NurseVisit.vitals is JSON; persistence test is Postgres-only",
    ),
]

from app.db.database import SessionLocal
from app.models.nurse_visit import NurseVisit
from app.models.patient import Patient
from app.models.clinic import Clinic
from app.models.user import User
from app.models.patient_vital_sign import PatientVitalSign
from app.api.endpoints import nurse_visits as nv


def _seed(db):
    clinic = Clinic(name="Regression Clinic", slug="regression-nurse-clinic")
    db.add(clinic)
    db.flush()
    nurse = User(role="nurse")
    db.add(nurse)
    db.flush()
    patient = Patient(clinic_id=clinic.id)
    db.add(patient)
    db.flush()
    visit = NurseVisit(
        patient_id=patient.id,
        patient_name="Regression Patient",
        patient_address="1 Test St",
        visit_type="patronage",
        scheduled_date=datetime.date(2026, 6, 13),
        scheduled_time="09:00",
        assigned_nurse="Regression Nurse",
        status="scheduled",
    )
    db.add(visit)
    db.commit()
    return clinic, nurse, patient, visit


def test_nurse_visit_actions_persist_to_real_columns():
    db = SessionLocal()
    try:
        _clinic, nurse, patient, visit = _seed(db)
        vid = visit.id
        user = types.SimpleNamespace(id=nurse.id, role="nurse", full_name="Regression Nurse")

        # 1) start -> started_at (real column), status in_progress
        nv.start_visit(vid, current_user=user, db=db)
        # 2) vitals -> vitals (real JSON column) + PatientVitalSign sync
        nv.record_vitals(
            vid,
            nv.VitalsInput(blood_pressure="120/80", heart_rate=72, oxygen_saturation=98),
            current_user=user,
            db=db,
        )
        # 3) location -> nurse_latitude / nurse_longitude (real columns)
        nv.update_location(
            vid, nv.LocationInput(latitude=41.31, longitude=69.24), current_user=user, db=db
        )
        # 4) complete -> completed_at (real column), status completed
        nv.complete_visit(vid, current_user=user, db=db)

        db.expire_all()
        row = db.query(NurseVisit).filter(NurseVisit.id == vid).first()

        assert row.started_at is not None, "started_at was not persisted"
        assert row.completed_at is not None, "completed_at was not persisted"
        assert row.status == "completed"
        assert row.vitals, "vitals JSON was not persisted to the visit"
        assert row.vitals.get("blood_pressure") == "120/80"
        assert row.vitals.get("heart_rate") == 72
        assert row.nurse_latitude == pytest.approx(41.31)
        assert row.nurse_longitude == pytest.approx(69.24)

        # The FIX-21 sync to PatientVitalSign must still produce a row.
        pvs = db.query(PatientVitalSign).filter(PatientVitalSign.patient_id == patient.id).all()
        assert len(pvs) == 1, "vitals were not synced to PatientVitalSign"
        assert pvs[0].systolic_bp == 120
        assert pvs[0].diastolic_bp == 80
    finally:
        db.close()


def test_nurse_visit_has_no_phantom_attributes():
    """Guard: the columns the endpoints write must actually exist on the table,
    so a future rename cannot silently reintroduce the dropped-write bug."""
    cols = set(NurseVisit.__table__.columns.keys())
    for required in ("started_at", "completed_at", "vitals", "nurse_latitude", "nurse_longitude"):
        assert required in cols, f"NurseVisit is missing real column: {required}"
