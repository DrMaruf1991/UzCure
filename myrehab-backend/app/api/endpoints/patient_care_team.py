"""The patient's "Your team" screen — one call, the whole page.

The Xabarlar tab is not a message list. It is everyone currently responsible
for this patient with the one action each of them affords: the doctor to
reply to, the video call to join, the nurse who is coming, the family member
who can see the record, and the clinic to phone.

Backing it from the existing routes meant six round trips before the first
pixel, and three of the things it renders existed NOWHERE:

  * the doctor's ONLINE chip. `GET /api/messages/conversations` tells a DOCTOR
    when their patient was last seen; nothing told the patient the reverse.
  * the doctor's specialty. `Doctor.specialty` had never been patient-facing.
  * the clinic's phone for "Call clinic". `Clinic.phone` was returned by one
    web admin route that the mobile service does not mount.

Same one-request-per-screen shape as `/api/patient/about-safety` and
`/api/dashboard/daily-plan`. The actions this screen fires deliberately stay
where they already live and are already deployed: `POST /api/messages/my/send`,
`POST /api/teleconsult/patient/sessions/{id}/join`, and
`POST /api/patient/emergency-alert`.
"""

from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_user_id_as_int, require_patient

from app.api.endpoints.messages import _last_message_preview
from app.api.endpoints.teleconsult import (
    EARLY_JOIN_BUFFER_MINUTES,
    _auto_cancel_elapsed_scheduled_sessions,
)
from app.core.clinic_time import clinic_now, clinic_today
from app.db.database import get_db
from app.models.caregiver import (
    CAREGIVER_PERMISSIONS,
    CaregiverLink,
    active_caregiver_link_filter,
    permission_map,
)
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.message import Message
from app.models.nurse_visit import NurseVisit
from app.models.patient import Patient
from app.models.teleconsultation import TeleconsultSession
from app.models.user import User
from app.models.user_session import UserSession
from app.core.encryption import safe_text
from app.services.doctor_specialty import public_specialty

router = APIRouter(prefix="/patient", tags=["Patient App"])

# How recently the doctor's session must have been stamped to read as "online".
# `get_current_user` writes UserSession.last_seen_at on every authenticated
# request, so this is real activity rather than a socket the client forgot to
# close — the same signal the doctor's conversation list already reads.
ONLINE_WITHIN_MINUTES = 5

# The next teleconsult is chosen from a bounded window rather than a single
# `.first()`, because `_auto_cancel_elapsed_scheduled_sessions` only transitions
# rows a query has already loaded: a slot nobody ever opened stays "scheduled"
# in the database long after its window closed, and taking the earliest row
# blindly would pin last month's cancelled call to the top of the screen.
_TELECONSULT_LOOKAHEAD_ROWS = 10


class TeamDoctor(BaseModel):
    doctor_id: int
    name: str
    # The stored code ("rehabilitation", "neurology"), for the client to
    # localize — never a display string, which would arrive in one language.
    # None when the doctor has not set one, so the card can omit the line
    # rather than print "unspecified" to a patient.
    specialty: Optional[str] = None
    # `Doctor.specialty_status` moves unconfirmed -> pending -> verified, and
    # only the last of those means a human checked the credential. Passed
    # through so the app never presents an unverified claim of qualification to
    # a patient as established fact. Same test the evidence feed and the CME
    # gate apply (`eb_feed.py`, `doctor_education_extra.py`).
    specialty_verified: bool = False
    relation_role: str
    is_primary: bool
    # Deliberately a boolean and not the raw timestamp. The doctor's exact
    # last-seen time would let a patient reconstruct their working hours, and
    # the screen only renders a chip.
    is_online: bool = False
    last_message: Optional[str] = None
    last_message_at: Optional[datetime] = None
    unread_count: int = 0


class TeamTeleconsult(BaseModel):
    session_id: int
    doctor_name: Optional[str] = None
    title: Optional[str] = None
    scheduled_at: datetime
    duration_minutes: int
    status: str
    # The join window, sent as data so the button enables at the same instant
    # the server would accept the call instead of at a constant the app
    # hardcoded and the server later changed.
    can_join_from: datetime
    can_join_until: datetime
    is_joinable_now: bool


class TeamNurseVisit(BaseModel):
    visit_id: int
    nurse_name: str
    visit_type: str
    # Date and free-text time kept apart exactly as NurseVisitResponse returns
    # them. `NurseVisit.scheduled_time` is a String column, so combining them
    # here would mean parsing whatever the web form wrote.
    scheduled_date: date
    scheduled_time: str
    status: str


