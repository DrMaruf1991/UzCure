"""Cross-hospital exchange endpoints — v7 sections 18 and 76.

    POST /api/exchange/trust                        establish a relationship (admin)
    GET  /api/exchange/trust                        what relationships exist (admin)
    POST /api/exchange/disclosures                  request access to a record
    POST /api/exchange/disclosures/{id}/grant       authorise it (discloser)
    POST /api/exchange/disclosures/{id}/revoke      withdraw it
    GET  /api/exchange/disclosures/patient/{id}     grants touching a patient
    GET  /api/exchange/access-log/patient/{id}      who has actually looked

WHO MAY DO WHAT

Establishing trust is a platform/organisational act, not a clinical one, so it
is admin-only. Requesting a disclosure is clinical -- the doctor who needs the
record asks for it. Granting is the DISCLOSING side's decision: the organisation
holding the record decides what leaves it, which is the whole point of the
grant being separate from the request.

WHY THE ACCESS LOG IS READABLE BY THE PATIENT'S OWN CLINICIANS

"Who has looked at my record" is the question auditing exists to answer. A log
only its writers can read is a log that satisfies a requirement without
serving anyone.

WHAT IS NOT HERE

There is no endpoint that returns another hospital's clinical data. That read
goes through `cross_clinic_read.origin_clinic_read()`, the existing RLS-safe
primitive, and callers must first pass `assert_may_disclose` and then
`record_access`. Putting a "fetch the record" route here would create a second
path to the same data with its own chance of forgetting one of those steps.
"""

from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_admin, require_roles
from app.api.deps.patient_access import assert_patient_access
from app.api.deps.tenant import get_current_clinic_id
from app.db.database import get_db
from app.models.exchange_governance import (
    EXCHANGE_SCOPES,
    DisclosureGrant,
    OrganizationTrust,
)
from app.db.cross_clinic_read import origin_clinic_read
from app.services.disclosure_read import UnsupportedScope, read_scope
from app.services import exchange_governance as service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/exchange", tags=["Cross-Hospital Exchange"])

_CLINICAL = ["doctor", "nurse", "clinic_admin", "admin"]


class TrustIn(BaseModel):
    disclosing_clinic_id: int
    receiving_clinic_id: int
    permitted_scopes: list[str]
    agreement_reference: str | None = None
    note: str | None = None


class DisclosureIn(BaseModel):
    patient_id: int
    disclosing_clinic_id: int
    legal_basis: str
    requested_scopes: list[str]
    purpose: str
    consent_record_id: int | None = None
    break_glass_justification: str | None = None
    expires_at: datetime | None = None


class GrantIn(BaseModel):
    granted_scopes: list[str]
    reason: str | None = None


class RevokeIn(BaseModel):
    reason: str


def _grant_dict(g: DisclosureGrant) -> dict:
    return {
        "id": g.id,
        "patient_id": g.patient_id,
        "disclosing_clinic_id": g.disclosing_clinic_id,
        "receiving_clinic_id": g.receiving_clinic_id,
        "legal_basis": g.legal_basis,
        "requested_scopes": list(g.requested_scopes or []),
        "granted_scopes": list(g.granted_scopes or []),
        "status": g.status,
        "purpose": g.purpose,
        "was_emergency_request": bool(g.break_glass_justification),
        "expires_at": g.expires_at.isoformat() if g.expires_at else None,
        "created_at": g.created_at.isoformat() if g.created_at else None,
        "decided_at": g.decided_at.isoformat() if g.decided_at else None,
    }


@router.get("/scopes")
def list_scopes(_user=Depends(get_current_user)) -> dict:
    """The categories a disclosure can name. Minimum-necessary needs a vocabulary."""
    return {"scopes": sorted(EXCHANGE_SCOPES)}


