"""RC-029 under PostgreSQL row-level security: the patient and the assigned doctor
read the SAME care-team notice outcome for one check-in.

The check-in is written and read through the real endpoints as the runtime role
`myrehab_app` (NOSUPERUSER, NOBYPASSRLS) with the request's `app.clinic_id` /
`app.user_id`, on the migrated schema. The notice row itself is recipient-scoped
(the patient cannot read the doctor's notification); the outcome is read from
the patient-readable review recorded in the same transaction. Everything runs in
one transaction that is rolled back.
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    "postgresql" not in TEST_URL or os.environ.get("TEST_SCHEMA_SOURCE") != "migrated",
    reason="requires the migrated PostgreSQL schema and its runtime roles",
)

RUNTIME_ROLE = "myrehab_app"


@pytest.mark.parametrize(
    "doctor_is_clinic_member,expected_notice,expected_inbox",
    [
        (True, "persisted", 1),
        # The recipient policy refuses a notice to a doctor with no active clinic
        # membership: the outcome is recorded as failed, never claimed.
        (False, "failed", 0),
    ],
)
def test_patient_and_doctor_read_the_same_notice_outcome(doctor_is_clinic_member, expected_notice, expected_inbox):
    from app.api.deps import get_current_clinic_id
    from app.api.endpoints import checkin
    from app.db.database import get_db
    from app.models.clinic import Clinic
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.doctor_patient import DoctorPatient
    from app.models.notification import Notification
    from app.models.patient import Patient
    from app.models.plan_exercise import PlanExercise
    from app.models.rehab_plan import RehabPlan
    from app.models.user import User

    engine = create_engine(TEST_URL, future=True)
    with engine.connect() as connection:
        outer = connection.begin()
        try:
            if not connection.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar():
                pytest.skip("SET ROLE proof requires a superuser test connection")
            if connection.execute(
                text("SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname = :r"), {"r": RUNTIME_ROLE}
            ).scalar() is not False:
                pytest.skip(f"{RUNTIME_ROLE} must exist as a NOBYPASSRLS runtime role")
            db = Session(bind=connection, join_transaction_mode="create_savepoint")
            tag = uuid4().hex[:8]
            clinic = Clinic(name="RLS Review Clinic", slug=f"rls-review-{tag}", city="Tashkent", is_active=True)
            db.add(clinic)
            db.flush()
            # PRE-EXISTING DRIFT (reported separately): daily_logs.clinic_id has a
            # server default of 1 (v106) and no ORM column, so a check-in needs
            # clinic 1 to exist. A production database has it; provide it here so
            # this test measures its own invariant (engine strict xfail
            # test_a_daily_log_carries_its_patients_clinic_postgres.py).
            if db.get(Clinic, 1) is None:
                db.add(Clinic(id=1, name="Fixture clinic 1", slug=f"fixture-clinic-1-{uuid4().hex[:6]}",
                              city="Tashkent", is_active=True))
                db.flush()
            doctor = User(role="doctor", is_active=True)
            patient_user = User(role="patient", is_active=True)
            db.add_all([doctor, patient_user])
            db.flush()
            patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active",
                              primary_language="ru")
            db.add(patient)
            db.flush()
            db.add(DoctorPatient(doctor_id=doctor.id, patient_id=patient.id, clinic_id=clinic.id, status="active"))
            if doctor_is_clinic_member:
                db.add(DoctorClinicMembership(doctor_user_id=doctor.id, clinic_id=clinic.id, status="active"))
            plan = RehabPlan(
                clinic_id=clinic.id, patient_id=patient.id, doctor_id=doctor.id, status="delivered",
                is_approved=True, is_current_version=True, diagnosis="Synthetic fixture",
                plan_text="Synthetic fixture", version_number=1.0, output_language="ru", ai_raw_response={},
            )
            db.add(plan)
            db.flush()
            db.add(PlanExercise(plan_id=plan.id, exercise_name="Fixture", exercise_id="FIXTURE-0",
                                is_active=True, stop_if_pain_exceeds=None))
            db.commit()

            def as_user(user_id: int) -> None:
                connection.execute(text(f"SET LOCAL ROLE {RUNTIME_ROLE}"))
                connection.execute(text("SELECT set_config('app.clinic_id', :c, true)"), {"c": str(clinic.id)})
                connection.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(user_id)})
                assert connection.execute(text("SELECT current_user")).scalar() == RUNTIME_ROLE

            patient_actor = SimpleNamespace(id=patient_user.id, role="patient", is_active=True)
            doctor_actor = SimpleNamespace(id=doctor.id, role="doctor", is_active=True, is_verified=True)
            current = {"actor": patient_actor}
            app = FastAPI()
            app.include_router(checkin.router, prefix="/api/checkin")
            app.dependency_overrides[get_db] = lambda: db
            app.dependency_overrides[get_current_clinic_id] = lambda: clinic.id
            for route in checkin.router.routes:
                for dependency in route.dependant.dependencies:
                    if dependency.call not in (get_db, get_current_clinic_id):
                        app.dependency_overrides[dependency.call] = lambda: current["actor"]

            with TestClient(app) as client:
                as_user(patient_user.id)
                written = client.post("/api/checkin/daily", json={"pain_score": 6, "mood_score": 7})
                assert written.status_code == 200, written.text
                patient_view = client.get("/api/checkin/today")
                assert patient_view.status_code == 200, patient_view.text

                current["actor"] = doctor_actor
                as_user(doctor.id)
                doctor_view = client.get(f"/api/checkin/patient/{patient.id}")
                assert doctor_view.status_code == 200, doctor_view.text
                doctor_inbox = db.query(Notification).filter(
                    Notification.user_id == doctor.id, Notification.patient_id == patient.id
                ).count()

                as_user(patient_user.id)
                patient_sees_doctor_inbox = db.query(Notification).filter(
                    Notification.user_id == doctor.id, Notification.patient_id == patient.id
                ).count()

            posted = written.json()["recommended_action"]
            mine = patient_view.json()["recommended_action"]
            theirs = doctor_view.json()[0]["recommended_action"]
            assert posted["care_team_notice"] == expected_notice
            assert mine == posted
            assert theirs == posted
            assert doctor_inbox == expected_inbox
            assert patient_sees_doctor_inbox == 0  # the notice row stays recipient-scoped
        finally:
            outer.rollback()
    engine.dispose()
