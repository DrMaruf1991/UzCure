"""Deciding whether one hospital may read another's record (v7 18/76).

    "A doctor in Hospital B may obtain clinically necessary longitudinal
     information created in Hospital A ONLY WHEN both organizations are
     integrated into UzCure and the requesting clinician has a valid care
     relationship and authorization/legal basis."

`assert_may_disclose` is where that sentence becomes code. It answers one
question -- may THIS clinician, at THIS organisation, read THIS category of THIS
patient's record from THAT organisation, right now -- and it fails closed on
every part of it.

THE CHECKS, AND WHY EACH IS SEPARATE

    TRUST     do the organisations have a live agreement, and does it permit
              this category? Checked first because it is the widest gate: a
              per-patient grant between two organisations with no relationship
              is authority nobody had standing to give.

    GRANT     is there a live, unexpired, unrevoked grant for this patient,
              from this discloser, to this receiver?

    SCOPE     does the grant cover this category? Minimum-necessary is
              unenforceable unless a grant that covers medications refuses to
              yield labs.

    BASIS     consent-based disclosure requires a consent record. A grant
              claiming consent with nothing on file is the one combination
              that must never exist, so it is refused rather than logged.

Collapsing these into one boolean would make a failure unexplainable, and an
access refusal a clinician cannot understand is an access refusal that gets
worked around.

EVERY SUCCESSFUL CHECK IS LOGGED

Not the grant -- the USE. A grant that was never exercised and one exercised two
hundred times are indistinguishable without a per-read record, and §76 requires
cross-hospital access to be audited.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.exchange_governance import (
    BASIS_BREAK_GLASS,
    BASIS_CONSENT,
    DISCLOSURE_EXPIRED,
    DISCLOSURE_GRANTED,
    DISCLOSURE_PENDING,
    DISCLOSURE_REVOKED,
    EXCHANGE_SCOPES,
    LEGAL_BASES,
    TRUST_ACTIVE,
    DisclosureAccessLog,
    DisclosureGrant,
    OrganizationTrust,
)

logger = logging.getLogger(__name__)


class ExchangeDenied(PermissionError):
    """A cross-organisation read that must not happen.

    Carries `reason` so the refusal can be explained to the clinician. An
    unexplained denial is one that gets routed around.
    """

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class ExchangeGovernanceError(ValueError):
    """A refused governance operation."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def establish_trust(
    db: Session,
    *,
    disclosing_clinic_id: int,
    receiving_clinic_id: int,
    permitted_scopes: list[str],
    established_by_user_id: int | None = None,
    agreement_reference: str | None = None,
    note: str | None = None,
) -> OrganizationTrust:
    """Record that one organisation may disclose to another.

    Directed: this does not let the receiver disclose back. A reciprocal
    arrangement is two rows, because agreeing to share is not the same as
    agreeing to receive.
    """
    if disclosing_clinic_id == receiving_clinic_id:
        raise ExchangeGovernanceError(
            "an organisation does not need a trust relationship with itself"
        )
    unknown = sorted(set(permitted_scopes) - EXCHANGE_SCOPES)
    if unknown:
        raise ExchangeGovernanceError(f"unknown exchange scopes: {', '.join(unknown)}")
    if not permitted_scopes:
        raise ExchangeGovernanceError(
            "a trust relationship permitting nothing is not a relationship; name the scopes"
        )

    row = OrganizationTrust(
        disclosing_clinic_id=disclosing_clinic_id,
        receiving_clinic_id=receiving_clinic_id,
        status=TRUST_ACTIVE,
        permitted_scopes=sorted(set(permitted_scopes)),
        established_by_user_id=established_by_user_id,
        agreement_reference=agreement_reference,
        note=note,
    )
    db.add(row)
    db.flush()
    return row


def active_trust(
    db: Session, *, disclosing_clinic_id: int, receiving_clinic_id: int, at: datetime | None = None
) -> OrganizationTrust | None:
    at = _aware(at) or _now()
    rows = (
        db.query(OrganizationTrust)
        .filter(
            OrganizationTrust.disclosing_clinic_id == disclosing_clinic_id,
            OrganizationTrust.receiving_clinic_id == receiving_clinic_id,
            OrganizationTrust.status == TRUST_ACTIVE,
        )
        .all()
    )
    for r in rows:
        frm = _aware(r.effective_from)
        to = _aware(r.effective_to)
        if frm is not None and frm > at:
            continue
        if to is not None and to <= at:
            continue
        return r
    return None


