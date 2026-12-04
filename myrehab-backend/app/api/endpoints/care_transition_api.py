"""Care-transition packet endpoints — v7 sections 27 and 76.

    POST /api/care-transitions                    open a draft handover
    POST /api/care-transitions/{id}/send          hand it over (freezes it)
    POST /api/care-transitions/{id}/amend         issue a corrected version
    POST /api/care-transitions/{id}/cancel        withdraw it
    POST /api/care-transitions/{id}/acknowledge   receiver confirms receipt
    GET  /api/care-transitions/{id}               read one packet
    GET  /api/care-transitions/patient/{id}       every version for a patient
    GET  /api/care-transitions/inbox/{org_id}     what a practice has waiting

TWO DIFFERENT AUTHORISATIONS, AND WHY

The sender side is guarded by `assert_patient_access`: you may only hand over a
patient you already look after.

The receiver side is NOT. A handover addressed to a GP practice is very often
the first time that practice has heard of the patient — requiring an existing
care relationship before they could read it would make the handover unopenable
by its own recipient, which is the one failure that defeats the whole feature.

So the receiving side is authorised by membership of the organisation the
packet was addressed to. That is a narrower key than it looks: it grants
exactly one packet about one patient to the practice it was deliberately sent
to, by a clinician who already holds that patient, and every read is audited.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_doctor
from app.api.deps.patient_access import assert_patient_access
from app.api.deps.tenant import get_current_clinic_id
from app.db.database import get_db
from app.models.care_transition import CareTransitionPacket
from app.services import care_transition as service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/care-transitions", tags=["Care Transitions"])


class PacketIn(BaseModel):
    patient_id: int
    transition_type: str
    section_states: dict[str, str]
    content: dict | None = None
    receiver_org_id: int | None = None
    receiver_clinic_id: int | None = None
    unresolved_conflicts: list | None = None


class AmendIn(BaseModel):
    section_states: dict[str, str]
    content: dict | None = None
    unresolved_conflicts: list | None = None


class AcknowledgeIn(BaseModel):
    note: str | None = None


class CancelIn(BaseModel):
    reason: str


def _get(db: Session, packet_id: int) -> CareTransitionPacket:
    row = db.query(CareTransitionPacket).filter(CareTransitionPacket.id == packet_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="care transition packet not found")
    return row


def _assert_sender_side(db: Session, user, packet: CareTransitionPacket, clinic_id: int) -> None:
    """Sending, amending and cancelling require holding the patient."""
    assert_patient_access(db, user, packet.patient_id, clinic_id)


def _is_author_side(db: Session, user, packet: CareTransitionPacket, clinic_id: int) -> bool:
    """Whoever may send, amend or cancel this packet: a doctor holding
    the patient — exactly the require_doctor + _assert_sender_side gate those
    routes apply."""
    if getattr(user, "role", None) != "doctor":
        return False
    try:
        _assert_sender_side(db, user, packet, clinic_id)
    except HTTPException:
        return False
    return True


def _is_released(packet: CareTransitionPacket) -> bool:
    """Whether the sender has ever handed this packet over.

    `sent_at`, not the status: a draft amended before sending becomes
    `superseded` and a draft withdrawn becomes `cancelled` without ever being
    released, while a packet sent and then superseded or cancelled was already
    in the receiver's hands.
    """
    return packet.sent_at is not None


def _may_read(db: Session, user, packet: CareTransitionPacket, clinic_id: int) -> bool:
    """Either side of the handover may read it; nobody else may.

    Checked in this order because the receiver is the party most likely NOT to
    have patient access — asking about the patient first would raise before we
    ever considered whether they are the recipient.

    Only RELEASED packets have a receiver side. A draft is "editable, not yet
    anyone else's business" (models/care_transition.py): it was served in full
    to the addressed organisation and to every patient-access holder before
    send, while the inbox hid it (request backend-o3-handover-draft-readable-
    and-territory-state, 2026-09-17). Callers answer 404 for an unreleased
    packet the author side does not hold, so its existence is not disclosed.
    """
    if not _is_released(packet):
        return _is_author_side(db, user, packet, clinic_id)
    if service.may_acknowledge(db, packet=packet, user_id=user.id):
        return True
    try:
        assert_patient_access(db, user, packet.patient_id, clinic_id)
    except HTTPException:
        return False
    return True


@router.post("", status_code=201)
def create_packet(
    body: PacketIn,
    db: Session = Depends(get_db),
    user=Depends(require_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Open a draft handover for a patient you look after."""
    assert_patient_access(db, user, body.patient_id, clinic_id)
    try:
        packet = service.create_draft(
            db,
            patient_id=body.patient_id,
            sender_clinic_id=clinic_id,
            sender_user_id=user.id,
            transition_type=body.transition_type,
            section_states=body.section_states,
            content=body.content,
            receiver_org_id=body.receiver_org_id,
            receiver_clinic_id=body.receiver_clinic_id,
            unresolved_conflicts=body.unresolved_conflicts,
        )
    except service.CareTransitionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return service.to_dict(packet)


