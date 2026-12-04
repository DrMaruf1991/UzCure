"""Terminology endpoints — v7 sections 26A and 26B.

Named after the FHIR terminology operations, because v7 asks for a
standards-first boundary and a clinician integrating against this should not
have to learn a bespoke vocabulary for $lookup:

    GET /api/terminology/systems
    GET /api/terminology/CodeSystem/$lookup
    GET /api/terminology/CodeSystem/$validate-code
    GET /api/terminology/ValueSet/$expand
    GET /api/terminology/ConceptMap/$translate
    POST /api/terminology/deprecated-in-use

Read-only and authenticated. Terminology is reference data, not patient data —
no patient identifier appears in any request or response here, which is why
these need an authenticated user but no patient-access check.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.database import get_db
from app.models.terminology import TerminologySystem
from app.services import terminology as service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/terminology", tags=["Terminology"])


class DeprecatedInUseRequest(BaseModel):
    system: str
    codes: list[str]


@router.get("/systems")
def list_systems(
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
) -> dict:
    """Which code systems this platform speaks, and whether content is loaded.

    `content_is_licensed` is surfaced deliberately: an integrator must be able
    to tell "this code is valid" from "we cannot check this code here".
    """
    rows = (
        db.query(TerminologySystem)
        .order_by(TerminologySystem.name.asc(), TerminologySystem.version.desc())
        .all()
    )
    return {
        "total": len(rows),
        "systems": [
            {
                "uri": r.uri,
                "name": r.name,
                "version": r.version,
                "is_active": r.is_active,
                "publisher": r.publisher,
                "content_is_licensed": r.content_is_licensed,
                "content_loaded": not r.content_is_licensed,
                "effective_date": r.effective_date.isoformat() if r.effective_date else None,
                "notes": r.notes,
            }
            for r in rows
        ],
    }


@router.get("/CodeSystem/$validate-code")
def validate_code(
    system: str = Query(..., description="Code system URI"),
    code: str = Query(...),
    version: str | None = Query(None),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
) -> dict:
    """Is this code real, and may it be used for new records?

    `valid` and `usable` are separate: a deprecated code stays valid so history
    resolves, but is not usable for new coding.
    """
    try:
        return service.validate_code(db, system_uri=system, code=code, version=version).to_dict()
    except service.TerminologyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/CodeSystem/$lookup")
def lookup(
    system: str = Query(...),
    code: str = Query(...),
    language: str | None = Query(None, description="en | uz | ru | uz-Cyrl"),
    version: str | None = Query(None),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
) -> dict:
    """What a code means, and how it is written in the requested language.

    `display` is the canonical meaning and never varies by language;
    `display_localized` is what to show. A designation carries language, not
    meaning.
    """
    result = service.lookup(db, system_uri=system, code=code, language=language, version=version)
    if result is None:
        raise HTTPException(status_code=404, detail="Code not found in that system")
    return result


@router.get("/ValueSet/$expand")
def expand(
    url: str = Query(..., description="Value set URI"),
    version: str | None = Query(None),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
) -> dict:
    result = service.expand(db, value_set_uri=url, version=version)
    if result is None:
        raise HTTPException(status_code=404, detail="Value set not found")
    return result


@router.get("/ConceptMap/$translate")
def translate(
    system: str = Query(..., description="Source code system URI"),
    code: str = Query(...),
    target: str = Query(..., description="Target code system URI"),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
) -> dict:
    """Governed mapping between systems.

    Always states equivalence. An absent mapping returns `matched: false` rather
    than an approximation — inferring one would be the free-text matching v7
    forbids where a governed binding is expected.
    """
    return service.translate(db, source_uri=system, code=code, target_uri=target)


@router.post("/deprecated-in-use")
def deprecated_in_use(
    body: DeprecatedInUseRequest,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
) -> dict:
    """Which of these stored codes have since been withdrawn."""
    rows = service.deprecated_in_use(db, system_uri=body.system, codes=body.codes)
    return {"system": body.system, "checked": len(body.codes), "withdrawn": rows}
