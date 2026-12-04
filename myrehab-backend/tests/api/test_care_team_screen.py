"""The "Your team" screen composer, for the parts that are logic and not mapping.

Three things in `patient_care_team` can be wrong while every field still
serialises: which teleconsult becomes the card, whether its button is live, and
what "N of N things shared" counts. The rest of the module is attribute copying
that a contract test already covers.
"""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.api.endpoints.patient_care_team import (
    ONLINE_WITHIN_MINUTES,
    _caregivers,
    _doctors,
    _next_teleconsult,
)
from app.models.caregiver import CAREGIVER_PERMISSIONS, CaregiverLink
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.message import Message
from app.models.patient import Patient
# Both CaregiverLink and DoctorPatient eagerly join their patient, and
# Patient in turn eagerly loads its enrollment history, so every engine
# below needs these two whether or not the test reads them.
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.teleconsultation import TeleconsultSession
from app.models.user import User
from app.models.user_session import UserSession
from tests.fixture_schema import create_tables

NOW = datetime(2026, 9, 5, 12, 0, tzinfo=timezone.utc)


def _session(*tables):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite://")
    create_tables(engine, (Patient.__table__, PatientEnrollmentEvent.__table__, *tables))
    return sessionmaker(bind=engine)()


def _book(db, *, session_id, minutes_from_now, status="scheduled", duration=20):
    db.add(
        TeleconsultSession(
            id=session_id,
            doctor_id=7,
            patient_id=1,
            clinic_id=10,
            session_code=f"code{session_id}",
            scheduled_at=NOW + timedelta(minutes=minutes_from_now),
            duration_minutes=duration,
            status=status,
        )
    )


@pytest.fixture
def teleconsult_db():
    db = _session(TeleconsultSession.__table__, User.__table__)
    try:
        yield db
    finally:
        db.close()


def test_a_slot_nobody_ever_opened_does_not_become_tomorrows_card(teleconsult_db):
    """The reason this is not a plain `.first()`.

    `_auto_cancel_elapsed_scheduled_sessions` only transitions rows a query has
    already loaded, so a session nobody joined stays "scheduled" in the database
    forever. Ordering by `scheduled_at` and taking the earliest row would pin
    last week's dead slot to the top of the screen with a live Join button.
    """
    _book(teleconsult_db, session_id=1, minutes_from_now=-60 * 24 * 7)
    _book(teleconsult_db, session_id=2, minutes_from_now=60 * 24)
    teleconsult_db.commit()

    card = _next_teleconsult(teleconsult_db, patient_id=1, clinic_id=10, now=NOW)

    assert card.session_id == 2
    # ...and the dead one was retired on the way past, not merely skipped.
    assert teleconsult_db.get(TeleconsultSession, 1).status == "cancelled"


def test_the_join_window_comes_from_the_servers_own_constant(teleconsult_db):
    """The button must go live when the join handler would accept the call."""
    from app.api.endpoints.teleconsult import EARLY_JOIN_BUFFER_MINUTES

    _book(teleconsult_db, session_id=1, minutes_from_now=30, duration=20)
    teleconsult_db.commit()

    card = _next_teleconsult(teleconsult_db, patient_id=1, clinic_id=10, now=NOW)

    assert card.can_join_from == NOW + timedelta(minutes=30 - EARLY_JOIN_BUFFER_MINUTES)
    assert card.can_join_until == NOW + timedelta(minutes=30 + 20)
    assert card.is_joinable_now is False


def test_a_session_inside_its_window_is_joinable(teleconsult_db):
    _book(teleconsult_db, session_id=1, minutes_from_now=-5, duration=20)
    teleconsult_db.commit()

    assert _next_teleconsult(teleconsult_db, patient_id=1, clinic_id=10, now=NOW).is_joinable_now


def test_a_booking_the_doctor_has_not_accepted_is_shown_but_never_joinable(teleconsult_db):
    """Otherwise a patient who just booked sees an empty screen — or worse, a
    Join button for a call no doctor has agreed to attend."""
    _book(teleconsult_db, session_id=1, minutes_from_now=1, status="pending")
    teleconsult_db.commit()

    card = _next_teleconsult(teleconsult_db, patient_id=1, clinic_id=10, now=NOW)

    assert card.status == "pending"
    assert card.is_joinable_now is False


