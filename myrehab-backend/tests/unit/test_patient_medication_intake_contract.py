"""Patient-facing medication adherence endpoint contract."""

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.api.endpoints import patient_medications
from app.api.endpoints.patient_medications import IntakeLogResponse
from app.models.medication_intake_log import MedicationIntakeLog
from app.models.patient_medication import PatientMedication
from app.models.user import User


def test_intake_response_identifies_the_persisted_adherence_action() -> None:
    """Take and skip must not serialize as the same ambiguous response."""
    response = IntakeLogResponse(
        id=11,
        medication_id=22,
        slot="08:00",
        taken_at=datetime.now(timezone.utc).isoformat(),
        status="skipped",
    )

    assert response.model_dump()["status"] == "skipped"


class _Query:
    def __init__(self, value):
        self.value = value

    def filter(self, *args):
        return self

    def first(self):
        return self.value


class _DB:
    def __init__(self, medication, existing=None):
        self.medication = medication
        self.existing = existing
        self.added = []
        self.committed = False

    def query(self, model):
        return _Query(self.medication if model is PatientMedication else self.existing)

    def add(self, value):
        self.added.append(value)

    def commit(self):
        self.committed = True

    def refresh(self, value):
        value.id = 91


@pytest.mark.parametrize(
    ("endpoint", "expected_status"),
    [(patient_medications.take_medication, "taken"), (patient_medications.skip_medication, "skipped")],
)
def test_intake_endpoints_persist_and_return_the_selected_action(monkeypatch, endpoint, expected_status):
    now_slot = datetime.now(patient_medications.CLINIC_TZ).strftime("%H:%M")
    patient = type("PatientRef", (), {"id": 31})()
    medication = PatientMedication(
        id=22,
        patient_id=patient.id,
        clinic_id=4,
        drug_name="Verified medicine",
        dose_times=[now_slot],
        frequency="daily",
        is_active=True,
    )
    db = _DB(medication)
    user = User(id=41, phone="+998900000041", role="patient", is_active=True)
    monkeypatch.setattr(patient_medications, "_get_self_patient", lambda *args: patient)

    response = endpoint(med_id=medication.id, slot=now_slot, current_user=user, db=db, clinic_id=4)

    assert response.status == expected_status
    assert db.committed is True
    assert len(db.added) == 1
    assert isinstance(db.added[0], MedicationIntakeLog)
    assert db.added[0].status == expected_status


def test_intake_endpoint_rejects_non_patient_roles():
    clinician = User(id=42, phone="+998900000042", role="doctor", is_active=True)
    with pytest.raises(HTTPException) as exc:
        patient_medications.take_medication(
            med_id=22, slot="08:00", current_user=clinician, db=_DB(None), clinic_id=4
        )
    assert exc.value.status_code == 403


def test_intake_endpoint_rejects_duplicate_slot(monkeypatch):
    now_slot = datetime.now(patient_medications.CLINIC_TZ).strftime("%H:%M")
    patient = type("PatientRef", (), {"id": 31})()
    medication = PatientMedication(
        id=22, patient_id=31, clinic_id=4, drug_name="Verified medicine", dose_times=[now_slot], frequency="daily", is_active=True
    )
    existing = MedicationIntakeLog(id=90, medication_id=22, patient_id=31, clinic_id=4, slot=now_slot)
    db = _DB(medication, existing)
    user = User(id=41, phone="+998900000041", role="patient", is_active=True)
    monkeypatch.setattr(patient_medications, "_get_self_patient", lambda *args: patient)

    with pytest.raises(HTTPException) as exc:
        patient_medications.take_medication(
            med_id=22, slot=now_slot, current_user=user, db=db, clinic_id=4
        )
    assert exc.value.status_code == 409
    assert db.committed is False


def test_system_admin_cannot_mutate_authoritative_patient_medications():
    """Operational admin access must not substitute for clinician approval."""
    admin = User(id=99, phone="+998900000099", role="admin", is_active=True)

    with pytest.raises(HTTPException) as exc:
        patient_medications._check_patient_manage_access(
            db=_DB(None, type("PatientRef", (), {"id": 31, "clinic_id": 4})()),
            patient_id=31,
            user=admin,
            clinic_id=4,
        )

    assert exc.value.status_code == 403


@pytest.mark.parametrize("endpoint", [patient_medications.take_medication, patient_medications.skip_medication])
def test_unknown_calendar_cannot_create_a_patient_intake_log(monkeypatch, endpoint):
    now_slot = datetime.now(patient_medications.CLINIC_TZ).strftime("%H:%M")
    patient = type("PatientRef", (), {"id": 31})()
    medication = PatientMedication(id=22, patient_id=31, clinic_id=4, drug_name="Recorded medicine",
        dose_times=[now_slot], frequency="as directed", is_active=True)
    db = _DB(medication)
    user = User(id=41, phone="+998900000041", role="patient", is_active=True)
    monkeypatch.setattr(patient_medications, "_get_self_patient", lambda *args: patient)
    with pytest.raises(HTTPException) as exc:
        endpoint(med_id=22, slot=now_slot, current_user=user, db=db, clinic_id=4)
    assert exc.value.status_code == 422
    assert not db.added and not db.committed
    assert patient_medications._to_patient_response(medication)["schedule_requires_configuration"] is True
    assert "schedule_source" not in patient_medications._to_patient_response(medication)


@pytest.mark.parametrize("field,limit", [("dose", 100), ("frequency", 100), ("intended_indication", 512), ("notes", 1000)])
def test_reconciliation_rejects_oversized_fields_instead_of_silently_cutting_the_tail(field, limit):
    from pydantic import ValidationError
    from app.api.endpoints.patient_medications import MedicationReconcileRequest
    exact = "Қ" * limit
    assert getattr(MedicationReconcileRequest(action="confirm", **{field: exact}), field) == exact
    with pytest.raises(ValidationError):
        MedicationReconcileRequest(action="confirm", **{field: exact + "X"})