@router.post("/trust", status_code=201)
def establish_trust(
    body: TrustIn,
    db: Session = Depends(get_db),
    admin=Depends(require_admin()),
) -> dict:
    """Record that one organisation may disclose to another.

    Directed. A reciprocal arrangement is two calls, because agreeing to
    disclose is not agreeing to receive.
    """
    try:
        row = service.establish_trust(
            db,
            disclosing_clinic_id=body.disclosing_clinic_id,
            receiving_clinic_id=body.receiving_clinic_id,
            permitted_scopes=body.permitted_scopes,
            established_by_user_id=admin.id,
            agreement_reference=body.agreement_reference,
            note=body.note,
        )
    except service.ExchangeGovernanceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {
        "id": row.id,
        "disclosing_clinic_id": row.disclosing_clinic_id,
        "receiving_clinic_id": row.receiving_clinic_id,
        "status": row.status,
        "permitted_scopes": list(row.permitted_scopes or []),
    }


@router.get("/trust")
def list_trust(
    db: Session = Depends(get_db),
    _admin=Depends(require_admin()),
) -> dict:
    rows = db.query(OrganizationTrust).order_by(OrganizationTrust.id.asc()).all()
    return {
        "total": len(rows),
        "relationships": [
            {
                "id": r.id,
                "disclosing_clinic_id": r.disclosing_clinic_id,
                "receiving_clinic_id": r.receiving_clinic_id,
                "status": r.status,
                "permitted_scopes": list(r.permitted_scopes or []),
                "agreement_reference": r.agreement_reference,
                "effective_from": r.effective_from.isoformat() if r.effective_from else None,
                "effective_to": r.effective_to.isoformat() if r.effective_to else None,
            }
            for r in rows
        ],
    }


