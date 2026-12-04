"""Who reads an MDT patient's full record (spec 2026-09-24 §1).

The owner and accepted participants read it while the case is open and for 14
days after it was scheduled; an outside doctor only while holding a current
full-case approval for this patient. Everyone else gets the reason."""

import os
from datetime import timedelta
from types import SimpleNamespace

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="the chart's tables and the audit chain are PostgreSQL-only here",
    ),
]

from app.api.endpoints.mdt_coordination import _record_access
from app.db.database import SessionLocal
from app.models.mdt_coordination import MdtCaseAccessRequest, MdtCaseConference
from tests.api.mdt_record_world import build_world, make_client

def _ago(delta):
    """A parametrized time, resolved against the test's own instant (`now_utc`, read when the test runs).

    Parametrize values are built at collection; a clock read there is minutes to hours old by the time
    the test runs, and the fourteen-day boundary below has a one-hour margin.
    """
    return lambda now: now - delta


def _resolved(value, now):
    return value(now) if callable(value) else value


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def world(db):
    return build_world(db)


def _access(db, world, user_id):
    return _record_access(db, db.get(MdtCaseConference, world.session), SimpleNamespace(id=user_id, role="doctor"))


def test_the_owner_and_an_accepted_colleague_read_the_record(db, world):
    assert _access(db, world, world.owner) == (None, world.clinic)
    assert _access(db, world, world.colleague) == (None, world.clinic)


def test_an_outside_doctor_with_a_full_approval_reads_it_in_the_patients_clinic(db, world):
    assert _access(db, world, world.outside) == (None, world.clinic)


@pytest.mark.parametrize(
    "change, reason",
    [
        ({"approved_scope": "limited_clinical_packet"}, "outside_access_limited"),
        ({"approved_scope": "anonymized_second_opinion"}, "outside_access_limited"),
        ({"approved_until": _ago(timedelta(minutes=1))}, "outside_access_not_approved"),
        ({"status": "pending"}, "outside_access_not_approved"),
        ({"status": "rejected"}, "outside_access_not_approved"),
    ],
)
def test_an_outside_doctor_without_a_current_full_approval_is_told_why(db, world, change, reason, now_utc):
    approval = db.get(MdtCaseAccessRequest, world.approval)
    for field, value in change.items():
        setattr(approval, field, _resolved(value, now_utc))
    db.flush()
    assert _access(db, world, world.outside) == (reason, None)


def test_an_approval_for_another_patient_opens_nothing(db, world):
    approval = db.get(MdtCaseAccessRequest, world.approval)
    approval.patient_id = approval.resolved_patient_id = world.other_patient
    db.flush()
    assert _access(db, world, world.outside) == ("outside_access_not_approved", None)


@pytest.mark.parametrize(
    "change, reason",
    [
        ({"privacy_level": "limited_clinical_packet"}, "case_limited"),
        ({"privacy_level": "anonymized_second_opinion"}, "case_limited"),
        ({"status": "completed"}, "case_closed"),
        ({"status": "cancelled"}, "case_closed"),
        ({"closed_at": _ago(timedelta(0))}, "case_closed"),
        ({"scheduled_start": _ago(timedelta(days=15))}, "access_expired"),
    ],
)
def test_the_case_itself_can_withhold_the_record(db, world, change, reason, now_utc):
    session = db.get(MdtCaseConference, world.session)
    for field, value in change.items():
        setattr(session, field, _resolved(value, now_utc))
    db.flush()
    assert _access(db, world, world.colleague) == (reason, None)


def test_access_holds_until_fourteen_days_after_the_meeting(db, world, now_utc):
    db.get(MdtCaseConference, world.session).scheduled_start = now_utc - timedelta(days=13, hours=23)
    db.flush()
    assert _access(db, world, world.colleague) == (None, world.clinic)


def test_an_unscheduled_case_counts_its_fourteen_days_from_creation(db, world, now_utc):
    session = db.get(MdtCaseConference, world.session)
    session.scheduled_start = None
    session.created_at = now_utc - timedelta(days=15)
    db.flush()
    assert _access(db, world, world.colleague) == ("access_expired", None)


def test_the_case_packet_no_longer_redacts_an_outside_doctor_with_full_access(db, world):
    db.commit()
    client = make_client()
    client.as_doctor(world.outside, world.outside_clinic, "Dr Outside")
    packet = client.get(f"/api/mdt/sessions/{world.session}/case-packet").json()["case_packet"]
    assert "clinical_detail_redacted" not in packet


def test_the_case_packet_still_redacts_a_limited_approval(db, world):
    db.get(MdtCaseAccessRequest, world.approval).approved_scope = "limited_clinical_packet"
    db.commit()
    client = make_client()
    client.as_doctor(world.outside, world.outside_clinic, "Dr Outside")
    packet = client.get(f"/api/mdt/sessions/{world.session}/case-packet").json()["case_packet"]
    assert packet["clinical_detail_redacted"] is True
    assert packet["question_for_mdt"] == "Can intensity safely increase?"