def test_another_clinics_session_is_not_this_screens_card(teleconsult_db):
    _book(teleconsult_db, session_id=1, minutes_from_now=60)
    teleconsult_db.commit()

    assert _next_teleconsult(teleconsult_db, patient_id=1, clinic_id=20, now=NOW) is None


@pytest.fixture
def caregiver_db():
    db = _session(CaregiverLink.__table__)
    try:
        yield db
    finally:
        db.close()


def test_things_shared_counts_every_permission_the_family_screen_can_grant(caregiver_db):
    """"5 of 5 things shared" must count the same vocabulary the Family access
    screen edits. `CaregiverResponse` exposes only five of the eight flags, so
    counting from that shape would under-report what a caregiver can see."""
    granted = {column: True for column, _label in CAREGIVER_PERMISSIONS}
    caregiver_db.add(
        CaregiverLink(
            id=1,
            patient_id=1,
            caregiver_name="Kamola",
            relation_type="daughter",
            is_active=True,
            accepted_at=NOW,
            **granted,
        )
    )
    caregiver_db.commit()

    (card,) = _caregivers(caregiver_db, patient_id=1)

    assert card.permissions_total == len(CAREGIVER_PERMISSIONS)
    assert card.permissions_granted == len(CAREGIVER_PERMISSIONS)


def test_an_invite_nobody_accepted_is_not_caring_for_anyone_yet(caregiver_db):
    caregiver_db.add(
        CaregiverLink(id=1, patient_id=1, caregiver_name="Bahodir", is_active=True, accepted_at=None)
    )
    caregiver_db.commit()

    assert _caregivers(caregiver_db, patient_id=1) == []


@pytest.fixture
def doctor_db():
    db = _session(
        DoctorPatient.__table__,
        # DoctorPatient eagerly loads its assignment history.
        DoctorPatientAssignmentEvent.__table__,
        Message.__table__,
        User.__table__,
        UserSession.__table__,
        Doctor.__table__,
    )
    db.add(User(id=7, role="doctor", full_name="Dr M. Salokhiddinov"))
    db.add(Doctor(id=1, user_id=7, specialty="rehabilitation", specialty_status="verified"))
    db.add(
        DoctorPatient(
            id=1, doctor_id=7, patient_id=1, clinic_id=10, status="active", role="primary"
        )
    )
    db.commit()
    try:
        yield db
    finally:
        db.close()


def _seen(db, minutes_ago, *, revoked=False):
    db.add(
        UserSession(
            id=minutes_ago + 1,
            user_id=7,
            expires_at=NOW + timedelta(days=1),
            last_seen_at=NOW - timedelta(minutes=minutes_ago),
            revoked_at=NOW if revoked else None,
        )
    )
    db.commit()


def test_a_doctor_active_a_minute_ago_reads_as_online(doctor_db):
    _seen(doctor_db, 1)
    (card,) = _doctors(doctor_db, patient_id=1, clinic_id=10, now=NOW)
    assert card.is_online is True
    assert card.specialty == "rehabilitation"
    assert card.specialty_verified is True


def test_a_doctor_idle_past_the_threshold_does_not(doctor_db):
    """The chip says "ONLINE", so the boundary is a claim to the patient about
    whether anyone is there to read what they are about to send."""
    _seen(doctor_db, ONLINE_WITHIN_MINUTES + 1)
    (card,) = _doctors(doctor_db, patient_id=1, clinic_id=10, now=NOW)
    assert card.is_online is False


def test_a_doctor_who_has_never_signed_in_is_not_online(doctor_db):
    (card,) = _doctors(doctor_db, patient_id=1, clinic_id=10, now=NOW)
    assert card.is_online is False
    assert card.unread_count == 0
    assert card.last_message is None


def test_a_doctor_who_just_signed_out_is_not_online(doctor_db):
    """last_seen_at freezes at sign-out, so without this the chip would stay
    lit for the rest of the window on a session that no longer exists."""
    _seen(doctor_db, 1, revoked=True)
    (card,) = _doctors(doctor_db, patient_id=1, clinic_id=10, now=NOW)
    assert card.is_online is False


