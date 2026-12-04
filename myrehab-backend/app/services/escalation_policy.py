"""§18.9 escalation — acknowledgement deadlines and secondary recipients.

The audit's finding: acknowledge and resolve endpoints existed, but *nothing
watched for their absence*. A tier-1 red flag delivered to a doctor who had
gone off shift stayed unacknowledged indefinitely, and no query could even
name the set of such rows. This module supplies the two decisions the sweeper
needs and deliberately keeps them out of the sweeper itself, because both are
policy that a clinician may want to argue with:

  1. HOW LONG may this specific event go unacknowledged (`ack_deadline_for`)?
  2. WHO is the next authorised recipient (`next_recipient`)?

On (1), §18.9 is explicit -- "Do not hardcode one universal acknowledgement
timeout for all conditions." So the timeout lives per event type in
ROUTING_RULES, and events that are *critical but not clinical escalations*
(a meeting is about to start; a teleconsult is due) carry no timeout at all.
Paging a second clinician because the first did not tap a calendar reminder
would be alarm fatigue manufactured by the alerting system itself, which is
what §8 and §18.6 exist to prevent.

On (2), the ladder is deliberately short and local:

    another clinician actively treating THIS patient
      -> a clinic admin of the patient's clinic
      -> nobody (the row is marked exhausted, not silently forgotten)

"Actively treating" reuses `active_assignment_filter`, the single definition
of that relationship in this codebase -- clinic + status + open episode. That
matters here more than anywhere: escalation is the one path that deliberately
shows a patient's clinical alert to a doctor who was not the intended
recipient, so the authorisation check behind it must be the strict one, not a
convenient re-derivation. A discharged assignment must never be an escalation
target.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.user import User

logger = logging.getLogger(__name__)


# The one event type the sweeper emits. Kept here rather than inline so the
# router, the surface taxonomy and the templates all name the same string.
ESCALATION_EVENT = "escalation_unacknowledged"

# How far past its deadline a row may drift before the sweeper stops trying.
# Beyond this the clinical situation has almost certainly been handled through
# another channel, and a fresh page would be noise about stale information.
MAX_ESCALATION_AGE_HOURS = 24


def ack_deadline_for(rules: dict, *, sent_at: Optional[datetime] = None) -> Optional[datetime]:
    """The absolute deadline for acknowledging an event, or None if unarmed.

    `rules` is the ROUTING_RULES entry. Only entries carrying an explicit
    `ack_timeout_minutes` are armed -- the absence of a timeout is a positive
    decision that this event does not warrant re-routing, not an oversight.
    """
    minutes = rules.get("ack_timeout_minutes")
    if not minutes:
        return None
    base = sent_at or datetime.now(timezone.utc)
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    return base + timedelta(minutes=int(minutes))


def _clinic_id_for_patient(db: Session, patient_id: int) -> Optional[int]:
    row = db.query(Patient.clinic_id).filter(Patient.id == patient_id).first()
    return row[0] if row else None


def _peer_clinician(db: Session, *, patient_id: int, exclude_user_id: int) -> Optional[int]:
    """Another doctor who actively treats this patient, or None.

    Ordered by `assigned_at` so the longest-standing co-treating clinician is
    preferred over whoever happened to be added most recently -- the doctor
    with the most context on this patient is the better second pair of eyes.
    """
    clinic_id = _clinic_id_for_patient(db, patient_id)
    if clinic_id is None:
        return None
    row = (
        db.query(DoctorPatient.doctor_id)
        .filter(
            active_assignment_filter(patient_id=patient_id, clinic_id=clinic_id),
            DoctorPatient.doctor_id != exclude_user_id,
        )
        .order_by(DoctorPatient.assigned_at.asc())
        .first()
    )
    return row[0] if row else None


def _clinic_admin(db: Session, *, patient_id: int, exclude_user_id: int) -> Optional[int]:
    """A clinic admin of the patient's clinic, or None.

    The backstop rung. An admin is not a clinician and cannot make the
    clinical decision, but they can reach one -- which is precisely the
    "another authorised recipient or pathway" §18.9 allows, and is strictly
    better than the alert dying where it was first delivered.
    """
    clinic_id = _clinic_id_for_patient(db, patient_id)
    if clinic_id is None:
        return None
    row = (
        db.query(DoctorClinicMembership.doctor_user_id)
        .join(User, User.id == DoctorClinicMembership.doctor_user_id)
        .filter(
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.status == "active",
            DoctorClinicMembership.doctor_user_id != exclude_user_id,
            User.is_active.is_(True),
            User.role == "clinic_admin",
        )
        .order_by(DoctorClinicMembership.joined_at.asc())
        .first()
    )
    return row[0] if row else None


def next_recipient(
    db: Session, *, patient_id: Optional[int], current_user_id: int
) -> Optional[int]:
    """The next authorised recipient for an unacknowledged critical alert.

    Returns None when the ladder is exhausted, which the caller must record
    rather than retry -- an escalation that can find nobody is itself a
    finding, and a sweeper that silently kept trying would hide it.
    """
    if not patient_id:
        # A critical alert with no patient (a system-level event) has no
        # care team to escalate into. Better to say so than to page an
        # arbitrary admin about a row they have no context for.
        return None

    for resolver in (_peer_clinician, _clinic_admin):
        try:
            candidate = resolver(db, patient_id=patient_id, exclude_user_id=current_user_id)
        except Exception as exc:  # never let policy lookup break the sweeper
            logger.error("[Escalation] recipient lookup %s failed: %s", resolver.__name__, exc)
            continue
        if candidate and candidate != current_user_id:
            return candidate
    return None