@router.post("/{packet_id}/send")
def send_packet(
    packet_id: int,
    db: Session = Depends(get_db),
    user=Depends(require_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Hand the packet over. After this it is frozen.

    An incomplete packet is allowed through: its gaps are named in the
    response rather than silently withheld.
    """
    packet = _get(db, packet_id)
    _assert_sender_side(db, user, packet, clinic_id)
    try:
        service.send(db, packet=packet)
    except service.CareTransitionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return service.to_dict(packet)


@router.post("/{packet_id}/amend", status_code=201)
def amend_packet(
    packet_id: int,
    body: AmendIn,
    db: Session = Depends(get_db),
    user=Depends(require_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Issue a corrected version. The original stays exactly as it was sent."""
    packet = _get(db, packet_id)
    _assert_sender_side(db, user, packet, clinic_id)
    try:
        successor = service.amend(
            db,
            packet=packet,
            sender_user_id=user.id,
            section_states=body.section_states,
            content=body.content,
            unresolved_conflicts=body.unresolved_conflicts,
        )
    except service.CareTransitionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return service.to_dict(successor)


@router.post("/{packet_id}/cancel")
def cancel_packet(
    packet_id: int,
    body: CancelIn,
    db: Session = Depends(get_db),
    user=Depends(require_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Withdraw a handover that has not been acknowledged."""
    packet = _get(db, packet_id)
    _assert_sender_side(db, user, packet, clinic_id)
    try:
        service.cancel(db, packet=packet, reason=body.reason)
    except service.CareTransitionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return service.to_dict(packet)


@router.post("/{packet_id}/acknowledge")
def acknowledge_packet(
    packet_id: int,
    body: AcknowledgeIn,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
) -> dict:
    """Confirm the receiving team has this version.

    The service checks membership of the addressed organisation, so this
    deliberately does not require patient access — the recipient practice
    frequently has no prior relationship with the patient.
    """
    packet = _get(db, packet_id)
    try:
        service.acknowledge(db, packet=packet, user_id=user.id, note=body.note)
    except service.CareTransitionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    db.commit()
    logger.info("care_transition_acknowledged packet_id=%s user_id=%s", packet.id, user.id)
    return service.to_dict(packet)


@router.get("/inbox/{org_id}")
def get_inbox(
    org_id: int,
    include_acknowledged: bool = Query(False),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
) -> dict:
    """Handovers waiting for a practice. Queue only — no clinical content."""
    # Every packet in this queue is addressed to the same organisation, so
    # membership is one question, not one per row.
    if not service.is_current_org_member(db, org_id=org_id, user_id=user.id):
        raise HTTPException(
            status_code=403,
            detail="only a current member of this organisation may read its inbox",
        )
    rows = service.inbox(db, org_id=org_id, include_acknowledged=include_acknowledged)
    return {"org_id": org_id, "total": len(rows), "packets": rows}


@router.get("/patient/{patient_id}")
def list_for_patient(
    patient_id: int,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Every version of every handover for a patient, newest chain first."""
    assert_patient_access(db, user, patient_id, clinic_id)
    query = db.query(CareTransitionPacket).filter(CareTransitionPacket.patient_id == patient_id)
    # Unreleased packets belong to the author side only (see _may_read). The
    # author-side test is per patient, so one probe decides for every row.
    if getattr(user, "role", None) != "doctor":
        query = query.filter(CareTransitionPacket.sent_at.isnot(None))
    rows = query.order_by(
        CareTransitionPacket.root_id.desc(),
        CareTransitionPacket.version.desc(),
    ).all()
    return {
        "patient_id": patient_id,
        "total": len(rows),
        "packets": [service.to_dict(p, include_content=False) for p in rows],
    }


@router.get("/{packet_id}")
def get_packet(
    packet_id: int,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Read one handover in full, from either side of it."""
    packet = _get(db, packet_id)
    if not _is_released(packet) and not _is_author_side(db, user, packet, clinic_id):
        raise HTTPException(status_code=404, detail="care transition packet not found")
    if not _may_read(db, user, packet, clinic_id):
        raise HTTPException(
            status_code=403, detail="only the sender or the addressed receiver may read this"
        )
    logger.info("care_transition_read packet_id=%s user_id=%s", packet.id, user.id)
    return service.to_dict(packet)
