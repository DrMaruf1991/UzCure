"""The stored-row re-assessment: dry-run counts, apply with a journal, idempotence, revert.

Rows are written with the flags the pre-274f8927 code could persist on PostgreSQL, then re-assessed
through app.domain.lab_result_assessment. Release state is never touched.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from app.db.database import SessionLocal, engine
from app.models.patient import Patient
from app.models.patient_lab_result import PatientLabResult
from app.scripts import reassess_lab_results as job
from tests.fixture_schema import create_tables
from tests.support import ensure_referenced_rows

_CLINIC, _USER, _PATIENT = 90830, 90831, 90832
HELD = None
RELEASED = datetime(2026, 9, 1, tzinfo=timezone.utc)

# (test, value, unit, min, max, stored is_abnormal, stored direction, released_at) -- what the pre-274f8927 code
# could actually persist on PostgreSQL. CRITICAL_LOW / CRITICAL_HIGH (12/13 chars) never fit
# abnormal_direction VARCHAR(10) (v709): those inserts raised StringDataRightTruncation, so no stored row
# carries them. What did persist wrongly is "normal" for results that have no usable range or unit.
OLD_ROWS = [
    ("vitamin_d", 30, "ng/mL", None, None, False, None, RELEASED),            # no range: stored "normal"
    ("potassium", 4.2, "   ", 3.5, 5.1, False, None, RELEASED),              # blank unit: stored "normal"
    ("sodium", 140, "mmol/L", 145, 135, True, "LOW", HELD),                  # inverted range: stored LOW
    ("hemoglobin", 95, "g/L", 120, 160, True, "LOW", HELD),                  # already right
    ("crp", 3, "mg/L", None, 5, False, None, RELEASED),                      # already right (one-sided range)
]


@pytest.fixture
def db():
    create_tables(engine, PatientLabResult.__table__, Patient.__table__)
    s = SessionLocal()
    s.query(PatientLabResult).filter(PatientLabResult.patient_id == _PATIENT).delete()
    s.query(Patient).filter(Patient.id == _PATIENT).delete()
    s.commit()
    ensure_referenced_rows(s, clinic_id=_CLINIC, user_id=_USER)
    s.add(Patient(id=_PATIENT, clinic_id=_CLINIC, user_id=_USER, enrollment_status="active"))
    s.flush()
    for name, value, unit, low, high, flag, direction, released in OLD_ROWS:
        s.add(PatientLabResult(patient_id=_PATIENT, test_name=name, value=value, unit=unit, reference_min=low,
                               reference_max=high, is_abnormal=flag, abnormal_direction=direction, is_current=True,
                               released_at=released))
    s.commit()
    # Only this module's rows: other modules may share the database.
    others = [r.id for r in s.query(PatientLabResult).filter(PatientLabResult.patient_id != _PATIENT)]
    assert others == [], "the re-assessment test needs an otherwise empty patient_lab_results"
    try:
        yield s
    finally:
        s.rollback()
        s.query(PatientLabResult).filter(PatientLabResult.patient_id == _PATIENT).delete()
        s.query(Patient).filter(Patient.id == _PATIENT).delete()
        s.commit()
        s.close()


def _flags(db):
    db.expire_all()
    return {r.test_name: (r.is_abnormal, r.abnormal_direction, r.released_at is not None)
            for r in db.query(PatientLabResult).filter(PatientLabResult.patient_id == _PATIENT)}


def test_dry_run_counts_and_writes_nothing(db):
    before = _flags(db)
    result = job.summary(*job.plan_changes(db))
    assert result == {
        "scanned": 5, "unchanged": 2, "to_change": 3,
        "transitions": {"abnormal/LOW -> unassessed/-": 1, "normal/- -> unassessed/-": 2},
    }
    assert _flags(db) == before


def test_apply_is_journalled_idempotent_reversible_and_never_touches_release(db, tmp_path):
    before = _flags(db)
    journal = tmp_path / "journal.jsonl"
    assert job.apply(db, journal)["to_change"] == 3
    after = _flags(db)
    assert after == {
        "vitamin_d": (None, None, True), "potassium": (None, None, True), "sodium": (None, None, False),
        "hemoglobin": (True, "LOW", False), "crp": (False, None, True),
    }
    assert len(journal.read_text().splitlines()) == 3
    assert job.summary(*job.plan_changes(db))["to_change"] == 0, "a second run plans nothing"
    with pytest.raises(SystemExit):
        job.apply(db, journal)
    # a row edited after the apply is not reverted over the edit
    row = db.query(PatientLabResult).filter_by(patient_id=_PATIENT, test_name="sodium").one()
    row.is_abnormal, row.abnormal_direction = True, "HIGH"
    db.commit()
    assert job.revert(db, journal) == {"restored": 2, "skipped_changed_since": 1}
    reverted = _flags(db)
    assert {k: v for k, v in reverted.items() if k != "sodium"} == {k: v for k, v in before.items() if k != "sodium"}
