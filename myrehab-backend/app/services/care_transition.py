"""Building, sending and acknowledging care-transition packets (v7 27, 76).

The rules that shape this module, and what goes wrong without each:

    EVERY SECTION DECLARES A STATE
        Otherwise a section nobody filled in renders as blank, and blank reads
        as "nothing to report". `build_section_states` refuses a declaration
        that omits a key, so forgetting becomes an explicit UNKNOWN.

    A SENT PACKET IS FROZEN
        The receiver may already have acted on it. Editing it in place would
        leave no way to establish what they actually saw. Corrections become a
        new version.

    ACKNOWLEDGEMENT IS PER VERSION
        Acknowledging version 1 says nothing about version 2. Carrying an
        acknowledgement forward would let an amended handover appear confirmed
        by someone who never saw the amendment.

    ONLY THE RECEIVER MAY ACKNOWLEDGE
        v7: "handover reaches and is acknowledged by the correct GP/patronage
        team". An acknowledgement from anyone else is worse than none, because
        it closes the loop falsely.

    CONFLICTS TRAVEL
        Unreconciled clinical disagreements are carried, not resolved. v7
        forbids silently choosing between conflicting facts.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.care_transition import (
    SAFETY_CRITICAL_SECTIONS,
    SECTION_KEYS,
    SECTION_PRESENT,
    SECTION_STATES,
    SECTION_UNKNOWN,
    STATUS_ACKNOWLEDGED,
    STATUS_CANCELLED,
    STATUS_DRAFT,
    STATUS_SENT,
    STATUS_SUPERSEDED,
    TRANSITION_TYPES,
    CareTransitionPacket,
)
from app.models.territory import CareOrganizationMember

logger = logging.getLogger(__name__)


class CareTransitionError(ValueError):
    """A refused packet operation."""


def build_section_states(declared: dict[str, str]) -> dict[str, str]:
    """Normalise a section declaration, refusing anything ambiguous.

    Every key in SECTION_KEYS must be declared. This is the load-bearing check
    of the whole module: a section that can be left out is a section that will
    be left out, and its blankness will be read as "none".

    Unknown keys are refused too — a typo like `red_flag` would otherwise
    silently leave the real `red_flags` undeclared.
    """
    if not isinstance(declared, dict):
        raise CareTransitionError("section states must be a mapping")

    missing = [k for k in SECTION_KEYS if k not in declared]
    if missing:
        raise CareTransitionError(
            "every section must declare a state so a gap cannot read as "
            f"'nothing to report'; undeclared: {', '.join(missing)}"
        )

    unexpected = sorted(set(declared) - set(SECTION_KEYS))
    if unexpected:
        raise CareTransitionError(f"unknown section keys: {', '.join(unexpected)}")

    bad = sorted(k for k, v in declared.items() if v not in SECTION_STATES)
    if bad:
        raise CareTransitionError(
            f"invalid state for: {', '.join(bad)}; allowed: {', '.join(sorted(SECTION_STATES))}"
        )

    return {k: declared[k] for k in SECTION_KEYS}


def completeness(packet: CareTransitionPacket) -> dict:
    """What this packet does and does not know, stated plainly.

    `is_complete` is false whenever anything is UNKNOWN. It is NOT softened by
    how many sections are fine — a handover missing the patient's restrictions
    is not 90% complete in any sense the receiver cares about.
    """
    states = packet.section_states or {}
    unknown = sorted(k for k in SECTION_KEYS if states.get(k, SECTION_UNKNOWN) == SECTION_UNKNOWN)
    critical_unknown = sorted(set(unknown) & SAFETY_CRITICAL_SECTIONS)
    return {
        "is_complete": not unknown,
        "unknown_sections": unknown,
        # Called out separately because these are the gaps that can cause harm
        # if the receiver assumes normality.
        "safety_critical_unknown": critical_unknown,
        "has_safety_critical_gap": bool(critical_unknown),
        "declared_sections": len(SECTION_KEYS) - len(unknown),
        "total_sections": len(SECTION_KEYS),
    }


def create_draft(
    db: Session,
    *,
    patient_id: int,
    sender_clinic_id: int,
    sender_user_id: int,
    transition_type: str,
    section_states: dict[str, str],
    content: dict | None = None,
    receiver_org_id: int | None = None,
    receiver_clinic_id: int | None = None,
    unresolved_conflicts: list | None = None,
) -> CareTransitionPacket:
    """Start version 1 of a handover."""
    if transition_type not in TRANSITION_TYPES:
        raise CareTransitionError(
            f"unknown transition type {transition_type!r}; "
            f"allowed: {', '.join(sorted(TRANSITION_TYPES))}"
        )
    if receiver_org_id is None and receiver_clinic_id is None:
        raise CareTransitionError(
            "a handover needs a receiver: no destination means it reaches nobody"
        )

    states = build_section_states(section_states)
    body = _content_for_states(content or {}, states)

    packet = CareTransitionPacket(
        patient_id=patient_id,
        sender_clinic_id=sender_clinic_id,
        sender_user_id=sender_user_id,
        receiver_org_id=receiver_org_id,
        receiver_clinic_id=receiver_clinic_id,
        transition_type=transition_type,
        version=1,
        status=STATUS_DRAFT,
        content=json.dumps(body, ensure_ascii=False) if body else None,
        section_states=states,
        unresolved_conflicts=unresolved_conflicts or [],
    )
    db.add(packet)
    db.flush()
    # Version 1 roots its own chain, so a packet always has a chain identity
    # even if it is never amended.
    packet.root_id = packet.id
    db.flush()
    return packet


def _content_for_states(content: dict, states: dict[str, str]) -> dict:
    """Keep only the sections declared PRESENT, and require they have content.

    A section declared PRESENT with nothing in it is the exact ambiguity this
    module exists to remove: it would render as blank and read as "none",
    while the declaration claims data is there.
    """
    body = {}
    for key, state in states.items():
        value = content.get(key)
        if state == SECTION_PRESENT:
            if value is None or (isinstance(value, (str, list, dict)) and len(value) == 0):
                raise CareTransitionError(
                    f"section {key!r} is declared present but carries no content; "
                    "declare it none_confirmed or unknown instead"
                )
            body[key] = value
        elif value:
            raise CareTransitionError(
                f"section {key!r} carries content but is declared {state!r}; "
                "the declaration and the body disagree"
            )
    return body


def send(db: Session, *, packet: CareTransitionPacket) -> CareTransitionPacket:
    """Hand the packet over. After this it is frozen.

    Incomplete packets CAN be sent — a patient may transfer before everything
    is known, and withholding the handover would be worse than sending one
    whose gaps are named. The gaps travel with it; see `completeness`.
    """
    if packet.status != STATUS_DRAFT:
        raise CareTransitionError(f"only a draft can be sent; this packet is {packet.status}")

    gaps = completeness(packet)
    packet.status = STATUS_SENT
    packet.sent_at = datetime.now(timezone.utc)
    db.flush()

    if gaps["has_safety_critical_gap"]:
        logger.warning(
            "care_transition_sent_with_safety_gap packet_id=%s patient_id=%s unknown=%s",
            packet.id,
            packet.patient_id,
            ",".join(gaps["safety_critical_unknown"]),
        )
    return packet


def is_current_org_member(db: Session, *, org_id: int, user_id: int) -> bool:
    """Whether this user speaks for this organisation right now.

    Currency is three conditions, not one. A row exists for people who have
    left (effective_to in the past) and for people stood down (is_active
    false); treating either as a member would let someone with no present
    responsibility for the patient close the loop on their handover.
    """
    now = datetime.now(timezone.utc)
    return (
        db.query(CareOrganizationMember.id)
        .filter(
            CareOrganizationMember.organization_id == org_id,
            CareOrganizationMember.user_id == user_id,
            CareOrganizationMember.is_active.is_(True),
            CareOrganizationMember.effective_from <= now,
            or_(
                CareOrganizationMember.effective_to.is_(None),
                CareOrganizationMember.effective_to > now,
            ),
        )
        .first()
        is not None
    )


def may_acknowledge(db: Session, *, packet: CareTransitionPacket, user_id: int) -> bool:
    """Whether this user speaks for the organisation the packet was sent to.

    v7: the handover must be acknowledged by the CORRECT team. A confirmation
    from anyone else closes the loop falsely — worse than no acknowledgement,
    because the sender stops chasing it.
    """
    if packet.receiver_org_id is not None and is_current_org_member(
        db, org_id=packet.receiver_org_id, user_id=user_id
    ):
        return True

    if packet.receiver_clinic_id is not None:
        from app.models.doctor_clinic_membership import DoctorClinicMembership

        membership = (
            db.query(DoctorClinicMembership)
            .filter(
                DoctorClinicMembership.clinic_id == packet.receiver_clinic_id,
                DoctorClinicMembership.doctor_user_id == user_id,
                # Same test as the canonical clinic check in deps/tenant.py:
                # invited, suspended and left are all NOT a current member.
                DoctorClinicMembership.status == "active",
                DoctorClinicMembership.left_at.is_(None),
            )
            .first()
        )
        if membership is not None:
            return True

    return False


def acknowledge(
    db: Session, *, packet: CareTransitionPacket, user_id: int, note: str | None = None
) -> CareTransitionPacket:
    """Record that the receiving team has this version."""
    if packet.status == STATUS_ACKNOWLEDGED:
        raise CareTransitionError("this version is already acknowledged")
    if packet.status != STATUS_SENT:
        raise CareTransitionError(
            f"only a sent packet can be acknowledged; this packet is {packet.status}"
        )
    if not may_acknowledge(db, packet=packet, user_id=user_id):
        raise CareTransitionError(
            "only a current member of the receiving organisation may acknowledge this handover"
        )

    packet.status = STATUS_ACKNOWLEDGED
    packet.acknowledged_at = datetime.now(timezone.utc)
    packet.acknowledged_by_user_id = user_id
    packet.acknowledgement_note = note
    db.flush()
    return packet


def amend(
    db: Session,
    *,
    packet: CareTransitionPacket,
    sender_user_id: int,
    section_states: dict[str, str],
    content: dict | None = None,
    unresolved_conflicts: list | None = None,
) -> CareTransitionPacket:
    """Issue a corrected version, leaving the original exactly as it was sent.

    The new version starts as a draft and carries NO acknowledgement. Someone
    confirming version 1 confirmed what version 1 said; an amendment they have
    not seen cannot inherit that confirmation.
    """
    if packet.status in (STATUS_CANCELLED, STATUS_SUPERSEDED):
        raise CareTransitionError(f"a {packet.status} packet cannot be amended")

    states = build_section_states(section_states)
    body = _content_for_states(content or {}, states)

    successor = CareTransitionPacket(
        patient_id=packet.patient_id,
        sender_clinic_id=packet.sender_clinic_id,
        sender_user_id=sender_user_id,
        receiver_org_id=packet.receiver_org_id,
        receiver_clinic_id=packet.receiver_clinic_id,
        transition_type=packet.transition_type,
        root_id=packet.root_id or packet.id,
        version=packet.version + 1,
        supersedes_id=packet.id,
        status=STATUS_DRAFT,
        content=json.dumps(body, ensure_ascii=False) if body else None,
        section_states=states,
        unresolved_conflicts=(
            unresolved_conflicts
            if unresolved_conflicts is not None
            else list(packet.unresolved_conflicts or [])
        ),
    )
    db.add(successor)
    db.flush()

    # The original keeps its acknowledgement and its content untouched. It
    # becomes superseded, which is a statement about what is current, not a
    # retraction of what the receiver was told.
    packet.status = STATUS_SUPERSEDED
    db.flush()
    return successor


def cancel(db: Session, *, packet: CareTransitionPacket, reason: str) -> CareTransitionPacket:
    """Withdraw a handover that should not have gone out."""
    if not reason or not reason.strip():
        raise CareTransitionError("a cancellation must say why")
    if packet.status == STATUS_ACKNOWLEDGED:
        raise CareTransitionError(
            "an acknowledged handover cannot be cancelled: the receiver has already acted on it. "
            "Amend it instead, so what they saw stays on record."
        )
    if packet.status in (STATUS_CANCELLED, STATUS_SUPERSEDED):
        raise CareTransitionError(f"this packet is already {packet.status}")

    packet.status = STATUS_CANCELLED
    packet.cancelled_at = datetime.now(timezone.utc)
    packet.cancellation_reason = reason.strip()
    db.flush()
    return packet


def read_content(packet: CareTransitionPacket) -> dict:
    """The clinical body as a mapping, empty if nothing was included."""
    if not packet.content:
        return {}
    try:
        return json.loads(packet.content)
    except (TypeError, ValueError):
        logger.exception("care_transition_content_unreadable packet_id=%s", packet.id)
        return {}


def to_dict(packet: CareTransitionPacket, *, include_content: bool = True) -> dict:
    """The packet as the receiver sees it, gaps included."""
    out = {
        "id": packet.id,
        "patient_id": packet.patient_id,
        "transition_type": packet.transition_type,
        "status": packet.status,
        "version": packet.version,
        "root_id": packet.root_id,
        "supersedes_id": packet.supersedes_id,
        "sender_clinic_id": packet.sender_clinic_id,
        "sender_user_id": packet.sender_user_id,
        "receiver_org_id": packet.receiver_org_id,
        "receiver_clinic_id": packet.receiver_clinic_id,
        "created_at": packet.created_at.isoformat() if packet.created_at else None,
        "sent_at": packet.sent_at.isoformat() if packet.sent_at else None,
        "acknowledged_at": (packet.acknowledged_at.isoformat() if packet.acknowledged_at else None),
        "acknowledged_by_user_id": packet.acknowledged_by_user_id,
        "section_states": packet.section_states or {},
        "unresolved_conflicts": packet.unresolved_conflicts or [],
        # Always present, never optional: a caller that forgets to ask about
        # completeness would otherwise render a packet as though it were whole.
        "completeness": completeness(packet),
    }
    if include_content:
        out["content"] = read_content(packet)
    return out


def inbox(db: Session, *, org_id: int, include_acknowledged: bool = False) -> list[dict]:
    """Handovers waiting for a receiving organisation to pick up."""
    statuses = [STATUS_SENT] + ([STATUS_ACKNOWLEDGED] if include_acknowledged else [])
    rows = (
        db.query(CareTransitionPacket)
        .filter(
            CareTransitionPacket.receiver_org_id == org_id,
            CareTransitionPacket.status.in_(statuses),
        )
        .order_by(CareTransitionPacket.sent_at.asc())
        .all()
    )
    return [to_dict(p, include_content=False) for p in rows]
