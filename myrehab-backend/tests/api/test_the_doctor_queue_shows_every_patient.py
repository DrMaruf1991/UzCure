"""The triage queue a doctor works from, and the patients it can drop.

`/api/doctor-workload/` is the doctor's triage dashboard: every assigned
patient, scored and sorted with the highest risk first. It is also the closest
thing the product has to a doctor-workload instrument, so what it counts is what
a workload outcome would be computed from.

It builds the list in a loop, and the loop's body is wrapped in
`except Exception` that logs and continues. A patient whose score raises is not
shown, not flagged, and not counted -- `total_patients` is `len(patients)`,
the length of the list that survived. So the failure is invisible from the
response: a doctor with twelve patients and one exception sees a tidy queue of
eleven and a total of eleven, with nothing to indicate anyone is missing. There
is no ordering guarantee that the dropped patient is a low-risk one; the scorer
touches notifications, tasks, logs and labs, and a patient with more clinical
activity has strictly more ways to raise.

Losing a patient from a triage queue silently is the failure mode a triage queue
exists to prevent, which is why it is pinned here rather than left to the log.

The second half of this file pins the adherence measure this module computes:
    (completed / total * 100) if total_tasks > 0 else None
-- None when there is nothing to measure, never a perfect 100% for a patient with no
tasks. (The DPI surface that computed a second adherence number is retired, S9.)

Requires Postgres.
"""
import os

import pytest

from app.db.database import SessionLocal

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("TEST_DATABASE_URL"), reason="needs the gate database"
    ),
]


@pytest.fixture
def doctor_with_two_patients(now_utc):
    from app.models.clinic import Clinic
    from app.models.doctor_patient import DoctorPatient
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    try:
        clinic = Clinic(name="Triage Queue Clinic", slug="triage-queue-clinic")
        db.add(clinic)
        db.flush()
        doctor = User(role="doctor")
        db.add(doctor)
        db.flush()
        patient_ids = []
        for _ in range(2):
            patient = Patient(
                clinic_id=clinic.id, enrollment_status="active", enrolled_at=now_utc
            )
            db.add(patient)
            db.flush()
            db.add(
                DoctorPatient(
                    doctor_id=doctor.id,
                    patient_id=patient.id,
                    clinic_id=clinic.id,
                    status="active",
                )
            )
            patient_ids.append(patient.id)
        db.commit()
        yield {
            "db": db,
            "clinic_id": clinic.id,
            "doctor": doctor,
            "patient_ids": patient_ids,
        }
    finally:
        db.close()


def _queue(ctx):
    from app.api.endpoints.doctor_workload import get_workload_prioritization

    return get_workload_prioritization(
        current_user=ctx["doctor"], db=ctx["db"], clinic_id=ctx["clinic_id"]
    )


class TestTheQueueWhenNothingFails:
    def test_both_assigned_patients_are_listed(self, doctor_with_two_patients):
        summary = _queue(doctor_with_two_patients)
        assert summary.total_patients == 2
        assert {p.patient_id for p in summary.patients} == set(
            doctor_with_two_patients["patient_ids"]
        )

    def test_the_total_matches_the_list_it_reports(self, doctor_with_two_patients):
        summary = _queue(doctor_with_two_patients)
        assert summary.total_patients == len(summary.patients)


class TestTheQueueWhenOnePatientScoreRaises:
    @staticmethod
    def _break_one(monkeypatch, doomed_patient_id):
        import app.api.endpoints.doctor_workload as mod

        real = mod._compute_risk_score

        def flaky(db, patient_id, patient_name):
            if patient_id == doomed_patient_id:
                raise RuntimeError("scorer blew up on this patient")
            return real(db, patient_id, patient_name)

        monkeypatch.setattr(mod, "_compute_risk_score", flaky)

    def test_a_patient_whose_score_fails_is_still_shown(
        self, doctor_with_two_patients, monkeypatch
    ):
        doomed = doctor_with_two_patients["patient_ids"][0]
        self._break_one(monkeypatch, doomed)
        summary = _queue(doctor_with_two_patients)
        assert doomed in {p.patient_id for p in summary.patients}, (
            f"patient {doomed} raised during scoring and vanished from the queue; "
            f"the doctor sees {summary.total_patients} patients and no error"
        )

    def test_the_total_still_counts_the_assigned_patients(
        self, doctor_with_two_patients, monkeypatch
    ):
        self._break_one(monkeypatch, doctor_with_two_patients["patient_ids"][0])
        summary = _queue(doctor_with_two_patients)
        assert summary.total_patients == 2, (
            f"two patients are assigned; the queue reports "
            f"{summary.total_patients} and flags nothing"
        )


class TestTheMeasureThisModuleGetsRight:
    """The one adherence measure (the DPI surface that computed a second one is retired, S9)."""

    def test_a_patient_with_no_tasks_has_no_adherence_rate(self, doctor_with_two_patients):
        summary = _queue(doctor_with_two_patients)
        for patient in summary.patients:
            assert patient.adherence_rate_7d is None, (
                f"patient {patient.patient_id} has no tasks and reports adherence "
                f"{patient.adherence_rate_7d}; absence of data is not 100%"
            )
