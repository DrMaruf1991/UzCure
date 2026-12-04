"""An approved cross-clinic access request admits the doctor who asked, and only that doctor.

Reproduced 2026-09-17 on the local tenant (request backend-o3-mdt-external-invite-scope,
evidence D:/UzCureWork/evidence/opus-3/flows/flow008.json, flow008b.json): doctor 28's approved
request let the owning doctor invite doctor 29, who never asked and was never approved, and
doctor 29 read the session's case packet (clinical free-text question) without accepting.
An invitee refused for eligibility was dropped with 200 and no reason.

Roots (app/api/endpoints/mdt_coordination.py @ bf9f9cb0):
- `_may_invite_doctor` returned True when ANY approved request existed for the patient (no
  filter on requesting doctor, clinic or approved_until) and the invitee had ANY active
  membership in any clinic;
- `_user_may_access_mdt_session` admitted any invitation in invited/delivered/seen/accepted,
  so a pending invitation opened every session route (case packet, recommendations, decisions);
- both invite loops `continue`d past refused invitees.

Runs through the real routes with the module's established SQLite harness
(tests/api/test_mdt_structured_outcomes.py fixtures: dependency overrides for user, clinic, db).
"""

# ruff: noqa: F811 - the shared harness fixtures are imported and requested by name.
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.mdt_coordination import MdtCaseAccessRequest, MdtCaseInvitation
from tests.api.test_mdt_structured_outcomes import (  # noqa: F401 - pytest fixtures
    CLINIC,
    DOCTOR,
    DOCTOR_B,
    PATIENT,
    SESSION,
    UNAUTHORIZED_DOCTOR,
    as_user,
    client,
    db_session,
    seeded,
)

REFUSED = "cross_clinic_access_not_approved"


@pytest.fixture(autouse=True)
def _assignment_events_table(db_session):
    """POST /api/mdt/sessions resolves the owning doctor through the assignment
    history, which the shared harness does not create."""
    from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
    from tests.api.test_mdt_structured_outcomes import engine
    from tests.fixture_schema import create_tables, drop_tables

    create_tables(engine, DoctorPatientAssignmentEvent)
    yield
    drop_tables(engine, DoctorPatientAssignmentEvent)


def _invited_ids(db, session_id):
    return {
        row.invited_user_id
        for row in db.query(MdtCaseInvitation).filter_by(session_id=session_id).all()
    }


def test_an_approval_for_one_external_doctor_does_not_admit_another(client, seeded):
    response = client.post(
        f"/api/mdt/sessions/{SESSION}/invite",
        json={"invited_doctor_ids": [DOCTOR_B, UNAUTHORIZED_DOCTOR], "channel": "in_app"},
    )
    assert response.status_code == 200, response.text
    assert _invited_ids(seeded, SESSION) == {DOCTOR_B}
    body = response.json()
    assert body["notifications_queued"] == 1
    assert body["refused_invitees"] == [{"user_id": UNAUTHORIZED_DOCTOR, "reason": REFUSED}]


