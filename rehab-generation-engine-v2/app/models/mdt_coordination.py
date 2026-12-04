"""
MDT case conference coordination (second opinion, cross-clinic access, audit).
Complements legacy MdtTeam / MdtMeeting in mdt.py.
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    Index,
)
from sqlalchemy.sql import func

from app.db.database import Base


class MdtCaseConference(Base):
    """
    Product name: MDT session / case conference.
    Maps to user spec \"MdtSession\".
    """

    __tablename__ = "mdt_case_conferences"
    __table_args__ = (
        Index("ix_mdt_case_conferences_patient", "patient_id"),
        Index("ix_mdt_case_conferences_clinic", "clinic_id"),
        Index("ix_mdt_case_conferences_status", "status"),
        Index("ix_mdt_case_conferences_scheduled_start", "scheduled_start"),
    )

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False, index=True)
    team_id = Column(
        Integer, ForeignKey("mdt_teams.id", ondelete="SET NULL"), nullable=True, index=True
    )
    mdt_meeting_id = Column(
        Integer, ForeignKey("mdt_meetings.id", ondelete="SET NULL"), nullable=True, index=True
    )

    requesting_doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    owning_doctor_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)

    source_scope = Column(String(40), nullable=False, default="assigned")
    conference_type = Column(String(80), nullable=False)
    urgency = Column(String(40), nullable=False, default="routine")
    status = Column(String(60), nullable=False, default="draft")

    scheduled_start = Column(DateTime(timezone=True), nullable=True)
    scheduled_end = Column(DateTime(timezone=True), nullable=True)
    tz = Column(String(64), nullable=True, default="Asia/Tashkent")

    question = Column(Text, nullable=True)
    reason_referral = Column(Text, nullable=True)
    requested_specialties = Column(JSON, nullable=True)
    privacy_level = Column(String(40), nullable=True, default="full_case")
    include_documents = Column(JSON, nullable=True)
    case_packet_json = Column(JSON, nullable=True)
    meeting_format = Column(String(40), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    closed_at = Column(DateTime(timezone=True), nullable=True)


class MdtCaseParticipant(Base):
    __tablename__ = "mdt_case_participants"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(
        Integer,
        ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role = Column(String(60), nullable=True)
    specialty = Column(String(120), nullable=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=True, index=True)
    invitation_status = Column(String(40), nullable=True)
    joined_at = Column(DateTime(timezone=True), nullable=True)
    left_at = Column(DateTime(timezone=True), nullable=True)


class MdtCaseInvitation(Base):
    __tablename__ = "mdt_case_invitations"
    __table_args__ = (Index("ix_mdt_case_inv_session_user", "session_id", "invited_user_id"),)

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(
        Integer,
        ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    invited_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    invited_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    status = Column(String(40), nullable=False, default="invited", index=True)
    channel = Column(String(40), nullable=True, default="in_app")
    expires_at = Column(DateTime(timezone=True), nullable=True, index=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    seen_at = Column(DateTime(timezone=True), nullable=True)
    responded_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    revoked_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    decline_reason = Column(Text, nullable=True)
    delegated_to_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)


class MdtCaseAccessRequest(Base):
    __tablename__ = "mdt_case_access_requests"
    __table_args__ = (Index("ix_mdt_access_patient_status", "patient_id", "status"),)

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=True, index=True
    )
    requesting_doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    requesting_clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False)
    owning_doctor_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    owning_clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False)
    requested_scope = Column(String(40), nullable=False)
    reason = Column(Text, nullable=True)
    status = Column(String(40), nullable=False, default="pending", index=True)
    approved_scope = Column(String(40), nullable=True)
    approved_until = Column(DateTime(timezone=True), nullable=True)
    rejection_reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    remote_patient_identifier = Column(String(120), nullable=True)
    remote_clinic_label = Column(String(255), nullable=True)
    region = Column(String(120), nullable=True)
    clinical_question = Column(Text, nullable=True)
    requested_specialty = Column(String(120), nullable=True)
    urgency = Column(String(40), nullable=True)
    proposed_start = Column(DateTime(timezone=True), nullable=True)
    privacy_level = Column(String(40), nullable=True)
    resolved_patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    approval_note = Column(Text, nullable=True)


class MdtCaseDecision(Base):
    __tablename__ = "mdt_case_decisions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(
        Integer,
        ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    decision_type = Column(String(80), nullable=False)
    summary = Column(Text, nullable=False)
    rationale = Column(Text, nullable=True)
    owner_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    due_date = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(40), nullable=False, default="open")
    linked_plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True
    )
    linked_patient_action_id = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class MdtCaseRecommendation(Base):
    """A formal specialist recommendation, separate from ordinary MDT chat."""

    __tablename__ = "mdt_case_recommendations"
    __table_args__ = (
        Index("ix_mdt_case_recommendations_session", "session_id", "created_at"),
        Index("ix_mdt_case_recommendations_author", "author_user_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(
        Integer,
        ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    author_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    author_role = Column(String(120), nullable=True)
    specialty = Column(String(120), nullable=True)
    organization_label = Column(String(255), nullable=True)
    assessment = Column(Text, nullable=False)
    recommendation = Column(Text, nullable=False)
    rationale = Column(Text, nullable=True)
    evidence_json = Column(JSON, nullable=True)
    contraindications = Column(Text, nullable=True)
    confidence = Column(String(40), nullable=True)
    rehab_plan_modification_suggested = Column(String(20), nullable=False, default="no")
    follow_up = Column(Text, nullable=True)
    status = Column(String(40), nullable=False, default="active", index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class MdtDecisionParticipant(Base):
    """Explicit agreement state for consensus/disagreement; comments alone are not consensus."""

    __tablename__ = "mdt_decision_participants"
    __table_args__ = (
        Index("ix_mdt_decision_participant_unique", "decision_id", "user_id", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    decision_id = Column(
        Integer,
        ForeignKey("mdt_case_decisions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    stance = Column(String(40), nullable=False)
    comment = Column(Text, nullable=True)
    recorded_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class MdtActionItem(Base):
    """A tracked task produced by an MDT decision."""

    __tablename__ = "mdt_action_items"
    __table_args__ = (Index("ix_mdt_action_session_status", "session_id", "status"),)

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(
        Integer,
        ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    decision_id = Column(
        Integer,
        ForeignKey("mdt_case_decisions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    owner_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    action = Column(Text, nullable=False)
    due_date = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(40), nullable=False, default="open", index=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class MdtPlanChangeProposal(Base):
    """MDT-to-rehab-plan handoff. Proposals do not mutate active plans."""

    __tablename__ = "mdt_plan_change_proposals"
    __table_args__ = (Index("ix_mdt_plan_change_session_status", "session_id", "status"),)

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(
        Integer,
        ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    decision_id = Column(
        Integer,
        ForeignKey("mdt_case_decisions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    current_plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    proposed_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    impact_json = Column(JSON, nullable=False, default=dict)
    clinical_reason = Column(Text, nullable=False)
    status = Column(String(40), nullable=False, default="pending_approval", index=True)
    approved_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    rejected_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    resulting_plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    decided_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class MdtCaseMessage(Base):
    __tablename__ = "mdt_case_messages"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(
        Integer,
        ForeignKey("mdt_case_conferences.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sender_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    message = Column(Text, nullable=False)
    attachment_id = Column(Integer, nullable=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


class MdtCaseAuditEvent(Base):
    __tablename__ = "mdt_case_audit_events"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(
        Integer,
        ForeignKey("mdt_case_conferences.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    event_type = Column(String(80), nullable=False, index=True)
    details_json = Column(JSON, nullable=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
