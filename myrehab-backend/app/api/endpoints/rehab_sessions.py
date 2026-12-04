"""Rehabilitation session lifecycle: start, pause, resume, stop.

Milestone 5, PR 2 (backend half). `sessions.py` could only record a COMPLETED
session; a patient who paused partway had nothing to resume from. Holding that
state in the browser was the alternative and is the wrong answer for a clinical
product — if the tab dies the work vanishes with no error, while the interface
had implied it was tracked.

AUTHORIZATION IS DENY-BY-DEFAULT. Every handler resolves the caller's OWN
patient row and scopes by it; a session is never fetched by id alone. This is the
D-11 lesson: that filter ended in `return sa.true()` under a comment claiming it
handled admin, and every unlisted role silently received unrestricted access. So
here there is no role branching at all — the only way to reach a session is to be
the patient it belongs to.

STATE MACHINE lives in models/rehab_session.py and is imported, not restated, so
the API and the database CHECK constraint cannot drift.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.database import get_db
from app.domain.plan.lifecycle import PlanStatus
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.rehab_session import (
    ALLOWED_TRANSITIONS,
    SESSION_ACTIVE,
    SESSION_COMPLETED,
    SESSION_PAUSED,
    SESSION_STOPPED,
    RehabSession,
)
from app.models.user import User

router = APIRouter()

OPEN_STATES = (SESSION_ACTIVE, SESSION_PAUSED)


# ── schemas ─────────────────────────────────────────────────────────────────


class StartSessionRequest(BaseModel):
    plan_id: int = Field(gt=0)


class StopSessionRequest(BaseModel):
    # Why the patient stopped. Optional and free text — a forced reason invites
    # a meaningless default, and "it hurt" is exactly the signal worth having.
    reason: Optional[str] = Field(default=None, max_length=2000)


class SessionOut(BaseModel):
    id: int
    state: str
    plan_id: int
    started_at: datetime
    ended_at: Optional[datetime]
    paused_seconds: int
    # Wall-clock MINUS paused time. A 40-minute session with 25 minutes paused is
    # not 40 minutes of exercise, and adherence read off wall-clock would be wrong.
    active_seconds: int
    stop_reason: Optional[str]

    model_config = {"from_attributes": True}


def _out(s: RehabSession) -> SessionOut:
    return SessionOut(
        id=s.id,
        state=s.state,
        plan_id=s.plan_id,
        started_at=s.started_at,
        ended_at=s.ended_at,
        paused_seconds=int(s.paused_seconds or 0),
        active_seconds=s.active_seconds(),
        stop_reason=s.stop_reason,
    )


# ── helpers ─────────────────────────────────────────────────────────────────


def _own_patient(db: Session, user: User) -> Patient:
    """The caller's OWN patient row, or 404.

    Deliberately not parameterised by patient_id. An endpoint that accepts one
    invites a caller to pass someone else's, and then the authorization question
    becomes 'did we remember to check' rather than 'is it expressible'.
    """
    patient = db.query(Patient).filter(Patient.user_id == user.id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found")
    return patient


def _open_session(db: Session, patient: Patient) -> Optional[RehabSession]:
    return (
        db.query(RehabSession)
        .filter(RehabSession.patient_id == patient.id, RehabSession.state.in_(OPEN_STATES))
        .order_by(RehabSession.id.desc())
        .first()
    )


def _startable_plan(db: Session, patient: Patient, plan_id: int) -> RehabPlan:
    plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.id == plan_id,
            RehabPlan.patient_id == patient.id,
            RehabPlan.clinic_id == patient.clinic_id,
            RehabPlan.is_current_version.is_(True),
            RehabPlan.is_approved.is_(True),
            RehabPlan.status == PlanStatus.ACTIVE.value,
        )
        .first()
    )
    if not plan:
        # Do not disclose whether the id exists for another patient or clinic.
        raise HTTPException(status_code=404, detail="Active rehabilitation plan not found")
    return plan


def _owned_session(db: Session, patient: Patient, session_id: int) -> RehabSession:
    """Scoped by patient_id, always. A session belonging to someone else is 404,
    not 403 — telling a caller that a session exists but is not theirs discloses
    that the id is real."""
    s = (
        db.query(RehabSession)
        .filter(RehabSession.id == session_id, RehabSession.patient_id == patient.id)
        .first()
    )
    if not s:
        raise HTTPException(status_code=404, detail="Session not found")
    return s


def _require_transition(s: RehabSession, target: str) -> None:
    if s.state == target:
        # Idempotent: pausing an already-paused session is a double tap or a
        # retried request, not an error worth failing a patient's screen over.
        return
    if target not in ALLOWED_TRANSITIONS.get(s.state, frozenset()):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot go from '{s.state}' to '{target}'",
        )


# ── endpoints ───────────────────────────────────────────────────────────────


@router.get("/current", response_model=Optional[SessionOut])
def current_session(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """The caller's open session, or null.

    This is what makes resume work across a killed tab or a new device: the
    client asks the server what is in progress rather than trusting its own
    storage.
    """
    patient = _own_patient(db, current_user)
    s = _open_session(db, patient)
    return _out(s) if s else None


@router.post("/start", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
def start_session(
    body: StartSessionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    patient = _own_patient(db, current_user)

    existing = _open_session(db, patient)
    if existing:
        # Returning the OPEN session rather than 409 makes start idempotent from
        # the client's point of view: a double tap, or a reopened tab, lands the
        # patient back in the session they are already in instead of on an error.
        if existing.plan_id != body.plan_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another rehabilitation session is already open",
            )
        return _out(existing)

    plan = _startable_plan(db, patient, body.plan_id)

    s = RehabSession(
        patient_id=patient.id,
        plan_id=plan.id,
        clinic_id=getattr(patient, "clinic_id", None),
        state=SESSION_ACTIVE,
        started_at=datetime.now(timezone.utc),
    )
    db.add(s)
    try:
        db.commit()
    except IntegrityError:
        # Lost the race against a concurrent start. The partial unique index is
        # the authority; recover by returning whichever session won rather than
        # surfacing a database error to a patient.
        db.rollback()
        won = _open_session(db, patient)
        if won:
            return _out(won)
        raise
    db.refresh(s)
    return _out(s)


@router.post("/{session_id}/pause", response_model=SessionOut)
def pause_session(
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    patient = _own_patient(db, current_user)
    s = _owned_session(db, patient, session_id)
    _require_transition(s, SESSION_PAUSED)
    if s.state != SESSION_PAUSED:
        s.state = SESSION_PAUSED
        s.paused_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(s)
    return _out(s)


@router.post("/{session_id}/resume", response_model=SessionOut)
def resume_session(
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    patient = _own_patient(db, current_user)
    s = _owned_session(db, patient, session_id)
    _require_transition(s, SESSION_ACTIVE)
    if s.state != SESSION_ACTIVE:
        now = datetime.now(timezone.utc)
        if s.paused_at:
            paused_at = (
                s.paused_at if s.paused_at.tzinfo else s.paused_at.replace(tzinfo=timezone.utc)
            )
            # Accumulate, never overwrite: a session paused three times must add
            # up all three, not report only the last.
            s.paused_seconds = int(s.paused_seconds or 0) + max(
                0, int((now - paused_at).total_seconds())
            )
        s.state = SESSION_ACTIVE
        s.paused_at = None
        db.commit()
        db.refresh(s)
    return _out(s)


def _finish(db: Session, s: RehabSession, target: str, reason: Optional[str]) -> SessionOut:
    _require_transition(s, target)
    if not s.is_terminal:
        now = datetime.now(timezone.utc)
        if s.state == SESSION_PAUSED and s.paused_at:
            paused_at = (
                s.paused_at if s.paused_at.tzinfo else s.paused_at.replace(tzinfo=timezone.utc)
            )
            s.paused_seconds = int(s.paused_seconds or 0) + max(
                0, int((now - paused_at).total_seconds())
            )
            s.paused_at = None
        s.state = target
        s.ended_at = now
        if reason:
            s.stop_reason = reason
        db.commit()
        db.refresh(s)
    return _out(s)


@router.post("/{session_id}/stop", response_model=SessionOut)
def stop_session(
    session_id: int,
    body: StopSessionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Abandon a session.

    Terminal and distinct from complete: stopped means the patient gave up,
    possibly because something hurt. Recording both as 'finished' would erase the
    signal a clinician most needs to see.
    """
    patient = _own_patient(db, current_user)
    s = _owned_session(db, patient, session_id)
    return _finish(db, s, SESSION_STOPPED, body.reason)


@router.post("/{session_id}/complete", response_model=SessionOut)
def complete_session_lifecycle(
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Close a session as finished.

    Deliberately does NOT mark tasks complete — that is POST /sessions/complete,
    which owns task completion. This only closes the lifecycle record, so the two
    concerns stay separable and neither silently half-does the other's job.
    """
    patient = _own_patient(db, current_user)
    s = _owned_session(db, patient, session_id)
    return _finish(db, s, SESSION_COMPLETED, None)
