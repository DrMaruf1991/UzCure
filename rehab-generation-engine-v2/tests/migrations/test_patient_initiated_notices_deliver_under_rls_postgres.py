"""Every clinician notice a patient's own request can raise is deliverable under the
production row-level-security model (RC-029a class guard).

A patient's web request runs as the runtime role `myrehab_app` (NOSUPERUSER,
NOBYPASSRLS) with `app.clinic_id` = the patient's clinic and `app.user_id` = the
patient. The router delivers a doctor-targeted notice by swapping only
`app.user_id` to the recipient (`recipient_delivery_scope`); the recipient
policy on `notifications` (app/db/rls.py `_recipient_scoped_condition`) then
requires the recipient's active affiliation with the clinic and the subject
patient in the clinic.

Matrix: every doctor-targeted event type in ROUTING_RULES x the patient web
principal, against a production-shaped fixture (an assigned doctor with an
active clinic membership). Any new doctor-targeted event is covered
automatically. A second axis proves the refusal the earlier fixture hit: a
doctor assigned to the patient but with no active clinic membership cannot be
written to -- and that refusal is reported in the router result, never silent.
One transaction, rolled back.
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


def _doctor_events():
    from app.services.notification_router import ROUTING_RULES

    return sorted(name for name, rule in ROUTING_RULES.items() if rule.get("target") == "doctor")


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
        clinic = Clinic(name="Notice Matrix Clinic", slug=f"notice-matrix-{tag}", city="Tashkent", is_active=True)
        db.add(clinic)
        db.flush()
        member = User(role="doctor", is_active=True)
        stray = User(role="doctor", is_active=True)
        patient_user = User(role="patient", is_active=True)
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

        yield db, connection, patient, member, stray, as_patient, as_owner, assign
    finally:
        outer.rollback()
        connection.close()
        engine.dispose()


def _stage(db, event_type, patient, doctor):
    from app.services.notification_router import NotificationEvent, UnifiedNotificationRouter

    event = NotificationEvent(
        event_type=event_type,
        patient_id=patient.id,
        doctor_user_id=doctor.id,
        title="Synthetic notice",
        body="Synthetic notice body",
        template_params={"patient_id": patient.id},
        dedup_ref_key=f"matrix:{uuid4().hex}",
    )
    return UnifiedNotificationRouter(db).stage(event)


def _inbox(connection, doctor, patient, event_type):
    return connection.execute(
        text("SELECT count(*) FROM notifications WHERE user_id = :d AND patient_id = :p AND notification_type = :t"),
        {"d": doctor.id, "p": patient.id, "t": event_type},
    ).scalar()


@pytest.mark.parametrize("event_type", _doctor_events())
def test_a_patient_request_delivers_to_an_affiliated_assigned_doctor(world, event_type):
    db, connection, patient, member, _stray, as_patient, as_owner, assign = world
    assign(member)

    as_patient()
    result = _stage(db, event_type, patient, member)
    as_owner()

    assert [e for e in result["errors"] if not e.startswith("caregiver:")] == [], result
    if "tier_disabled" in result["channels_attempted"]:
        pytest.skip("muted by preference (none set here)")
    assert _inbox(connection, member, patient, event_type) == 1, result


def test_a_doctor_without_clinic_membership_is_refused_and_the_refusal_is_reported(world):
    db, connection, patient, _member, stray, as_patient, as_owner, assign = world
    assign(stray)

    as_patient()
    result = _stage(db, "symptom_submitted", patient, stray)
    as_owner()

    assert any("row-level security" in e or "router_sync" in e for e in result["errors"]), result
    assert result.get("_pending_db_channels") == []
    assert _inbox(connection, stray, patient, "symptom_submitted") == 0
