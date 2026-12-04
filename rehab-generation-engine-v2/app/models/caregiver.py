"""
Caregiver Access Model
======================
Allow family members to monitor and support patient rehab.
Created: v0.5.3
"""

import sqlalchemy as sa
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Boolean, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.database import Base
from app.core.encryption import EncryptedString


class CaregiverLink(Base):
    """Link caregivers to patients."""

    __tablename__ = "caregiver_links"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    caregiver_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )  # If registered

    # Caregiver identity PHI (encrypted) — used when caregiver is unregistered.
    # Once they accept the invite, caregiver_user_id is set and identity is sourced from users.
    caregiver_name = Column(EncryptedString(512), nullable=False)
    caregiver_phone = Column(EncryptedString(512), nullable=True)
    relation_type = Column(String(50), nullable=True)  # spouse, child, parent, friend, etc.

    # Access level
    can_view_progress = Column(Boolean, default=True)
    can_view_exercises = Column(Boolean, default=True)
    can_view_pain_reports = Column(Boolean, default=True)
    can_receive_alerts = Column(Boolean, default=True)
    can_message_doctor = Column(Boolean, default=False)
    can_log_exercises = Column(Boolean, default=True, nullable=False)
    can_view_observations = Column(Boolean, default=True, nullable=False)
    # Defaults FALSE, alone among these flags — see migration v1104. The others
    # describe access caregivers already had; this one grants bloodwork nobody
    # had, so it starts off and the patient turns it on.
    can_view_labs = Column(Boolean, default=False, nullable=False)

    # Invite
    invite_token = Column(String(64), unique=True, nullable=True)
    invite_sent_at = Column(DateTime(timezone=True), nullable=True)
    accepted_at = Column(DateTime(timezone=True), nullable=True)

    # Status
    is_active = Column(Boolean, default=True)

    # Relationships
    patient = relationship("Patient", foreign_keys=[patient_id], lazy="joined")
    caregiver_user = relationship("User", foreign_keys=[caregiver_user_id], lazy="select")

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CaregiverAlert(Base):
    """Alerts sent to caregivers."""

    __tablename__ = "caregiver_alerts"

    id = Column(Integer, primary_key=True, index=True)
    caregiver_link_id = Column(
        Integer, ForeignKey("caregiver_links.id", ondelete="CASCADE"), nullable=False, index=True
    )
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)

    # Alert type
    alert_type = Column(
        String(50), nullable=False
    )  # missed_exercises, high_pain, no_activity, red_flag
    severity = Column(String(20), default="info")  # info, warning, urgent

    # Content
    title = Column(String(200), nullable=False)
    message = Column(Text, nullable=False)

    # Delivery
    sent_via = Column(String(20), nullable=True)  # sms, push, telegram
    sent_at = Column(DateTime(timezone=True), nullable=True)
    read_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())


# The patient-visible name of each access flag. ONE definition, because three
# screens now render these: "About & safety" (read-only list), "Family access"
# (the toggles) and the caregiver's own app (what it may ask for). It was
# private to `about_safety.py`; a second copy would let the screen that GRANTS
# a permission and the screen that REPORTS it drift apart, and the patient
# would have no way to tell which one was lying.
#
# Sending the raw column names would leak schema; a blanket "has access" would
# hide the distinction the screen promises the patient controls.
CAREGIVER_PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("can_view_progress", "progress"),
    ("can_view_exercises", "exercises"),
    ("can_view_pain_reports", "pain_reports"),
    ("can_view_observations", "observations"),
    ("can_receive_alerts", "alerts"),
    ("can_log_exercises", "log_exercises"),
    ("can_message_doctor", "message_doctor"),
    ("can_view_labs", "labs"),
)

PERMISSION_COLUMNS: dict[str, str] = {label: column for column, label in CAREGIVER_PERMISSIONS}


def permission_map(link) -> dict[str, bool]:
    """The link's flags as the patient-visible `{label: bool}` object.

    `getattr(..., False)` rather than a direct read: a link loaded from a
    database that has not run v1104 yet has no `can_view_labs`, and a settings
    screen that 500s is worse than one that reports the flag as off.
    """
    return {label: bool(getattr(link, column, False)) for column, label in CAREGIVER_PERMISSIONS}