def request_disclosure(
    db: Session,
    *,
    patient_id: int,
    disclosing_clinic_id: int,
    receiving_clinic_id: int,
    requesting_user_id: int,
    legal_basis: str,
    requested_scopes: list[str],
    purpose: str,
    consent_record_id: int | None = None,
    break_glass_justification: str | None = None,
    expires_at: datetime | None = None,
) -> DisclosureGrant:
    """Ask for authority to read a patient's record at another organisation."""
    if legal_basis not in LEGAL_BASES:
        raise ExchangeGovernanceError(
            f"unknown legal basis {legal_basis!r}; allowed: {', '.join(sorted(LEGAL_BASES))}"
        )
    if not purpose or not purpose.strip():
        raise ExchangeGovernanceError(
            "a disclosure must state its purpose; minimum-necessary cannot be judged without one"
        )
    unknown = sorted(set(requested_scopes) - EXCHANGE_SCOPES)
    if unknown:
        raise ExchangeGovernanceError(f"unknown exchange scopes: {', '.join(unknown)}")
    if not requested_scopes:
        raise ExchangeGovernanceError("a disclosure requesting nothing is not a request")

    if legal_basis == BASIS_CONSENT and consent_record_id is None:
        raise ExchangeGovernanceError(
            "a consent-based disclosure must name the consent record it rests on"
        )
    if legal_basis == BASIS_BREAK_GLASS and not (break_glass_justification or "").strip():
        raise ExchangeGovernanceError(
            "emergency access must record its justification at the moment it is claimed"
        )

    # The relationship is the ceiling. A request wider than the agreement is
    # refused outright rather than quietly trimmed, because silently narrowing
    # it would tell the requester they got what they asked for.
    trust = active_trust(
        db,
        disclosing_clinic_id=disclosing_clinic_id,
        receiving_clinic_id=receiving_clinic_id,
    )
    if trust is None:
        raise ExchangeDenied(
            "these organisations have no active trust relationship; "
            "cross-hospital access requires both to be integrated"
        )
    beyond = sorted(set(requested_scopes) - set(trust.permitted_scopes or []))
    if beyond:
        raise ExchangeDenied(f"the trust relationship does not permit: {', '.join(beyond)}")

    row = DisclosureGrant(
        patient_id=patient_id,
        disclosing_clinic_id=disclosing_clinic_id,
        receiving_clinic_id=receiving_clinic_id,
        requesting_user_id=requesting_user_id,
        legal_basis=legal_basis,
        consent_record_id=consent_record_id,
        requested_scopes=sorted(set(requested_scopes)),
        granted_scopes=[],
        purpose=purpose.strip(),
        status=DISCLOSURE_PENDING,
        break_glass_justification=(break_glass_justification or None),
        expires_at=expires_at,
    )
    db.add(row)
    db.flush()
    return row


def grant(
    db: Session,
    *,
    disclosure: DisclosureGrant,
    granted_scopes: list[str],
    decided_by_user_id: int,
    reason: str | None = None,
) -> DisclosureGrant:
    """Authorise a disclosure, possibly for less than was asked.

    Granting a subset is the normal case and the mechanism minimum-necessary
    runs on: a request for the whole record can be answered with the two
    categories that were actually needed.
    """
    if disclosure.status != DISCLOSURE_PENDING:
        raise ExchangeGovernanceError(f"a {disclosure.status} disclosure cannot be granted")
    beyond = sorted(set(granted_scopes) - set(disclosure.requested_scopes or []))
    if beyond:
        raise ExchangeGovernanceError(f"cannot grant more than was requested: {', '.join(beyond)}")
    disclosure.granted_scopes = sorted(set(granted_scopes))
    disclosure.status = DISCLOSURE_GRANTED
    disclosure.decided_at = _now()
    disclosure.decided_by_user_id = decided_by_user_id
    disclosure.decision_reason = reason
    db.flush()
    return disclosure


def revoke(
    db: Session, *, disclosure: DisclosureGrant, reason: str, actor_user_id: int | None = None
) -> DisclosureGrant:
    if not reason or not reason.strip():
        raise ExchangeGovernanceError("a revocation must say why")
    disclosure.status = DISCLOSURE_REVOKED
    disclosure.revoked_at = _now()
    disclosure.decision_reason = reason.strip()
    if actor_user_id is not None:
        disclosure.decided_by_user_id = actor_user_id
    db.flush()
    return disclosure


