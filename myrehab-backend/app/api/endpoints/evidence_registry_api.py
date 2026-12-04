"""Evidence registry endpoints — v7 sections 9, 25A and 28.

    GET  /api/evidence/specialty/{specialty}     what backs this specialty
    GET  /api/evidence/content/{type}/{id}       what this content rests on
    GET  /api/evidence/coverage                  where the registry is thin
    GET  /api/evidence/stale                     what nobody has checked lately
    GET  /api/evidence/review-queue              content on withdrawn guidance
    POST /api/evidence/sources                   register a source (admin)
    POST /api/evidence/sources/{id}/verify       confirm a source (admin)
    POST /api/evidence/sources/{id}/supersede    replace a source (admin)
    POST /api/evidence/links                     link content to a source (admin)

WHY WRITES ARE ADMIN-ONLY AND READS ARE NOT

A clinician looking at a generated plan needs to see what it rests on — that is
the whole point of a claim-evidence graph, and gating it would defeat it. But
declaring what counts as an authority is a curation decision with clinical
weight behind it, so the write side is admin.

Nothing here is patient data: no endpoint takes or returns a patient
identifier, which is why an authenticated user suffices for reads and no
patient-access check appears.

Note `/review-queue` is a read of the withdrawal state, not an action on it.
v7 section 28 forbids silently rewriting care when guidance moves; this
endpoint exists so a human can see what to look at, and there is deliberately
no bulk "apply new guidance" counterpart.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_admin
from app.db.database import get_db
from app.models.specialty_evidence_source import SpecialtyEvidenceSource
from app.services import evidence_registry as service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/evidence", tags=["Evidence Registry"])


class SourceIn(BaseModel):
    specialty: str
    organization: str
    title: str
    source_type: str
    jurisdiction_scope: str
    version: str
    source_url: str
    applicability: str
    subspecialty: str | None = None
    source_identifier: str | None = None
    original_language: str = "en"
    available_locales: list[str] | None = None


class SupersedeIn(BaseModel):
    superseded_by_id: int


class LinkIn(BaseModel):
    content_type: str
    content_id: int
    source_id: int
    evidence_context: str
    agreement_status: str = service.AGREEMENT_SINGLE
    comparison_note: str | None = None


def _get_source(db: Session, source_id: int) -> SpecialtyEvidenceSource:
    row = db.query(SpecialtyEvidenceSource).filter(SpecialtyEvidenceSource.id == source_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="evidence source not found")
    return row


@router.get("/specialty/{specialty}")
def get_specialty_profile(
    specialty: str,
    include_withdrawn: bool = Query(False),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
) -> dict:
    """The sources backing a specialty.

    Withdrawn sources -- superseded or rejected -- are hidden by default, so
    this list only ever shows what currently stands.
    """
    sources = service.specialty_profile(
        db, specialty=specialty, include_withdrawn=include_withdrawn
    )
    return {"specialty": specialty, "total": len(sources), "sources": sources}


@router.get("/content/{content_type}/{content_id}")
def get_content_evidence(
    content_type: str,
    content_id: int,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
) -> dict:
    """What a piece of content rests on, and whether any of it has moved on."""
    evidence = service.evidence_for_content(db, content_type=content_type, content_id=content_id)
    return {
        "content_type": content_type,
        "content_id": content_id,
        "total": len(evidence),
        # Surfaced at the top level so a caller cannot miss it by not reading
        # each entry.
        "any_needs_review": any(e["needs_review"] for e in evidence),
        "evidence": evidence,
    }


@router.get("/coverage")
def get_coverage(
    db: Session = Depends(get_db),
    _admin=Depends(require_admin()),
) -> dict:
    """Where the registry falls short of the source floor v7 expects.

    Reports the shortfall for curators to fill. This endpoint never invents a
    source to close a gap.
    """
    rows = service.specialty_coverage(db)
    return {
        "floor": service.SPECIALTY_SOURCE_FLOOR,
        "specialties": rows,
        "below_floor": [r["specialty"] for r in rows if not r["meets_floor"]],
    }


@router.get("/stale")
def get_stale(
    days: int = Query(service.DEFAULT_STALE_DAYS, ge=1, le=3650),
    db: Session = Depends(get_db),
    _admin=Depends(require_admin()),
) -> dict:
    """Sources nobody has checked recently — unknown freshness, not known staleness."""
    rows = service.stale_sources(db, days=days)
    return {"days": days, "total": len(rows), "sources": rows}


@router.get("/review-queue")
def get_review_queue(
    db: Session = Depends(get_db),
    _admin=Depends(require_admin()),
) -> dict:
    """Content resting on withdrawn guidance, for a human to review.

    Covers both reasons a source stops standing. A REJECTED source matters more
    here than a superseded one -- superseded content followed advice that was
    sound at the time, whereas rejected content may never have been.
    """
    rows = service.content_needing_review(db)
    return {"total": len(rows), "content": rows}


@router.post("/sources", status_code=201)
def create_source(
    body: SourceIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_admin()),
) -> dict:
    """Register a curator-supplied source. Lands unverified."""
    try:
        row = service.register_source(db, **body.model_dump())
    except service.EvidenceRegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {"id": row.id, "verification_status": row.verification_status}


@router.post("/sources/{source_id}/verify")
def verify_source(
    source_id: int,
    verified: bool = Query(True),
    db: Session = Depends(get_db),
    admin=Depends(require_admin()),
) -> dict:
    """Record that a human checked this source is what it claims to be."""
    row = _get_source(db, source_id)
    service.verify_source(db, source=row, actor_id=admin.id, verified=verified)
    db.commit()
    return {"id": row.id, "verification_status": row.verification_status}


@router.post("/sources/{source_id}/supersede")
def supersede_source(
    source_id: int,
    body: SupersedeIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_admin()),
) -> dict:
    """Mark a source superseded and REPORT the content that rested on it.

    The response is a review list, not a changelog: nothing downstream was
    edited. v7 section 28 requires clinically material guidance changes to enter
    clinician review rather than silently rewriting existing care.
    """
    old = _get_source(db, source_id)
    new = _get_source(db, body.superseded_by_id)
    try:
        affected = service.supersede(db, old_source=old, new_source=new)
    except service.EvidenceRegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {
        "superseded_id": old.id,
        "superseded_by_id": new.id,
        "content_needing_review": [
            {"content_type": link.content_type, "content_id": link.content_id} for link in affected
        ],
    }


@router.post("/links", status_code=201)
def create_link(
    body: LinkIn,
    db: Session = Depends(get_db),
    _admin=Depends(require_admin()),
) -> dict:
    """Link a piece of content to the source that supports it."""
    source = _get_source(db, body.source_id)
    try:
        row = service.link_content(
            db,
            content_type=body.content_type,
            content_id=body.content_id,
            source=source,
            evidence_context=body.evidence_context,
            agreement_status=body.agreement_status,
            comparison_note=body.comparison_note,
        )
    except service.EvidenceRegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {"id": row.id, "source_id": row.source_id, "agreement_status": row.agreement_status}