@pytest.fixture
def whole_screen_db():
    """Every table the endpoint touches, so the composed response is exercised.

    The helpers above are unit-tested; this is the only check that the pieces
    serialise together. A Pydantic mismatch in `CareTeamResponse` is a 500 that
    no amount of helper testing would catch before a patient hit it.
    """
    from app.models.clinic import Clinic
    from app.models.nurse_visit import NurseVisit

    db = _session(
        Clinic.__table__,
        CaregiverLink.__table__,
        DoctorPatient.__table__,
        DoctorPatientAssignmentEvent.__table__,
        Doctor.__table__,
        Message.__table__,
        NurseVisit.__table__,
        TeleconsultSession.__table__,
        User.__table__,
        UserSession.__table__,
    )
    db.add(Clinic(id=10, name="UzCure", slug="uzcure", phone="+998 71 200 00 00"))
    db.add(User(id=501, role="patient", full_name="Patient"))
    db.add(User(id=7, role="doctor", full_name="Dr M. Salokhiddinov"))
    db.add(Doctor(id=1, user_id=7, specialty="rehabilitation", specialty_status="verified"))
    db.add(Patient(id=1, user_id=501, clinic_id=10))
    db.add(
        DoctorPatient(
            id=1, doctor_id=7, patient_id=1, clinic_id=10, status="active", role="primary"
        )
    )
    db.add(
        CaregiverLink(
            id=1,
            patient_id=1,
            caregiver_name="Kamola",
            relation_type="daughter",
            is_active=True,
            accepted_at=NOW,
            # Explicit rather than relying on the column defaults, which
            # already grant six of the eight (see the blank-invite test).
            **{column: (column == "can_view_progress") for column, _ in CAREGIVER_PERMISSIONS},
        )
    )
    db.add(
        NurseVisit(
            id=1,
            patient_id=1,
            patient_name="Patient",
            patient_address="Tashkent",
            visit_type="patronage",
            scheduled_date=date(2026, 9, 10),
            scheduled_time="10:00",
            status="scheduled",
            assigned_nurse="Nurse G. Ismoilova",
        )
    )
    _book(db, session_id=1, minutes_from_now=60 * 24)
    db.commit()
    try:
        yield db
    finally:
        db.close()


def test_the_whole_screen_serialises(whole_screen_db, monkeypatch):
    from types import SimpleNamespace

    from app.api.endpoints import patient_care_team

    # Both clocks the screen reads, pinned to the fixture's NOW. Patching only
    # `clinic_today` left the teleconsult cutoff on the real wall clock, so
    # this test passed until the booking NOW+24h fell into the past.
    monkeypatch.setattr(patient_care_team, "clinic_today", lambda: date(2026, 9, 5))
    monkeypatch.setattr(patient_care_team, "clinic_now", lambda: NOW)

    screen = patient_care_team.get_care_team(
        current_user=SimpleNamespace(id=501, role="patient"),
        db=whole_screen_db,
        clinic_id=10,
    )

    assert [d.name for d in screen.doctors] == ["Dr M. Salokhiddinov"]
    assert screen.next_teleconsult.session_id == 1
    assert screen.next_nurse_visit.nurse_name == "Nurse G. Ismoilova"
    assert screen.caregivers[0].permissions_granted == 1
    # The three fields that existed nowhere before this endpoint.
    assert screen.doctors[0].specialty == "rehabilitation"
    assert screen.doctors[0].is_online is False
    assert screen.clinic.phone == "+998 71 200 00 00"
    # No emergency numbers are served (owner decision 2026-10-08, "Remove all").
    assert screen.emergency_numbers == []
    assert screen.unread_total == 0


def test_a_specialty_no_human_has_checked_is_not_reported_as_verified(doctor_db):
    """"confirmed" is not in this vocabulary — the column moves unconfirmed ->
    pending -> verified, so testing for the wrong word would have made every
    doctor on the screen look unverified while reading as deliberate."""
    doctor_db.query(Doctor).filter(Doctor.id == 1).update({"specialty_status": "pending"})
    doctor_db.commit()

    (card,) = _doctors(doctor_db, patient_id=1, clinic_id=10, now=NOW)

    assert card.specialty == "rehabilitation"
    assert card.specialty_verified is False