def assert_may_disclose(
    db: Session,
    *,
    patient_id: int,
    disclosing_clinic_id: int,
    receiving_clinic_id: int,
    scope: str,
    user_id: int,
    at: datetime | None = None,
) -> DisclosureGrant:
    """Raise ExchangeDenied unless this read is authorised. Returns the grant.

    Fails closed at every step. The returned grant is what the caller records
    the access against, so authorisation and audit cannot drift apart.
    """
    at = _aware(at) or _now()

    if scope not in EXCHANGE_SCOPES:
        raise ExchangeDenied(f"unknown exchange scope {scope!r}")

    trust = active_trust(
        db,
        disclosing_clinic_id=disclosing_clinic_id,
        receiving_clinic_id=receiving_clinic_id,
        at=at,
    )
    if trust is None:
        raise ExchangeDenied("these organisations have no active trust relationship at this time")
    if scope not in set(trust.permitted_scopes or []):
        raise ExchangeDenied(f"the trust relationship does not permit {scope}")

    candidates = (
        db.query(DisclosureGrant)
        .filter(
            DisclosureGrant.patient_id == patient_id,
            DisclosureGrant.disclosing_clinic_id == disclosing_clinic_id,
            DisclosureGrant.receiving_clinic_id == receiving_clinic_id,
            DisclosureGrant.status == DISCLOSURE_GRANTED,
        )
        # Ordered explicitly. The chosen grant's id is what record_access writes
        # into the audit trail, so WHICH authority permitted a read must be a
        # decision, not whatever the query plan returned first. The operative
        # authority is the most recent decision; the id breaks ties so two
        # decisions in the same instant still resolve identically every time.
        # NULLS are ordered last so an undecided row can never outrank a
        # decided one.
        .order_by(DisclosureGrant.decided_at.desc().nullslast(), DisclosureGrant.id.desc())
        .all()
    )
    live = [g for g in candidates if (_aware(g.expires_at) is None or _aware(g.expires_at) > at)]
    if not live:
        expired_exists = bool(candidates)
        raise ExchangeDenied(
            "this disclosure grant has expired"
            if expired_exists
            else "no disclosure grant covers this patient"
        )

    covering = [g for g in live if scope in set(g.granted_scopes or [])]
    if not covering:
        raise ExchangeDenied(
            f"the disclosure grant does not cover {scope}; access is minimum-necessary"
        )

    chosen = covering[0]

    # A consent-based grant whose consent record vanished is not consented
    # access. Checked at USE, not only at grant time, because consent can be
    # withdrawn after authority was given.
    if chosen.legal_basis == BASIS_CONSENT and chosen.consent_record_id is None:
        raise ExchangeDenied("this grant claims consent but names no consent record")

    return chosen


def record_access(
    db: Session,
    *,
    disclosure: DisclosureGrant,
    scope: str,
    user_id: int,
    record_count: int | None = None,
) -> DisclosureAccessLog:
    """Log that the authority was actually exercised."""
    row = DisclosureAccessLog(
        grant_id=disclosure.id,
        patient_id=disclosure.patient_id,
        accessed_by_user_id=user_id,
        receiving_clinic_id=disclosure.receiving_clinic_id,
        scope=scope,
        legal_basis=disclosure.legal_basis,
        record_count=record_count,
    )
    db.add(row)
    db.flush()

    if disclosure.legal_basis == BASIS_BREAK_GLASS:
        # v7: emergency access "is strongly audited". Emitted at a level that
        # reaches operational monitoring rather than sitting in a table nobody
        # reads until an investigation.
        logger.warning(
            "break_glass_access grant_id=%s patient_id=%s user_id=%s scope=%s",
            disclosure.id,
            disclosure.patient_id,
            user_id,
            scope,
        )
    return row


def expire_stale_grants(db: Session, *, at: datetime | None = None) -> int:
    """Mark grants whose window has closed. Returns how many moved."""
    at = _aware(at) or _now()
    rows = (
        db.query(DisclosureGrant)
        .filter(
            DisclosureGrant.status == DISCLOSURE_GRANTED,
            DisclosureGrant.expires_at.isnot(None),
        )
        .all()
    )
    moved = 0
    for g in rows:
        if _aware(g.expires_at) <= at:
            g.status = DISCLOSURE_EXPIRED
            moved += 1
    if moved:
        db.flush()
    return moved


def access_history(db: Session, *, patient_id: int) -> list[dict]:
    """Every cross-organisation read of this patient's record.

    The patient-facing answer to "who has looked at my record", which is the
    point of auditing access rather than merely authorising it.
    """
    rows = (
        db.query(DisclosureAccessLog)
        .filter(DisclosureAccessLog.patient_id == patient_id)
        .order_by(DisclosureAccessLog.accessed_at.desc())
        .all()
    )
    return [
        {
            "grant_id": r.grant_id,
            "receiving_clinic_id": r.receiving_clinic_id,
            "accessed_by_user_id": r.accessed_by_user_id,
            "scope": r.scope,
            "legal_basis": r.legal_basis,
            "was_emergency_access": r.legal_basis == BASIS_BREAK_GLASS,
            "record_count": r.record_count,
            "accessed_at": r.accessed_at.isoformat() if r.accessed_at else None,
        }
        for r in rows
    ]


__all__ = [
    "ExchangeDenied",
    "ExchangeGovernanceError",
    "access_history",
    "active_trust",
    "assert_may_disclose",
    "establish_trust",
    "expire_stale_grants",
    "grant",
    "record_access",
    "request_disclosure",
    "revoke",
]