class TeamCaregiver(BaseModel):
    link_id: int
    name: str
    relation: Optional[str] = None
    # Backs "5 of 5 things shared". Counted from `permission_map`, the same
    # eight-flag vocabulary the Family access screen edits — not from
    # CaregiverResponse, which exposes only five of them.
    permissions_granted: int
    permissions_total: int


class TeamClinic(BaseModel):
    name: str
    phone: Optional[str] = None


class CareTeamResponse(BaseModel):
    doctors: List[TeamDoctor]
    next_teleconsult: Optional[TeamTeleconsult] = None
    next_nurse_visit: Optional[TeamNurseVisit] = None
    caregivers: List[TeamCaregiver]
    clinic: TeamClinic
    emergency_numbers: List[Dict[str, str]]
    unread_total: int


def _resolve_patient(db: Session, user_id: int, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found")
    return patient


def _doctors(db: Session, patient_id: int, clinic_id: int, now: datetime) -> List[TeamDoctor]:
    rels = (
        db.query(DoctorPatient)
        .filter(active_assignment_filter(patient_id=patient_id, clinic_id=clinic_id))
        .order_by(DoctorPatient.assigned_at.desc())
        .all()
    )
    if not rels:
        return []

    rel_ids = [r.id for r in rels]
    doctor_user_ids = {r.doctor_id for r in rels}

    # Three batched lookups rather than three queries per doctor, matching the
    # N+1 fix already applied to the doctor-side conversation list.
    last_msg_subq = (
        db.query(Message.doctor_patient_id, func.max(Message.id).label("mid"))
        .filter(Message.doctor_patient_id.in_(rel_ids), Message.is_deleted.is_(False))
        .group_by(Message.doctor_patient_id)
        .subquery()
    )
    last_by_rel = {
        m.doctor_patient_id: m
        for m in db.query(Message).join(last_msg_subq, Message.id == last_msg_subq.c.mid).all()
    }

    unread_by_rel = {
        row.doctor_patient_id: int(row.cnt)
        for row in db.query(Message.doctor_patient_id, func.count(Message.id).label("cnt"))
        .filter(
            Message.doctor_patient_id.in_(rel_ids),
            Message.sender_role == "doctor",
            Message.read_at.is_(None),
            Message.is_deleted.is_(False),
        )
        .group_by(Message.doctor_patient_id)
        .all()
    }

    online_cutoff = now - timedelta(minutes=ONLINE_WITHIN_MINUTES)
    online_user_ids = {
        uid
        for (uid,) in db.query(UserSession.user_id)
        .filter(
            UserSession.user_id.in_(doctor_user_ids),
            # A session signed out a minute ago stops being stamped, so its
            # last_seen_at would keep the chip lit for the rest of the window.
            UserSession.revoked_at.is_(None),
        )
        .group_by(UserSession.user_id)
        .having(func.max(UserSession.last_seen_at) >= online_cutoff)
        .all()
    }

    # Two columns rather than the entity: loading a Doctor drags its eagerly
    # joined review history along, which this screen never renders.
    profiles = {
        user_id: (specialty, status)
        for user_id, specialty, status in db.query(
            Doctor.user_id, Doctor.specialty, Doctor.specialty_status
        ).filter(Doctor.user_id.in_(doctor_user_ids))
    }

    out: List[TeamDoctor] = []
    for rel in rels:
        specialty, specialty_status = profiles.get(rel.doctor_id, (None, None))
        last = last_by_rel.get(rel.id)
        role = rel.role or "primary"
        out.append(
            TeamDoctor(
                doctor_id=rel.doctor_id,
                name=safe_text(rel.doctor, "full_name", "Shifokor"),
                specialty=public_specialty(specialty),
                specialty_verified=specialty_status == "verified",
                relation_role=role,
                is_primary=role == "primary",
                is_online=rel.doctor_id in online_user_ids,
                last_message=_last_message_preview(last),
                last_message_at=last.created_at if last else None,
                unread_count=unread_by_rel.get(rel.id, 0),
            )
        )
    return out


def _next_teleconsult(
    db: Session, patient_id: int, clinic_id: int, now: datetime
) -> Optional[TeamTeleconsult]:
    candidates = (
        db.query(TeleconsultSession)
        .filter(
            TeleconsultSession.patient_id == patient_id,
            TeleconsultSession.clinic_id == clinic_id,
            TeleconsultSession.status.in_(("pending", "scheduled", "in_progress")),
        )
        .order_by(TeleconsultSession.scheduled_at.asc())
        .limit(_TELECONSULT_LOOKAHEAD_ROWS)
        .all()
    )
    if not candidates:
        return None

    # Reuse of the teleconsult module's own transition, so a stale row is
    # retired by whichever screen loads it first and the two endpoints can
    # never disagree about a session's status.
    _auto_cancel_elapsed_scheduled_sessions(db, candidates, now=now)

    session = next(
        (s for s in candidates if (s.status or "") in ("pending", "scheduled", "in_progress")),
        None,
    )
    if session is None:
        return None

    scheduled_at = session.scheduled_at
    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=timezone.utc)
    duration = int(session.duration_minutes or 30)
    window_start = scheduled_at - timedelta(minutes=EARLY_JOIN_BUFFER_MINUTES)
    window_end = scheduled_at + timedelta(minutes=duration)

    doctor = db.query(User).filter(User.id == session.doctor_id).first()
    return TeamTeleconsult(
        session_id=session.id,
        doctor_name=safe_text(doctor, "full_name", "Shifokor") if doctor else None,
        title=session.title,
        scheduled_at=scheduled_at,
        duration_minutes=duration,
        status=session.status,
        can_join_from=window_start,
        can_join_until=window_end,
        # "pending" is a request the doctor has not accepted: it belongs on the
        # screen so a patient who just booked sees something, but it is never
        # joinable however close the clock is.
        is_joinable_now=(session.status == "scheduled" and window_start <= now <= window_end),
    )