def active_caregiver_link_filter(*, caregiver_user_id=None, patient_id=None):
    """The ONE definition of "this caregiver currently has access".

    A revoked link must remove access immediately — that is the whole point of
    `is_active`. Defined once because the conditions were hand-written at 14
    call sites and one of them drifted: `GET /my/alerts` filters
    `is_active == True` while `POST /my/alerts/{id}/read` did not, so a revoked
    caregiver could not LIST alerts but could still mark one read.

    That is the same asymmetry found in the doctor-assignment code on
    2026-07-27, where a read path and its write path disagreed about the same
    relationship. Both keys are optional so one predicate serves a caregiver's
    own scope and a patient's caregiver list.
    """
    clauses = [CaregiverLink.is_active.is_(True)]
    if caregiver_user_id is not None:
        clauses.append(CaregiverLink.caregiver_user_id == caregiver_user_id)
    if patient_id is not None:
        clauses.append(CaregiverLink.patient_id == patient_id)
    return sa.and_(*clauses)


def granted_caregiver_link_filter(*, caregiver_user_id=None, patient_id=None):
    """The ONE definition of "this caregiver may read or act for this patient now".

    A live link (`active_caregiver_link_filter`) that has also been ACCEPTED by
    the account it is bound to. `active_caregiver_link_filter` alone describes
    the patient's family list, which rightly includes invitations still pending.

    Authorization used to be the live link alone. The patient's Family access
    screen derives "pending" from `accepted_at`, and the Care team and About &
    safety screens state that "an invite that was sent but never accepted grants
    nothing yet" — while a link bound to an account without acceptance (the
    seeder's shape, or any path that sets `caregiver_user_id` without accepting)
    read the patient's progress, tasks, observations, visits and alerts. The
    patient was told access had not been granted while it was being used
    (request backend-o1-caregiver-pending-but-authorized, 2026-09-17).
    """
    return sa.and_(
        active_caregiver_link_filter(caregiver_user_id=caregiver_user_id, patient_id=patient_id),
        CaregiverLink.caregiver_user_id.isnot(None),
        CaregiverLink.accepted_at.isnot(None),
    )


# Rows written when the PATIENT changes or withdraws a family member's access,
# as opposed to every other alert_type, which reports something about the
# patient's health.
ACCESS_NOTICE_TYPES = ("access_changed", "access_revoked")


def caregiver_alert_filter(db, caregiver_user_id: int, *, require_alerts_flag: bool):
    """The ONE definition of "this caregiver may read this alert row".

    Clinical alerts follow the link: active, and (for the callers that already
    required it) `can_receive_alerts`. Access notices deliberately do NOT.

    A revocation notice is written against the link it revokes, and every
    reader filters `is_active` — so the message telling someone their access
    was withdrawn would be attached to the one link guaranteed to be filtered
    out, and reach nobody. The same holds for a patient switching alerts off:
    the notice saying so would be suppressed by the setting it announces.

    "Kamola is told when you do" is a promise printed on the patient's Family
    access screen, so the notice has to outlive what it is about.
    """
    rows = (
        db.query(
            CaregiverLink.id,
            CaregiverLink.is_active,
            CaregiverLink.accepted_at,
            CaregiverLink.can_receive_alerts,
        )
        .filter(CaregiverLink.caregiver_user_id == caregiver_user_id)
        .all()
    )
    # Clinical alerts need the same grant as every other read: an active AND
    # accepted link (see granted_caregiver_link_filter).
    clinical = [
        r.id
        for r in rows
        if r.is_active
        and r.accepted_at is not None
        and (r.can_receive_alerts or not require_alerts_flag)
    ]
    return sa.or_(
        CaregiverAlert.caregiver_link_id.in_(clinical),
        sa.and_(
            CaregiverAlert.caregiver_link_id.in_([r.id for r in rows]),
            CaregiverAlert.alert_type.in_(ACCESS_NOTICE_TYPES),
        ),
    )
