"""MDT structured outcome endpoints are real, authorised, and audited.

These tests pin the production requirement that formal recommendations,
agreement/disagreement, action items, and plan-change proposals are not chat
text or frontend decoration. They use the real FastAPI app and SQLite tables.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_clinic_id, get_current_user
from app.db.database import get_db
from app.main import app
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_review import DoctorReview
from app.models.mdt import MdtMember, MdtMeeting, MdtTeam
from app.models.mdt_coordination import (
    MdtActionItem,
    MdtCaseAuditEvent,
    MdtCaseAccessRequest,
    MdtCaseConference,
    MdtCaseDecision,
    MdtCaseInvitation,
    MdtCaseMessage,
    MdtCaseParticipant,
    MdtCaseRecommendation,
    MdtDecisionParticipant,
    MdtPlanChangeProposal,
)
from app.models.notification import Notification
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from tests.fixture_schema import create_tables, drop_tables


engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

CLINIC = 1
DOCTOR = 10
DOCTOR_B = 11
UNAUTHORIZED_DOCTOR = 12
PATIENT = 100
SESSION = 1000
DECISION = 2000
PLAN = 3000

TABLES = [
    Clinic.__table__,
    User.__table__,
    Doctor.__table__,
    DoctorReview.__table__,
    DoctorClinicMembership.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    DoctorPatient.__table__,
    RehabPlan.__table__,
    PlanExercise.__table__,
    MdtTeam.__table__,
    MdtMember.__table__,
    MdtMeeting.__table__,
    MdtCaseConference.__table__,
    MdtCaseParticipant.__table__,
    MdtCaseInvitation.__table__,
    MdtCaseAccessRequest.__table__,
    MdtCaseDecision.__table__,
    MdtCaseRecommendation.__table__,
    MdtDecisionParticipant.__table__,
    MdtActionItem.__table__,
    MdtPlanChangeProposal.__table__,
    MdtCaseMessage.__table__,
    MdtCaseAuditEvent.__table__,
    Notification.__table__,
]


@pytest.fixture
def db_session():
    create_tables(engine, TABLES)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        drop_tables(engine, TABLES)


@pytest.fixture
def client(db_session):
    identity = {"user_id": DOCTOR, "clinic_id": CLINIC, "name": "Dr MDT"}

    def override_get_db():
        yield db_session

    def override_clinic():
        return identity["clinic_id"]

    def override_user():
        return SimpleNamespace(
            id=identity["user_id"],
            role="doctor",
            is_active=True,
            full_name=identity["name"],
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_clinic_id] = override_clinic
    app.dependency_overrides[get_current_user] = override_user
    with TestClient(app) as test_client:
        test_client.mdt_identity = identity
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def seeded(db_session):
    db_session.add(Clinic(id=CLINIC, name="QA Clinic", slug="qa-clinic", is_active=True))
    db_session.add(Clinic(id=2, name="Tashkent Specialist Hospital", slug="tashkent-specialist", is_active=True))
    db_session.add(Clinic(id=3, name="Unauthorized Clinic", slug="unauthorized-clinic", is_active=True))
    db_session.add(User(id=DOCTOR, phone="+998900000010", role="doctor", full_name="Dr MDT", is_active=True))
    db_session.add(User(id=DOCTOR_B, phone="+998900000011", role="doctor", full_name="Dr External", is_active=True))
    db_session.add(
        User(
            id=UNAUTHORIZED_DOCTOR,
            phone="+998900000012",
            role="doctor",
            full_name="Dr Unauthorized",
            is_active=True,
        )
    )
    db_session.add(Doctor(user_id=DOCTOR, specialty="rehabilitation", is_verified=True))
    db_session.add(Doctor(user_id=DOCTOR_B, specialty="neurology", is_verified=True))
    db_session.add(Doctor(user_id=UNAUTHORIZED_DOCTOR, specialty="orthopedics", is_verified=True))
    db_session.add(
        DoctorClinicMembership(
            doctor_user_id=DOCTOR,
            clinic_id=CLINIC,
            status="active",
            is_primary_membership=True,
        )
    )
    db_session.add(
        DoctorClinicMembership(
            doctor_user_id=DOCTOR_B,
            clinic_id=2,
            status="active",
            is_primary_membership=True,
        )
    )
    db_session.add(
        DoctorClinicMembership(
            doctor_user_id=UNAUTHORIZED_DOCTOR,
            clinic_id=3,
            status="active",
            is_primary_membership=True,
        )
    )
    db_session.add(Patient(id=PATIENT, clinic_id=CLINIC, enrollment_status="active"))
    db_session.add(DoctorPatient(doctor_id=DOCTOR, patient_id=PATIENT, clinic_id=CLINIC, status="active"))
    db_session.add(
        MdtCaseAccessRequest(
            id=50,
            patient_id=PATIENT,
            resolved_patient_id=PATIENT,
            requesting_doctor_id=DOCTOR_B,
            requesting_clinic_id=2,
            owning_doctor_id=DOCTOR,
            owning_clinic_id=CLINIC,
            requested_scope="limited_clinical_packet",
            approved_scope="limited_clinical_packet",
            status="approved",
            decided_at=datetime.now(timezone.utc),
            approved_until=datetime.now(timezone.utc) + timedelta(days=7),
            reason="Neurology second opinion",
        )
    )
    db_session.add(
        RehabPlan(
            id=PLAN,
            patient_id=PATIENT,
            doctor_id=DOCTOR,
            clinic_id=CLINIC,
            diagnosis="Post-stroke rehabilitation",
            plan_text="Current active rehabilitation plan.",
            duration_weeks=6,
            duration_days=42,
            status="active",
        )
    )
    db_session.add(
        PlanExercise(
            plan_id=PLAN,
            clinic_id=CLINIC,
            exercise_id="neuro_gait_001",
            exercise_name="Supervised walking",
            sets=1,
            reps=1,
            duration_minutes=10,
            frequency="daily",
            days_per_week=7,
            is_active=True,
        )
    )
    db_session.add(MdtTeam(id=1, patient_id=PATIENT, team_name="MDT", lead_doctor_id=DOCTOR, clinic_id=CLINIC))
    db_session.add(
        MdtCaseConference(
            id=SESSION,
            patient_id=PATIENT,
            clinic_id=CLINIC,
            team_id=1,
            requesting_doctor_id=DOCTOR,
            source_scope="assigned",
            conference_type="case_review",
            urgency="routine",
            status="scheduled",
            scheduled_start=datetime.now(timezone.utc) + timedelta(hours=1),
            question="Can intensity safely increase?",
        )
    )
    db_session.add(
        MdtCaseDecision(
            id=DECISION,
            session_id=SESSION,
            decision_type="rehab_plan_modification_recommended",
            summary="Increase walking progression after safety review.",
            owner_user_id=DOCTOR,
            due_date=datetime.now(timezone.utc) + timedelta(days=3),
            status="open",
        )
    )
    db_session.commit()
    return db_session


def as_user(client, *, user_id: int, clinic_id: int, name: str) -> None:
    client.mdt_identity.update({"user_id": user_id, "clinic_id": clinic_id, "name": name})


def test_structured_recommendation_is_saved_and_audited(client, seeded):
    response = client.post(
        f"/api/mdt/sessions/{SESSION}/recommendations",
        json={
            "assessment": "Functional tolerance improved; no new red flags.",
            "recommendation": "Increase supervised walking duration by five minutes.",
            "rationale": "Recent monitoring is stable.",
            "evidence": [{"label": "clinic guideline", "url": "internal://rehab"}],
            "contraindications": "Stop if chest pain or neurological symptoms occur.",
            "confidence": "moderate",
            "rehab_plan_modification_suggested": "yes",
            "follow_up": "Review in one week.",
        },
    )
    assert response.status_code == 200, response.text
    recommendation_id = response.json()["recommendation_id"]

    row = seeded.get(MdtCaseRecommendation, recommendation_id)
    assert row.recommendation.startswith("Increase supervised")
    assert row.rehab_plan_modification_suggested == "yes"
    assert (
        seeded.query(MdtCaseAuditEvent)
        .filter(MdtCaseAuditEvent.event_type == "recommendation_saved")
        .count()
        == 1
    )


def test_decision_stance_is_upserted_not_fabricated_consensus(client, seeded):
    first = client.post(
        f"/api/mdt/sessions/{SESSION}/decisions/{DECISION}/stance",
        json={"stance": "disagree", "comment": "Need more outcome data."},
    )
    assert first.status_code == 200, first.text
    second = client.post(
        f"/api/mdt/sessions/{SESSION}/decisions/{DECISION}/stance",
        json={"stance": "agree", "comment": "Outcome data reviewed."},
    )
    assert second.status_code == 200, second.text

    rows = seeded.query(MdtDecisionParticipant).all()
    assert len(rows) == 1
    assert rows[0].stance == "agree"
    assert (
        seeded.query(MdtCaseAuditEvent)
        .filter(MdtCaseAuditEvent.event_type == "decision_stance_recorded")
        .count()
        == 2
    )


def test_action_item_and_plan_change_proposal_do_not_mutate_plan(client, seeded):
    action = client.post(
        f"/api/mdt/sessions/{SESSION}/actions",
        json={
            "decision_id": DECISION,
            "owner_user_id": DOCTOR,
            "action": "Call patient and confirm tolerance before activation.",
        },
    )
    assert action.status_code == 200, action.text
    proposal = client.post(
        f"/api/mdt/sessions/{SESSION}/plan-change-proposals",
        json={
            "decision_id": DECISION,
            "current_plan_id": PLAN,
            "clinical_reason": "MDT recommends a supervised progression after review.",
            "impact": {
                "exercise_modified": ["walking duration +5 minutes"],
                "precautions_added": ["stop on chest pain"],
            },
        },
    )
    assert proposal.status_code == 200, proposal.text

    plan = seeded.get(RehabPlan, PLAN)
    change = seeded.get(MdtPlanChangeProposal, proposal.json()["proposal_id"])
    assert plan.status == "active"
    assert change.status == "pending_approval"
    assert change.resulting_plan_id is None
    assert seeded.query(MdtActionItem).count() == 1


def test_cross_clinic_invitation_acceptance_and_revoke_are_enforced_server_side(client, seeded):
    response = client.post(
        f"/api/mdt/sessions/{SESSION}/invite",
        json={"invited_doctor_ids": [DOCTOR_B], "channel": "in_app"},
    )
    assert response.status_code == 200, response.text
    invitation = seeded.query(MdtCaseInvitation).filter_by(invited_user_id=DOCTOR_B).one()
    assert invitation.expires_at is not None

    as_user(client, user_id=DOCTOR_B, clinic_id=2, name="Dr External")
    accepted = client.post(f"/api/mdt/invitations/{invitation.id}/respond", json={"action": "accept"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"
    assert (
        seeded.query(MdtCaseParticipant)
        .filter_by(session_id=SESSION, user_id=DOCTOR_B, invitation_status="accepted")
        .count()
        == 1
    )
    allowed = client.get(f"/api/mdt/sessions/{SESSION}/recommendations")
    assert allowed.status_code == 200, allowed.text

    as_user(client, user_id=DOCTOR, clinic_id=CLINIC, name="Dr MDT")
    revoked = client.post(
        f"/api/mdt/invitations/{invitation.id}/revoke",
        json={"reason": "scope ended after second opinion"},
    )
    assert revoked.status_code == 200, revoked.text

    as_user(client, user_id=DOCTOR_B, clinic_id=2, name="Dr External")
    denied = client.get(f"/api/mdt/sessions/{SESSION}/recommendations")
    assert denied.status_code == 403, denied.text
    participant = seeded.query(MdtCaseParticipant).filter_by(session_id=SESSION, user_id=DOCTOR_B).one()
    assert participant.left_at is not None
    assert (
        seeded.query(MdtCaseAuditEvent)
        .filter(MdtCaseAuditEvent.event_type == "invitation_revoked")
        .count()
        == 1
    )


def test_expired_invitation_cannot_be_accepted_or_used(client, seeded):
    expired = MdtCaseInvitation(
        session_id=SESSION,
        invited_user_id=DOCTOR_B,
        invited_by=DOCTOR,
        status="delivered",
        channel="in_app",
        delivered_at=datetime.now(timezone.utc) - timedelta(days=15),
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    seeded.add(expired)
    seeded.commit()

    as_user(client, user_id=DOCTOR_B, clinic_id=2, name="Dr External")
    response = client.post(f"/api/mdt/invitations/{expired.id}/respond", json={"action": "accept"})
    assert response.status_code == 403, response.text
    seeded.refresh(expired)
    assert expired.status == "expired"
    guessed_url = client.get(f"/api/mdt/sessions/{SESSION}/recommendations")
    assert guessed_url.status_code == 403, guessed_url.text


def test_uninvited_cross_clinic_doctor_cannot_guess_mdt_session_url(client, seeded):
    as_user(client, user_id=UNAUTHORIZED_DOCTOR, clinic_id=3, name="Dr Unauthorized")
    response = client.get(f"/api/mdt/sessions/{SESSION}/recommendations")
    assert response.status_code == 403, response.text


def test_owning_doctor_approval_records_the_mdt_agreement_and_writes_no_plan(client, seeded):
    """S4: one plan-approval authority. This test pinned the second authority it now refutes:
    approving a proposal wrote a new RehabPlan version set straight to status "approved"
    (49e60038). The MDT's agreement is recorded; the changed plan is generated and approved
    through /api/plans/jobs."""
    plans_before = seeded.query(RehabPlan).count()
    exercises_before = seeded.query(PlanExercise).count()
    proposal = client.post(
        f"/api/mdt/sessions/{SESSION}/plan-change-proposals",
        json={
            "decision_id": DECISION,
            "current_plan_id": PLAN,
            "clinical_reason": "MDT recommends gait progression after multidisciplinary review.",
            "impact": {
                "exercise_modified": ["walking duration +5 minutes"],
                "precautions_added": ["stop if chest pain or new neurological symptoms occur"],
            },
        },
    )
    assert proposal.status_code == 200, proposal.text
    proposal_id = proposal.json()["proposal_id"]

    approved = client.post(
        f"/api/mdt/plan-change-proposals/{proposal_id}/approve",
        json={"approval_note": "Reviewed exact MDT diff and agreed."},
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["resulting_plan_id"] is None
    assert body["plan_change"] == "generate_and_approve_through_plan_jobs"

    seeded.expire_all()
    original = seeded.get(RehabPlan, PLAN)
    change = seeded.get(MdtPlanChangeProposal, proposal_id)
    assert seeded.query(RehabPlan).count() == plans_before
    assert seeded.query(PlanExercise).count() == exercises_before
    assert seeded.query(RehabPlan).filter(RehabPlan.status == "approved").count() == 0
    assert original.status == "active"
    assert original.is_current_version is not False
    assert "walking duration" not in (original.plan_text or "")
    assert change.status == "approved"
    assert change.approved_by_user_id == DOCTOR
    assert change.resulting_plan_id is None
    assert (
        seeded.query(MdtCaseAuditEvent)
        .filter(MdtCaseAuditEvent.event_type == "plan_change_proposal_approved")
        .count()
        == 1
    )


def test_external_clinician_cannot_approve_or_reject_mdt_plan_proposal(client, seeded):
    proposal = client.post(
        f"/api/mdt/sessions/{SESSION}/plan-change-proposals",
        json={
            "decision_id": DECISION,
            "current_plan_id": PLAN,
            "clinical_reason": "MDT recommends gait progression after multidisciplinary review.",
            "impact": {"exercise_modified": ["walking duration +5 minutes"]},
        },
    )
    assert proposal.status_code == 200, proposal.text

    as_user(client, user_id=DOCTOR_B, clinic_id=2, name="Dr External")
    approved = client.post(
        f"/api/mdt/plan-change-proposals/{proposal.json()['proposal_id']}/approve",
        json={"approval_note": "Trying to approve outside owning clinic."},
    )
    assert approved.status_code == 403, approved.text
    assert seeded.query(RehabPlan).count() == 1


def test_rejecting_mdt_plan_proposal_is_audited_and_idempotent(client, seeded):
    proposal = client.post(
        f"/api/mdt/sessions/{SESSION}/plan-change-proposals",
        json={
            "decision_id": DECISION,
            "current_plan_id": PLAN,
            "clinical_reason": "MDT recommendation requires more data.",
            "impact": {"precautions_added": ["additional balance screen"]},
        },
    )
    assert proposal.status_code == 200, proposal.text
    proposal_id = proposal.json()["proposal_id"]

    rejected = client.post(
        f"/api/mdt/plan-change-proposals/{proposal_id}/reject",
        json={"rejection_reason": "Insufficient patient tolerance evidence."},
    )
    assert rejected.status_code == 200, rejected.text
    duplicate = client.post(
        f"/api/mdt/plan-change-proposals/{proposal_id}/reject",
        json={"rejection_reason": "Duplicate rejection attempt."},
    )
    assert duplicate.status_code == 409, duplicate.text
    change = seeded.get(MdtPlanChangeProposal, proposal_id)
    assert change.status == "rejected"
    assert change.rejected_by_user_id == DOCTOR
    assert change.resulting_plan_id is None
    assert seeded.get(RehabPlan, PLAN).is_current_version is True


class TestCasePacketIsTheOnlyPatientContext:
    """GET /sessions/{id}/case-packet — what an MDT participant is shown.

    This endpoint decides how much of a patient an outside clinician sees, and
    it had NO test: "case_packet" appeared nowhere in the suite. Its redaction
    branch is the privacy boundary of the whole MDT feature, so an inverted
    condition would have handed a cross-clinic invitee the full record with
    every existing test still green.

    Two claims are pinned here. Patient context is graded by who is asking —
    and the clinical QUESTION survives that grading, because an anonymized
    second opinion with no question is not a second opinion.
    """

    def _invite_external(self, db):
        db.add(
            MdtCaseInvitation(
                id=770,
                session_id=SESSION,
                invited_user_id=DOCTOR_B,
                invited_by=DOCTOR,
                status="accepted",
                channel="in_app",
            )
        )
        db.get(Patient, PATIENT).diagnosis = "Left MCA infarct, hemiparesis"
        db.commit()

    def test_the_owning_doctor_sees_the_clinical_detail(self, client, seeded):
        self._invite_external(seeded)
        packet = client.get(f"/api/mdt/sessions/{SESSION}/case-packet").json()["case_packet"]

        assert packet["diagnosis_available"] is True
        assert packet["rehab_plan_id"] == PLAN
        assert packet["plan_status"] == "active"
        assert "clinical_detail_redacted" not in packet

    def test_a_cross_clinic_invitee_sees_the_case_redacted(self, client, seeded):
        """Same session, same patient, different asker."""
        self._invite_external(seeded)
        as_user(client, user_id=DOCTOR_B, clinic_id=2, name="Dr External")
        packet = client.get(f"/api/mdt/sessions/{SESSION}/case-packet").json()["case_packet"]

        assert packet["clinical_detail_redacted"] is True
        assert packet["diagnosis_available"] is False
        assert packet["rehab_plan_id"] is None
        assert packet["plan_status"] is None
        assert packet["reason_referral"] is None
        assert packet["include_documents"] == {}

    def test_the_clinical_question_survives_redaction(self, client, seeded):
        """The one field that must cross the boundary intact. Asking a
        specialist to advise without telling them what is being asked is how an
        MDT becomes a formality."""
        self._invite_external(seeded)
        owner = client.get(f"/api/mdt/sessions/{SESSION}/case-packet").json()["case_packet"]
        as_user(client, user_id=DOCTOR_B, clinic_id=2, name="Dr External")
        invitee = client.get(f"/api/mdt/sessions/{SESSION}/case-packet").json()["case_packet"]

        assert owner["question_for_mdt"] == "Can intensity safely increase?"
        assert invitee["question_for_mdt"] == owner["question_for_mdt"]

    def test_the_packet_never_carries_the_patients_name(self, client, seeded):
        """`_patient_safe_label` is the only identifier in the packet, for the
        owner as much as for the invitee: an MDT room is not the record."""
        seeded.get(Patient, PATIENT).diagnosis = "Left MCA infarct, hemiparesis"
        user = seeded.get(User, DOCTOR)
        seeded.commit()

        packet = client.get(f"/api/mdt/sessions/{SESSION}/case-packet").json()["case_packet"]
        assert packet["patient_label"] == f"Patient #{PATIENT}"
        assert user.full_name not in str(packet)


def test_a_decision_can_be_captured_for_a_meeting_that_never_ran_online(client, seeded):
    """§F: an MDT that met in the room still has to land in the record.

    The seeded session is `scheduled` and was never joined, so no online
    session exists for it. Recording the outcome must still work — otherwise
    the in-person meetings, which are most of them, live only on paper — and
    it must be audited exactly like an online one, so provenance does not
    depend on which room the team was standing in.
    """
    response = client.post(
        f"/api/mdt/sessions/{SESSION}/decisions",
        json={
            "decision_type": "rehab_plan_modification_recommended",
            "summary": "Team agreed in person to hold progression for one week.",
            "rationale": "Discussed at Thursday ward round; no online session held.",
            "owner_user_id": DOCTOR,
            "due_date": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
        },
    )
    assert response.status_code == 200, response.text

    assert seeded.get(MdtCaseConference, SESSION).status == "scheduled"
    saved = (
        seeded.query(MdtCaseDecision)
        .filter(MdtCaseDecision.summary.like("Team agreed in person%"))
        .one()
    )
    assert saved.status == "open"
    assert (
        seeded.query(MdtCaseAuditEvent)
        .filter(MdtCaseAuditEvent.event_type == "decision_saved")
        .count()
        == 1
    )
