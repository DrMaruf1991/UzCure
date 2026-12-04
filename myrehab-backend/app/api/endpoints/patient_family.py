"""Family access screen ("Qamrov") — the four calls behind one screen.

WHY THIS EXISTS
---------------
`/api/caregivers` already has the patient-side CRUD, but only in `app/main.py`.
It is absent from `MOBILE_ROUTER_REGISTRATIONS`, so on `myrehab-mobile-api`
every one of those paths 404s — the same gap `patient_settings` and
`mobile_devices` were built to close.

Mounting that router here would have been the shorter diff and the wrong one.
It carries thirteen operations, of which this screen needs four; the other nine
include a doctor/nurse observations reader, a task-logging write path and a
second notification list on top of the one `patient_notifications` already
serves. And its shapes do not answer the screen: `CaregiverResponse` returns no
`created_at` (the "added 20 July" line), no derived status (the ACTIVE badge)
and exposes raw column names.

The only read the mobile service DID have was the caregiver block inside
`GET /api/patient/about-safety` — names and permission labels, no ids. It can
tell the patient who has access; it cannot let them change it.

WHAT THE SCREEN PROMISES, AND WHERE EACH PROMISE IS KEPT
---------------------------------------------------------
"You can change or remove this at any time. Kamola is told when you do."

The first half is PATCH and DELETE below. The second half was not backed by
anything: no code anywhere wrote a notification when a patient granted, changed
or withdrew access. `_notify` does, and `caregiver_alert_filter` is what makes a
REVOCATION notice reachable — it is written against the link it revokes, and
every reader filters `is_active`.

PERMISSION KEYS ARE NOT COLUMN NAMES
-------------------------------------
They come from `CAREGIVER_PERMISSIONS`, the same vocabulary
`GET /api/patient/about-safety` already reports and the caregiver's own app
consumes. One list, so the screen that GRANTS a permission and the screen that
REPORTS it cannot drift.
"""

from __future__ import annotations

import secrets
from datetime import date, datetime, timezone
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from typing_extensions import Annotated
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_user_id_as_int, require_patient
from app.core.encryption import safe_text
from app.db.database import get_db
from app.models.caregiver import (
    CAREGIVER_PERMISSIONS,
    PERMISSION_COLUMNS,
    CaregiverAlert,
    CaregiverLink,
    active_caregiver_link_filter,
    permission_map,
)
from app.models.patient import Patient
from app.models.user import User
from app.services.notification_delivery_scope import recipient_delivery_scope
from app.services.notification_templates import render, resolve_user_lang

router = APIRouter(prefix="/patient", tags=["Patient App"])

_PERMISSION_KEYS: List[str] = [label for _column, label in CAREGIVER_PERMISSIONS]


# ─── Schemas ────────────────────────────────────────────────────────────


class FamilyMember(BaseModel):
    id: int
    name: str
    relation: Optional[str] = None
    # "pending" until the invite is accepted. Derived rather than stored: the
    # screen's ACTIVE badge and `accepted_at` must never disagree.
    status: Literal["active", "pending"]
    added_at: Optional[date] = None
    permissions: Dict[str, bool]


class FamilyAccessResponse(BaseModel):
    members: List[FamilyMember]
    # Every key the server understands, so a client built against an older
    # build renders the rows it knows and ignores the rest, instead of
    # hard-coding five labels and silently dropping a sixth.
    permission_keys: List[str]


class FamilyInvite(BaseModel):
    # Stripped before length is checked, so "   " is a 422 rather than a card
    # on a privacy screen with no name on it.
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    phone: Optional[str] = Field(default=None, max_length=32)
    relation: Optional[str] = Field(default=None, max_length=50)
    permissions: Optional[Dict[str, bool]] = None


class FamilyAccessUpdate(BaseModel):
    relation: Optional[str] = Field(default=None, max_length=50)
    permissions: Optional[Dict[str, bool]] = None


class InviteCreated(BaseModel):
    member: FamilyMember
    invite_token: str
    # Relative on purpose. The absolute URL depends on which host the patient
    # is sending the link from, and this service does not know it — there is no
    # configured public web base anywhere in `app/core/config.py`. The client
    # composes it; inventing a setting to hard-code one host would be worse.
    invite_path: str


# ─── Helpers ────────────────────────────────────────────────────────────


def _resolve_patient(db: Session, user_id: int, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found")
    return patient


def _member(link: CaregiverLink) -> FamilyMember:
    created = getattr(link, "created_at", None)
    return FamilyMember(
        id=link.id,
        name=safe_text(link, "caregiver_name", "G'amxo'r"),
        relation=link.relation_type,
        status="active" if link.accepted_at else "pending",
        added_at=created.date() if created else None,
        permissions=permission_map(link),
    )


def _links(db: Session, patient_id: int) -> List[CaregiverLink]:
    return (
        db.query(CaregiverLink)
        .filter(active_caregiver_link_filter(patient_id=patient_id))
        .order_by(CaregiverLink.created_at.asc())
        .all()
    )


def _screen(db: Session, patient_id: int) -> FamilyAccessResponse:
    return FamilyAccessResponse(
        members=[_member(link) for link in _links(db, patient_id)],
        permission_keys=_PERMISSION_KEYS,
    )


def _owned_link(db: Session, patient_id: int, link_id: int) -> CaregiverLink:
    link = (
        db.query(CaregiverLink)
        .filter(active_caregiver_link_filter(patient_id=patient_id), CaregiverLink.id == link_id)
        .first()
    )
    if not link:
        raise HTTPException(status_code=404, detail="Family member not found")
    return link


def _apply_permissions(link: CaregiverLink, requested: Dict[str, bool]) -> List[str]:
    """Write the requested flags onto the link; return the labels that changed.

    An unknown key is a 422, not a shrug. Ignoring it would return 200 with the
    toggle unmoved, and the patient would come away believing they had revoked
    something — the one outcome a privacy screen must never produce.
    """
    unknown = sorted(set(requested) - set(PERMISSION_COLUMNS))
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown permission(s): {', '.join(unknown)}",
        )
    changed: List[str] = []
    for label, value in requested.items():
        column = PERMISSION_COLUMNS[label]
        if bool(getattr(link, column, False)) != bool(value):
            changed.append(label)
        setattr(link, column, bool(value))
    return changed