def _next_nurse_visit(db: Session, patient_id: int) -> Optional[TeamNurseVisit]:
    # Scoped by patient_id alone because NurseVisit has no clinic column; the
    # patient row was already resolved for the authenticated clinic, so this is
    # narrower than the role filter the nurse-visit list applies.
    visit = (
        db.query(NurseVisit)
        .filter(
            NurseVisit.patient_id == patient_id,
            NurseVisit.scheduled_date >= clinic_today(),
            NurseVisit.status.in_(("scheduled", "in_progress")),
        )
        .order_by(NurseVisit.scheduled_date, NurseVisit.scheduled_time)
        .first()
    )
    if visit is None:
        return None
    return TeamNurseVisit(
        visit_id=visit.id,
        nurse_name=safe_text(visit, "assigned_nurse", "Hamshira"),
        visit_type=visit.visit_type,
        scheduled_date=visit.scheduled_date,
        scheduled_time=visit.scheduled_time,
        status=visit.status,
    )


def _caregivers(db: Session, patient_id: int) -> List[TeamCaregiver]:
    links = (
        db.query(CaregiverLink)
        .filter(
            active_caregiver_link_filter(patient_id=patient_id),
            # An invite that was sent but never accepted shares nothing yet.
            # Listing it under "also caring for you" would tell the patient
            # someone is watching over them when nobody is.
            CaregiverLink.accepted_at.isnot(None),
        )
        .all()
    )
    total = len(CAREGIVER_PERMISSIONS)
    return [
        TeamCaregiver(
            link_id=link.id,
            name=safe_text(link, "caregiver_name", "G'amxo'r"),
            relation=getattr(link, "relation_type", None),
            permissions_granted=sum(1 for granted in permission_map(link).values() if granted),
            permissions_total=total,
        )
        for link in links
    ]


@router.get("/care-team", response_model=CareTeamResponse)
def get_care_team(
    current_user=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Everything the "Your team" screen renders, in one call."""
    patient = _resolve_patient(db, get_user_id_as_int(current_user), clinic_id)
    # One clock for the screen. The nurse-visit query already reads the
    # clinic calendar via `clinic_today`; taking the teleconsult cutoff from
    # the server's UTC wall clock instead left the two halves on different
    # clocks. Same instant either way, one source.
    now = clinic_now()

    doctors = _doctors(db, patient.id, clinic_id, now)
    clinic = db.query(Clinic).filter(Clinic.id == clinic_id).first()

    return CareTeamResponse(
        doctors=doctors,
        next_teleconsult=_next_teleconsult(db, patient.id, clinic_id, now),
        next_nurse_visit=_next_nurse_visit(db, patient.id),
        caregivers=_caregivers(db, patient.id),
        clinic=TeamClinic(
            name=safe_text(clinic, "name", "Klinika") if clinic else "Klinika",
            phone=getattr(clinic, "phone", None) if clinic else None,
        ),
        # No emergency numbers are served (owner decision 2026-10-08, "Remove
        # all"); the field stays, empty, so the client's schema is unchanged.
        emergency_numbers=[],
        # Sent so the tab badge and the doctor cards can never disagree; it is
        # the same sum the app would otherwise fetch from /messages/my/unread-count.
        unread_total=sum(d.unread_count for d in doctors),
    )
