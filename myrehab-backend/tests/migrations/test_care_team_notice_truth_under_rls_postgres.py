"""The care-team notice outcome a patient is told is the one PostgreSQL row-level security produced.

A patient's request runs as the runtime role ``myrehab_app`` (NOSUPERUSER,
NOBYPASSRLS) with app.clinic_id / app.user_id of the patient. Through the real
router and the real recipient policy:

* an assigned doctor with an active clinic membership -> the notice is queued
  for the doctor's inbox -> the patient is told ``care_team_notice_inbox``;
* an assigned doctor WITHOUT clinic membership -> RLS refuses the write ->
  the patient is told ``care_team_notice_failed``, never "your doctor was notified".

One outer transaction, rolled back; synthetic users only.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    "postgresql" not in TEST_URL or os.environ.get("TEST_SCHEMA_SOURCE") != "migrated",
    reason="requires the migrated PostgreSQL schema and its runtime roles",
)
ROLE = "myrehab_app"


@pytest.fixture
def world():
    from app.models.clinic import Clinic
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.doctor_patient import DoctorPatient
    from app.models.patient import Patient
    from app.models.user import User

    engine = create_engine(TEST_URL, future=True)
    connection = engine.connect()
    outer = connection.begin()
    try:
        if not connection.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar():
            pytest.skip("SET ROLE proof requires a superuser test connection")
        db = Session(bind=connection, join_transaction_mode="create_savepoint")
        tag = uuid4().hex[:8]
        clinic = Clinic(name="Notice Truth Clinic", slug=f"notice-truth-{tag}", city="Tashkent", is_active=True)
        db.add(clinic)
        db.flush()
        member = User(role="doctor", is_active=True)
        stray = User(role="doctor", is_active=True)
        patient_user = User(role="patient", is_active=True, preferred_language="en")
        db.add_all([member, stray, patient_user])
        db.flush()
        patient = Patient(clinic_id=clinic.id, user_id=patient_user.id, enrollment_status="active")
        db.add(patient)
        db.flush()
        db.add(DoctorClinicMembership(doctor_user_id=member.id, clinic_id=clinic.id, status="active"))
        db.flush()

        def as_patient():
            connection.execute(text(f"SET LOCAL ROLE {ROLE}"))
            connection.execute(text("SELECT set_config('app.clinic_id', :c, true)"), {"c": str(clinic.id)})
            connection.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(patient_user.id)})
            connection.execute(text("SELECT set_config('app.bypass_rls', 'off', true)"))

        def as_owner():
            connection.execute(text("RESET ROLE"))

        def assign(doctor):
            as_owner()
            db.add(DoctorPatient(doctor_id=doctor.id, patient_id=patient.id, clinic_id=clinic.id, status="active"))
            db.flush()

        yield db, connection, patient, patient_user, member, stray, as_patient, as_owner, assign
    finally:
        outer.rollback()
        connection.close()
        engine.dispose()


def _report_and_acknowledge(db, patient):
    """The symptom endpoint's two calls: the care-team notice, then the patient's acknowledgement."""
    from app.services.care_team_notice import notify_care_team
    from app.services.notification_router import notify

    notice = notify_care_team(
        db, "symptom_submitted", patient_id=patient.id, template_key="symptom_submitted",
        template_params={"patient_id": patient.id, "patient_name": f"#{patient.id}",
                         "severity": "severe", "symptom_type": "swelling", "pain_score": "-"},
        severity="high", reference_type="daily_log", reference_id=1,
    )
    notify(db, "severe_symptom_alert", patient_id=patient.id, template_key=notice.template_key,
           template_params={}, severity="high", reference_type="daily_log", reference_id=1)
    return notice


def _patient_ack(connection, patient_user):
    return connection.execute(
        text("SELECT template_key, body FROM notifications WHERE user_id = :u "
             "AND notification_type = 'severe_symptom_alert'"),
        {"u": patient_user.id},
    ).one()


def test_an_affiliated_doctor_receives_it_and_the_patient_is_told_inbox(world):
    db, connection, patient, patient_user, member, _stray, as_patient, as_owner, assign = world
    assign(member)
    as_patient()
    notice = _report_and_acknowledge(db, patient)
    as_owner()
    assert notice.state == "inbox", notice
    queued = connection.execute(
        text("SELECT count(*) FROM notification_coalesce_queue WHERE user_id = :d AND event_type = 'symptom_submitted'"),
        {"d": member.id},
    ).scalar()
    inbox = connection.execute(
        text("SELECT count(*) FROM notifications WHERE user_id = :d AND notification_type = 'symptom_submitted'"),
        {"d": member.id},
    ).scalar()
    assert queued + inbox >= 1
    template_key, body = _patient_ack(connection, patient_user)
    assert template_key == "care_team_notice_inbox"
    assert body == "Your report was sent to your care team's inbox."


def test_an_rls_refusal_is_told_to_the_patient_as_not_reached(world, caplog):
    import logging

    db, connection, patient, patient_user, _member, stray, as_patient, as_owner, assign = world
    assign(stray)
    as_patient()
    with caplog.at_level(logging.ERROR, logger="app.services.care_team_notice"):
        notice = _report_and_acknowledge(db, patient)
    as_owner()
    assert notice.state == "failed", notice
    assert connection.execute(
        text("SELECT count(*) FROM notifications WHERE user_id = :d"), {"d": stray.id}
    ).scalar() == 0
    template_key, body = _patient_ack(connection, patient_user)
    assert template_key == "care_team_notice_failed"
    assert body == "Your report was saved, but we could not reach your care team."
    assert any("NOT SENT" in r.getMessage() for r in caplog.records if r.levelno == logging.ERROR)