def _notify(db: Session, link: CaregiverLink, patient_name: str, alert_type: str) -> None:
    """Tell the family member their access changed.

    Deliberately unconditional on `can_receive_alerts`: that flag governs
    CLINICAL alerts about the patient. This row is about the relationship
    itself, and suppressing it with the very setting it announces would make
    "you are told when I change this" false in exactly the case that matters.

    Nothing is written for an invite that was never accepted — there is no
    account to tell, and the invite link itself already carries the news.
    """
    if not link.caregiver_user_id:
        return
    lang = resolve_user_lang(db, link.caregiver_user_id)
    title, body = render(f"{alert_type}_caregiver", lang, {"patient": patient_name})
    # The row is written from the PATIENT's session but it belongs to the
    # CAREGIVER, and `caregiver_alerts` is recipient-scoped under RLS: the
    # policy asks that app.user_id be the link's caregiver. Under the patient's
    # own identity the WITH CHECK could never pass, so every notice this screen
    # promised died as an unhandled 500 (staging: 8 of 8 attempts).
    #
    # `recipient_delivery_scope` is the same narrow rebinding the caregiver
    # fan-out in `notification_router` already uses. It binds the recipient for
    # this insert alone and restores the caller after; it is NOT an RLS bypass,
    # so clinic isolation still holds.
    with recipient_delivery_scope(db, link.caregiver_user_id):
        db.add(
            CaregiverAlert(
                caregiver_link_id=link.id,
                patient_id=link.patient_id,
                alert_type=alert_type,
                severity="warning" if alert_type == "access_revoked" else "info",
                title=title[:200],
                message=body,
            )
        )


def _patient_name(db: Session, patient: Patient) -> str:
    user = db.query(User).filter(User.id == patient.user_id).first()
    return safe_text(user, "full_name", "Bemor") if user else "Bemor"


# ─── Endpoints ──────────────────────────────────────────────────────────


@router.get("/family-access", response_model=FamilyAccessResponse)
def get_family_access(
    current_user=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Everyone who can currently see any part of this patient's record."""
    patient = _resolve_patient(db, get_user_id_as_int(current_user), clinic_id)
    return _screen(db, patient.id)


@router.post("/family-access", response_model=InviteCreated, status_code=201)
def invite_family_member(
    payload: FamilyInvite,
    current_user=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Backs the "+ Invite someone else" row.

    Unsent permissions fall to the column defaults rather than to "everything":
    `can_view_labs` and `can_message_doctor` start off, so an invite created
    with no `permissions` block grants the ordinary rehab view and not the
    patient's bloodwork.

    The token is returned HERE and nowhere else. It is a bearer credential —
    whoever holds it can claim the link — so it must not appear in the list
    payload, where a screenshot of the family screen would become an access
    grant.
    """
    patient = _resolve_patient(db, get_user_id_as_int(current_user), clinic_id)

    link = CaregiverLink(
        patient_id=patient.id,
        caregiver_name=payload.name,
        caregiver_phone=payload.phone,
        relation_type=payload.relation,
        invite_token=secrets.token_urlsafe(32),
        invite_sent_at=datetime.now(timezone.utc),
    )
    if payload.permissions:
        _apply_permissions(link, payload.permissions)

    db.add(link)
    db.commit()
    db.refresh(link)

    return InviteCreated(
        member=_member(link),
        invite_token=link.invite_token,
        invite_path=f"/caregiver/accept?token={link.invite_token}",
    )


@router.patch("/family-access/{link_id}", response_model=FamilyAccessResponse)
def update_family_access(
    link_id: int,
    payload: FamilyAccessUpdate,
    current_user=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """One toggle, or several. Returns the whole screen as now stored.

    Returning the full list rather than `{"status": "updated"}` follows
    `patient_settings`: the client re-renders from server truth instead of
    trusting its own optimistic guess about what it just changed.

    No notice is written when nothing actually moved, so re-sending the same
    body — a retry, a double tap — does not page the family member twice.
    """
    patient = _resolve_patient(db, get_user_id_as_int(current_user), clinic_id)
    link = _owned_link(db, patient.id, link_id)

    if payload.relation is not None:
        link.relation_type = payload.relation

    changed = _apply_permissions(link, payload.permissions or {})
    if changed:
        _notify(db, link, _patient_name(db, patient), "access_changed")

    db.add(link)
    db.commit()
    return _screen(db, patient.id)


@router.delete("/family-access/{link_id}", response_model=FamilyAccessResponse)
def remove_family_access(
    link_id: int,
    current_user=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Backs the "Remove Kamola's access" button.

    Soft delete, matching the web path: `is_active = False` revokes every read
    immediately (`active_caregiver_link_filter` is the single definition of
    "currently has access"), while the row survives so the alerts already
    delivered keep their provenance and the notice below has something to hang
    on.
    """
    patient = _resolve_patient(db, get_user_id_as_int(current_user), clinic_id)
    link = _owned_link(db, patient.id, link_id)

    link.is_active = False
    _notify(db, link, _patient_name(db, patient), "access_revoked")
    db.add(link)
    db.commit()
    return _screen(db, patient.id)