@router.post("/disclosures", status_code=201)
def request_disclosure(
    body: DisclosureIn,
    db: Session = Depends(get_db),
    user=Depends(require_roles(_CLINICAL)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Ask another organisation for a patient's record.

    The requester's own clinic is the receiving side, taken from the session
    rather than the body: a caller must not be able to request a disclosure
    addressed to somebody else.
    """
    try:
        row = service.request_disclosure(
            db,
            patient_id=body.patient_id,
            disclosing_clinic_id=body.disclosing_clinic_id,
            receiving_clinic_id=clinic_id,
            requesting_user_id=user.id,
            legal_basis=body.legal_basis,
            requested_scopes=body.requested_scopes,
            purpose=body.purpose,
            consent_record_id=body.consent_record_id,
            break_glass_justification=body.break_glass_justification,
            expires_at=body.expires_at,
        )
    except service.ExchangeDenied as exc:
        raise HTTPException(status_code=403, detail=exc.reason) from exc
    except service.ExchangeGovernanceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return _grant_dict(row)


def _get_grant(db: Session, grant_id: int) -> DisclosureGrant:
    row = db.query(DisclosureGrant).filter(DisclosureGrant.id == grant_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="disclosure not found")
    return row


@router.post("/disclosures/{grant_id}/grant")
def grant_disclosure(
    grant_id: int,
    body: GrantIn,
    db: Session = Depends(get_db),
    user=Depends(require_roles(_CLINICAL)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Authorise a disclosure, possibly for less than was asked.

    Only the DISCLOSING organisation may grant. The side holding the record
    decides what leaves it; letting the requester approve their own request
    would make the grant a formality.
    """
    row = _get_grant(db, grant_id)
    if row.disclosing_clinic_id != clinic_id:
        raise HTTPException(
            status_code=403,
            detail="only the disclosing organisation may authorise this disclosure",
        )
    try:
        service.grant(
            db,
            disclosure=row,
            granted_scopes=body.granted_scopes,
            decided_by_user_id=user.id,
            reason=body.reason,
        )
    except service.ExchangeGovernanceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    logger.info(
        "disclosure_granted grant_id=%s patient_id=%s to_clinic=%s scopes=%s by=%s",
        row.id,
        row.patient_id,
        row.receiving_clinic_id,
        ",".join(row.granted_scopes or []),
        user.id,
    )
    return _grant_dict(row)


@router.post("/disclosures/{grant_id}/revoke")
def revoke_disclosure(
    grant_id: int,
    body: RevokeIn,
    db: Session = Depends(get_db),
    user=Depends(require_roles(_CLINICAL)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Withdraw a disclosure. Either side may; consent can be withdrawn too."""
    row = _get_grant(db, grant_id)
    if clinic_id not in (row.disclosing_clinic_id, row.receiving_clinic_id):
        raise HTTPException(status_code=403, detail="only a party to this disclosure may revoke it")
    try:
        service.revoke(db, disclosure=row, reason=body.reason, actor_user_id=user.id)
    except service.ExchangeGovernanceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return _grant_dict(row)


@router.get("/disclosures/patient/{patient_id}")
def list_patient_disclosures(
    patient_id: int,
    db: Session = Depends(get_db),
    user=Depends(require_roles(_CLINICAL)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Every disclosure touching this patient, from either side."""
    assert_patient_access(db, user, patient_id, clinic_id)
    rows = (
        db.query(DisclosureGrant)
        .filter(DisclosureGrant.patient_id == patient_id)
        .order_by(DisclosureGrant.created_at.desc())
        .all()
    )
    visible = [r for r in rows if clinic_id in (r.disclosing_clinic_id, r.receiving_clinic_id)]
    return {
        "patient_id": patient_id,
        "total": len(visible),
        "disclosures": [_grant_dict(r) for r in visible],
    }


@router.get("/access-log/patient/{patient_id}")
def patient_access_log(
    patient_id: int,
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
    user=Depends(require_roles(_CLINICAL)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Who has actually read this patient's record from another organisation.

    The question auditing exists to answer. `was_emergency_access` is surfaced
    per entry so break-glass use is visible at a glance rather than needing a
    query to find.
    """
    assert_patient_access(db, user, patient_id, clinic_id)
    entries = service.access_history(db, patient_id=patient_id)[:limit]
    return {
        "patient_id": patient_id,
        "total": len(entries),
        "emergency_accesses": sum(1 for e in entries if e["was_emergency_access"]),
        "accesses": entries,
    }


@router.get("/disclosures/{grant_id}/record")
def read_disclosed_record(
    grant_id: int,
    scope: str = Query(..., description="One category, which the grant must permit"),
    db: Session = Depends(get_db),
    user=Depends(require_roles(_CLINICAL)),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Read ONE category of another hospital's record, under one grant.

    This is the door the disclosure grants exist to open. Until it existed the
    grants were permits nothing checked, which suggests a control that is not
    there.

    The order is deliberate and each step fails closed:

      1. the caller must be the organisation the grant was issued TO -- a grant
         is not a bearer token;
      2. assert_may_disclose checks trust, a live grant, the scope, and the
         legal basis, independently, so a refusal can be explained;
      3. only then is the origin record read, pinned to the disclosing clinic's
         RLS context;
      4. the read itself is recorded -- the USE, not merely the authority.

    One category per request. A caller granted medications who asks for labs is
    REFUSED rather than handed an empty list, because an empty list reads as
    "this patient has no labs" and that is a different, dangerous statement.
    """
    grant = _get_grant(db, grant_id)

    if grant.receiving_clinic_id != clinic_id:
        raise HTTPException(
            status_code=403,
            detail="this disclosure was not issued to your organisation",
        )

    try:
        authorised = service.assert_may_disclose(
            db,
            patient_id=grant.patient_id,
            disclosing_clinic_id=grant.disclosing_clinic_id,
            receiving_clinic_id=clinic_id,
            scope=scope,
            user_id=user.id,
        )
    except service.ExchangeDenied as exc:
        raise HTTPException(status_code=403, detail=exc.reason) from exc

    try:
        with origin_clinic_read(
            grant.disclosing_clinic_id,
            audit_context=f"disclosure grant={grant.id} scope={scope} user={user.id}",
        ) as ro:
            records = read_scope(ro, patient_id=grant.patient_id, scope=scope)
    except UnsupportedScope as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    service.record_access(
        db,
        disclosure=authorised,
        scope=scope,
        user_id=user.id,
        record_count=len(records),
    )
    db.commit()

    return {
        "grant_id": authorised.id,
        "patient_id": grant.patient_id,
        # Provenance: the receiving clinician must be able to see which
        # organisation this came from and under what authority.
        "disclosing_clinic_id": grant.disclosing_clinic_id,
        "legal_basis": authorised.legal_basis,
        "scope": scope,
        "record_count": len(records),
        "records": records,
    }
