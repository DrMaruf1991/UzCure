"""D1 (host half): the patient record holds the sex it was given, in the engine's format.

Staging 2026-10-11 (staging-probes/D1-host/before.txt): 7/7 patients have
patients.gender_identity NULL, and GET /api/doctor-patient/my answers
gender_as_recorded=null for every patient. The clinic API accepts a sex
(ClinicPatientCreate/ClinicPatientUpdate `gender`) and dropped it in both handlers,
and its responses hardcoded gender=None. The plan engine reads that column as the
patient-record source (patient_context_snapshot `gender_as_recorded`) and compares it
with the composer's submitted sex (patient_sex.py, PATIENT_SEX_SOURCES_DISAGREE), so
the comparison never had a recorded value.

Invariant: a submitted sex is stored on the record exactly as the engine's sex
vocabulary spells it, and every clinic patient answer reads it back.
"""

from __future__ import annotations

from app.api.endpoints import clinic_admin
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from app.schemas.clinic_admin import ClinicPatientCreate, ClinicPatientUpdate, PatientGender
from tests.api.test_clinic_admin import _FakeDB, _FakeQuery, _make_patient, _make_user


def test_the_host_sex_vocabulary_is_the_engines():
    from app.features.plan_generation.application.patient_sex import SEXES

    assert {g.value for g in PatientGender} == set(SEXES)


def test_a_new_patient_record_keeps_the_submitted_sex(monkeypatch):
    monkeypatch.setattr(clinic_admin, "enqueue_sms", lambda *a, **k: None)
    db = _FakeDB({User: _FakeQuery([]), Doctor: _FakeQuery([]), DoctorPatient: _FakeQuery([]),
                  RehabPlan: _FakeQuery([])})
    clinic_admin.create_clinic_patient(
        patient_data=ClinicPatientCreate(full_name="New Patient", phone="+998909999999", gender="female"),
        db=db, current_user=_make_user(), clinic_id=1,
    )
    created = [obj for obj in db._added if isinstance(obj, Patient)]
    assert created and created[0].gender_identity == "female"


def test_an_update_records_the_submitted_sex_and_the_answer_reads_it_back():
    patient = _make_patient()
    patient.gender_identity = None
    db = _FakeDB({Patient: _FakeQuery([patient]), User: _FakeQuery([_make_user(id=1, role="patient")]),
                  DoctorPatient: _FakeQuery([]), RehabPlan: _FakeQuery([])})
    answer = clinic_admin.update_clinic_patient(
        patient_id=patient.id, patient_data=ClinicPatientUpdate(gender="male"),
        db=db, current_user=_make_user(), clinic_id=1,
    )
    assert patient.gender_identity == "male"
    assert answer.gender == "male"


def test_an_update_without_a_sex_leaves_the_record_alone():
    patient = _make_patient()
    patient.gender_identity = "female"
    db = _FakeDB({Patient: _FakeQuery([patient]), User: _FakeQuery([_make_user(id=1, role="patient")]),
                  DoctorPatient: _FakeQuery([]), RehabPlan: _FakeQuery([])})
    clinic_admin.update_clinic_patient(
        patient_id=patient.id, patient_data=ClinicPatientUpdate(diagnosis="Knee"),
        db=db, current_user=_make_user(), clinic_id=1,
    )
    assert patient.gender_identity == "female"


def test_a_value_outside_the_vocabulary_is_never_reported_as_the_record_sex():
    patient = _make_patient()
    patient.gender_identity = "F"
    assert clinic_admin.recorded_patient_sex(patient) is None