def test_scheduling_a_session_reports_who_was_not_invited_and_why(client, seeded):
    response = client.post(
        "/api/mdt/sessions",
        json={
            "patient_id": PATIENT,
            "source_scope": "assigned",
            "conference_type": "case_review",
            "scheduled_start": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            "question": "Second opinion on gait",
            "reason_referral": "Plateau",
            "invited_doctor_ids": [DOCTOR_B, UNAUTHORIZED_DOCTOR],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    session_id = body["session"]["session_id"]
    assert _invited_ids(seeded, session_id) == {DOCTOR_B}
    assert body["notifications_queued"] == 1
    assert body["refused_invitees"] == [{"user_id": UNAUTHORIZED_DOCTOR, "reason": REFUSED}]


def test_an_expired_approval_admits_nobody(client, seeded):
    request = seeded.get(MdtCaseAccessRequest, 50)
    request.approved_until = datetime.now(timezone.utc) - timedelta(minutes=1)
    seeded.commit()
    response = client.post(
        f"/api/mdt/sessions/{SESSION}/invite",
        json={"invited_doctor_ids": [DOCTOR_B], "channel": "in_app"},
    )
    assert response.status_code == 200, response.text
    assert _invited_ids(seeded, SESSION) == set()
    assert response.json()["refused_invitees"] == [{"user_id": DOCTOR_B, "reason": REFUSED}]


def test_an_approval_is_bound_to_the_clinic_the_doctor_asked_from(client, seeded):
    # Doctor B is a member of clinic 2 only; an approval recorded for a request from clinic 3
    # is not an approval of doctor B acting for clinic 2.
    request = seeded.get(MdtCaseAccessRequest, 50)
    request.requesting_clinic_id = 3
    seeded.commit()
    response = client.post(
        f"/api/mdt/sessions/{SESSION}/invite",
        json={"invited_doctor_ids": [DOCTOR_B], "channel": "in_app"},
    )
    assert response.status_code == 200, response.text
    assert _invited_ids(seeded, SESSION) == set()


def test_nobody_invited_leaves_the_session_status_alone(client, seeded):
    response = client.post(
        f"/api/mdt/sessions/{SESSION}/invite",
        json={"invited_doctor_ids": [UNAUTHORIZED_DOCTOR], "channel": "in_app"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["notifications_queued"] == 0
    assert client.get(f"/api/mdt/sessions/{SESSION}").json()["session"]["status"] == "scheduled"


def test_a_pending_invitation_opens_nothing_until_it_is_accepted(client, seeded):
    invited = client.post(
        f"/api/mdt/sessions/{SESSION}/invite",
        json={"invited_doctor_ids": [DOCTOR_B], "channel": "in_app"},
    )
    assert invited.status_code == 200, invited.text
    invitation = seeded.query(MdtCaseInvitation).filter_by(invited_user_id=DOCTOR_B).one()

    as_user(client, user_id=DOCTOR_B, clinic_id=2, name="Dr External")
    # The invitation (dashboard card, respond route) lets the doctor decide; the case does not
    # open before they accept. (The dashboard is not called here: on this SQLite harness its
    # naive/aware datetime comparison raises, which is unrelated to authorization.)
    for path in ("case-packet", "recommendations", "decisions"):
        response = client.get(f"/api/mdt/sessions/{SESSION}/{path}")
        assert response.status_code == 403, f"{path}: {response.status_code} {response.text[:200]}"
        assert "Can intensity safely increase?" not in response.text
    assert client.get(f"/api/mdt/sessions/{SESSION}").status_code == 403

    accepted = client.post(
        f"/api/mdt/invitations/{invitation.id}/respond", json={"action": "accept"}
    )
    assert accepted.status_code == 200, accepted.text
    packet = client.get(f"/api/mdt/sessions/{SESSION}/case-packet")
    assert packet.status_code == 200, packet.text
    assert client.get(f"/api/mdt/sessions/{SESSION}/recommendations").status_code == 200


def test_the_same_clinic_colleague_is_still_invitable(client, seeded):
    from app.models.doctor import Doctor
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.user import User

    seeded.add(
        User(id=13, phone="+998900000013", role="doctor", full_name="Dr Colleague", is_active=True)
    )
    seeded.add(Doctor(user_id=13, specialty="neurology", is_verified=True))
    seeded.add(DoctorClinicMembership(doctor_user_id=13, clinic_id=CLINIC, status="active"))
    seeded.commit()
    as_user(client, user_id=DOCTOR, clinic_id=CLINIC, name="Dr MDT")
    response = client.post(
        f"/api/mdt/sessions/{SESSION}/invite",
        json={"invited_doctor_ids": [13], "channel": "in_app"},
    )
    assert response.status_code == 200, response.text
    assert _invited_ids(seeded, SESSION) == {13}
    assert response.json()["refused_invitees"] == []


def test_an_approved_external_doctor_hosting_the_case_invites_the_patients_home_team(
    client, seeded
):
    """The external-request flow keeps working: the approved external doctor schedules the
    conference in their own clinic and invites the owning doctor; a stranger is refused."""
    as_user(client, user_id=DOCTOR_B, clinic_id=2, name="Dr External")
    response = client.post(
        "/api/mdt/sessions",
        json={
            "patient_id": PATIENT,
            "source_scope": "external_request",
            "access_request_id": 50,
            "conference_type": "second_opinion",
            "scheduled_start": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            "question": "Neurology view",
            "reason_referral": "Second opinion",
            "privacy_level": "limited_clinical_packet",
            "invited_doctor_ids": [DOCTOR, UNAUTHORIZED_DOCTOR],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert _invited_ids(seeded, body["session"]["session_id"]) == {DOCTOR}
    assert body["refused_invitees"] == [{"user_id": UNAUTHORIZED_DOCTOR, "reason": REFUSED}]


def test_an_expired_approval_cannot_schedule_an_external_conference(client, seeded):
    request = seeded.get(MdtCaseAccessRequest, 50)
    request.approved_until = datetime.now(timezone.utc) - timedelta(minutes=1)
    seeded.commit()
    as_user(client, user_id=DOCTOR_B, clinic_id=2, name="Dr External")
    response = client.post(
        "/api/mdt/sessions",
        json={
            "patient_id": PATIENT,
            "source_scope": "external_request",
            "conference_type": "second_opinion",
            "scheduled_start": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            "question": "Neurology view",
            "reason_referral": "Second opinion",
            "invited_doctor_ids": [DOCTOR],
        },
    )
    assert response.status_code == 409, response.text
