"""A lab result's interpretation comes from the result itself, never from a host table.

DEFECT (LIVE on preview, 2026-10-08, deployed patient_labs.py sha256 544174c2...):
`patient_labs.CRITICAL_THRESHOLDS` held one numeric limit per test name with
NO unit check, and `_classify_abnormal` applied it to every result whatever
unit the result was reported in. Executed in the preview API container:

    glucose    5.5 mmol/L, reference 3.9-6.1  -> (True, "CRITICAL_LOW",  True)
    creatinine 88 umol/L,  reference 62-106   -> (True, "CRITICAL_HIGH", True)

Both are normal by their own reference range. On PostgreSQL the classification
could not even be stored: "CRITICAL_LOW"/"CRITICAL_HIGH" exceed
abnormal_direction VARCHAR(10), so the INSERT raised and the doctor's POST
failed with the result lost (ISOLATED-PG RED, 2026-10-08). On SQLite (no length
check) the misflag persisted. The stored flag is the shared truth every reader
uses (release gate, doctor chart, MDT record, documents, generation context
snapshot), and the doctor alert never fired at all: the block read
Patient.first_name, which the model does not have.

INVARIANT (owner ruling 2026-10-08):
  * normal / HIGH / LOW come only from the result's OWN reference range,
    expressed in the result's own unit (one `unit` field covers value and
    range in the ingestion contract);
  * CRITICAL needs a source-supplied critical limit or lab flag; the
    ingestion contract carries neither, so the host never asserts it;
  * no range, no usable unit, or an unusable value -> UNASSESSED: never
    NORMAL, never CRITICAL. UNASSESSED is held for review and every reader
    reports it as unknown, not as normal.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.api.endpoints import caregiver_scope, patient_documents, patient_labs
from app.db.database import SessionLocal, engine
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.patient_lab_result import PatientLabResult
from app.services import disclosure_read
from tests.fixture_schema import create_tables
from tests.support import ensure_referenced_rows

_CLINIC = 90810
_DOCTOR = 90811
_PATIENT_USER = 90812
_PATIENT = 90813

_DOCTOR_USER = SimpleNamespace(id=_DOCTOR, role="doctor", is_active=True)
_PATIENT_ACTOR = SimpleNamespace(id=_PATIENT_USER, role="patient", is_active=True)


def _wipe(s) -> None:
    s.query(PatientLabResult).filter(PatientLabResult.patient_id == _PATIENT).delete()
    s.query(DoctorPatient).filter(DoctorPatient.patient_id == _PATIENT).delete()
    s.query(Patient).filter(Patient.id == _PATIENT).delete()
    s.commit()


@pytest.fixture
def db():
    create_tables(engine, PatientLabResult.__table__, DoctorPatient.__table__, Patient.__table__)
    s = SessionLocal()
    _wipe(s)
    ensure_referenced_rows(s, clinic_id=_CLINIC, user_id=_PATIENT_USER)
    ensure_referenced_rows(s, user_id=_DOCTOR, role="doctor")
    s.add(Patient(id=_PATIENT, clinic_id=_CLINIC, user_id=_PATIENT_USER, enrollment_status="active"))
    s.flush()
    s.add(DoctorPatient(clinic_id=_CLINIC, patient_id=_PATIENT, doctor_id=_DOCTOR, status="active"))
    s.commit()
    try:
        yield s
    finally:
        s.rollback()
        _wipe(s)
        s.close()


@pytest.fixture
def alerts(monkeypatch):
    sent: list[dict] = []
    import app.services.notification_router as router

    def capture(session, event_type, **kwargs):
        sent.append({"event_type": event_type, **kwargs})
        return {"channels_succeeded": ["in_app"], "channels_attempted": ["in_app"], "errors": []}

    monkeypatch.setattr(router, "notify", capture)
    return sent


def _create(db, **fields):
    data = patient_labs.LabResultCreate(**fields)
    row = patient_labs.create_lab_result(
        patient_id=_PATIENT, data=data, current_user=_DOCTOR_USER, db=db, clinic_id=_CLINIC
    )
    db.expire_all()
    return db.get(PatientLabResult, row.id)


# ── normal by the result's own range: never critical, released, no alert ──

@pytest.mark.parametrize(
    "fields",
    [
        # The two LIVE preview examples.
        dict(test_name="glucose", value=5.5, unit="mmol/L", reference_min=3.9, reference_max=6.1),
        dict(test_name="creatinine", value=88, unit="umol/L", reference_min=62, reference_max=106),
        # A unit the removed table did not use: cells/uL is 1000x the table's 10^9/L.
        dict(test_name="wbc", value=7000, unit="cells/uL", reference_min=4000, reference_max=11000),
    ],
    ids=["glucose-mmol", "creatinine-umol", "wbc-cells-per-uL"],
)
def test_a_result_inside_its_own_range_is_normal_and_released(db, alerts, fields):
    row = _create(db, **fields)
    assert (row.is_abnormal, row.abnormal_direction) == (False, None)
    assert row.released_at is not None, "a normal result goes straight to the patient"
    assert alerts == []


# ── outside its own range: abnormal in the range's direction, held, one alert, never critical ──

@pytest.mark.parametrize(
    "fields, direction",
    [
        (dict(test_name="potassium", value=6.8, unit="mmol/L", reference_min=3.5, reference_max=5.1), "HIGH"),
        # The removed table called this CRITICAL_LOW: 7.2 <= 54 (its mg/dL hypoglycaemia limit).
        (dict(test_name="glucose", value=7.2, unit="mmol/L", reference_min=3.9, reference_max=6.1), "HIGH"),
        (dict(test_name="hemoglobin", value=95, unit="g/L", reference_min=120, reference_max=160), "LOW"),
    ],
    ids=["potassium-high", "glucose-high-not-critical-low", "hemoglobin-g-per-L-low"],
)
def test_a_result_outside_its_own_range_is_abnormal_in_that_direction_and_never_critical(
    db, alerts, fields, direction
):
    row = _create(db, **fields)
    assert (row.is_abnormal, row.abnormal_direction) == (True, direction)
    assert row.released_at is None, "an abnormal result is held for clinician review"
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert["event_type"] == "patient_alert"
    assert alert["template_params"]["kind"] == "lab"
    assert alert["severity"] == "normal", "no source-supplied critical limit -> no critical claim"
    assert "CRITICAL" not in alert["template_params"]["detail"]


# ── nothing to assess against: UNASSESSED, held, no alert, never normal ──

@pytest.mark.parametrize(
    "fields",
    [
        dict(test_name="vitamin_d", value=30, unit="ng/mL"),
        dict(test_name="glucose", value=5.5, unit="mmol/L"),
        dict(test_name="potassium", value=4.2, unit="   ", reference_min=3.5, reference_max=5.1),
        dict(test_name="sodium", value=140, unit="mmol/L", reference_min=145, reference_max=135),
    ],
    ids=["no-range", "no-range-table-test", "blank-unit", "inverted-range"],
)
def test_a_result_without_a_usable_range_unit_or_value_is_unassessed(db, alerts, fields):
    row = _create(db, **fields)
    assert row.is_abnormal is None, "UNASSESSED is stored as unknown, not as normal"
    assert row.abnormal_direction is None
    assert row.released_at is None, "nobody has judged it: held for clinician review"
    assert alerts == []


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_a_value_that_is_not_a_finite_number_is_refused_at_the_boundary(value):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        patient_labs.LabResultCreate(test_name="crp", value=value, unit="mg/L", reference_max=5)


# ── every reader reports UNASSESSED as unknown ──

def test_unassessed_results_are_never_reported_as_normal_by_any_reader(db, alerts):
    _create(db, test_name="vitamin_d", value=30, unit="ng/mL")
    out = patient_labs.get_patient_labs(
        patient_id=_PATIENT, current_only=True, test_name=None, limit=50,
        current_user=_DOCTOR_USER, db=db, clinic_id=_CLINIC,
    )
    assert [patient_labs.LabResultOut.model_validate(r).is_abnormal for r in out] == [None]
    assert [item.is_abnormal for item in caregiver_scope._labs(db, _PATIENT)] == [None]
    assert [item["is_abnormal"] for item in disclosure_read._labs(db, _PATIENT)] == [None]
    docs = patient_documents.get_documents(
        doc_type="lab", limit=50, current_user=_PATIENT_ACTOR, db=db, clinic_id=_CLINIC
    )
    lab_docs = [d for d in docs.documents if d.doc_type == "lab"]
    assert [(d.status_key, d.status) for d in lab_docs] == [(None, None)]


def test_a_trend_never_compares_values_reported_in_different_units(db, alerts):
    base = datetime.now(timezone.utc) - timedelta(days=3)
    for i, (value, unit) in enumerate([(1.0, "mg/dL"), (1.1, "mg/dL"), (88, "umol/L"), (90, "umol/L")]):
        db.add(PatientLabResult(
            patient_id=_PATIENT, test_name="creatinine", value=value, unit=unit,
            is_abnormal=False, is_current=False, collected_at=base + timedelta(hours=i),
            created_at=base + timedelta(hours=i), released_at=base,
        ))
    db.commit()
    trend = patient_labs.get_lab_trend(
        patient_id=_PATIENT, test_name="creatinine", days=90,
        current_user=_DOCTOR_USER, db=db, clinic_id=_CLINIC,
    )
    assert trend.trend == "insufficient_data", "1.0 mg/dL -> 88 umol/L is not an increase"
    assert [v["unit"] for v in trend.values] == ["mg/dL", "mg/dL", "umol/L", "umol/L"]


def test_a_single_unit_trend_is_still_computed(db, alerts):
    base = datetime.now(timezone.utc) - timedelta(days=3)
    for i, value in enumerate([1.0, 1.0, 2.0, 2.2]):
        db.add(PatientLabResult(
            patient_id=_PATIENT, test_name="creatinine", value=value, unit="mg/dL",
            is_abnormal=False, is_current=False, collected_at=base + timedelta(hours=i),
            created_at=base + timedelta(hours=i), released_at=base,
        ))
    db.commit()
    trend = patient_labs.get_lab_trend(
        patient_id=_PATIENT, test_name="creatinine", days=90,
        current_user=_DOCTOR_USER, db=db, clinic_id=_CLINIC,
    )
    assert trend.trend == "increasing"


def test_the_host_holds_no_numeric_limit_table_for_lab_tests():
    """The classification owner reads the result and nothing else."""
    assert not hasattr(patient_labs, "CRITICAL_THRESHOLDS")
