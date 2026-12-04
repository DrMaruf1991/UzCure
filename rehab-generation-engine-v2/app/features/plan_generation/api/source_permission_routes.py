"""Explicit administrator authority records; clinical approval is separate.

No license inference, seeded grants, provider calls, or client-selected reviewer.
Provider identifiers describe public source records; clinical scope belongs only
in the typed context. Documentary evidence stays in protected persistence.
"""

import logging
import json
import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BeforeValidator, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import require_role
from app.core.db_thread import db_in_thread
from app.db.database import get_db
from app.features.plan_generation.domain.source_permissions import (
    Contract,
    GrantScope,
    Text,
    is_owner_blocked_source,
)
from app.features.plan_generation.infrastructure.source_permission_repo import (
    PermissionAuthorityError,
    PermissionDraft,
    PermissionRevisionConflict,
    SourcePermissionRepository,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/source-permissions", tags=["source-permissions"])
permission_admin = require_role("admin")


def _json_proposal(value):
    # HTTP is JSON. Preserve strict JSON validation (including numbers/bools)
    # while allowing its native date strings and arrays at this adapter only.
    # FastAPI otherwise feeds a Python dict into the strict domain model,
    # which correctly refuses Python strings where datetimes are required.
    if isinstance(value, dict):
        return PermissionDraft.model_validate_json(json.dumps(value, allow_nan=False))
    return value


JsonProposal = Annotated[PermissionDraft, BeforeValidator(_json_proposal)]


class ResourceCreate(Contract):
    scope: GrantScope
    public: bool


class GrantRevision(Contract):
    resource_id: str = Field(min_length=1, max_length=36)
    expected_revision: int = Field(ge=1)
    proposal: JsonProposal


class GrantRevocation(Contract):
    expected_revision: int = Field(ge=1)
    reason_reference: Text


class ResourceCreated(Contract):
    resource_id: str


class PermissionRecorded(Contract):
    grant_id: str
    revision: int
    state: str


def _provider_identifiers(scope):
    for value in (scope.source_id, scope.dataset_id):
        if not re.fullmatch(r"[a-z][a-z0-9_.-]{0,199}", value):
            raise ValueError("Public provider identifiers required")
        if is_owner_blocked_source(value):
            raise ValueError("This source is not approved for automated use by the owner")
    for value in (scope.resource_id, scope.resource_version):
        if value and ("://" in value or "\n" in value or "\r" in value):
            raise ValueError("Use provider record identifiers, not source URLs or free text")


async def _mutation(db, operation):
    def run():
        try:
            result = operation(SourcePermissionRepository(db))
            # Convert ORM/typed results before commit expires session objects.
            db.commit()
            return result
        except PermissionAuthorityError as exc:
            db.rollback()
            raise HTTPException(403, "Permission authority or scope is unavailable.") from exc
        except PermissionRevisionConflict as exc:
            db.rollback()
            raise HTTPException(409, "Permission revision changed. Re-read the current record.") from exc
        except ValueError as exc:
            db.rollback()
            raise HTTPException(422, "Permission record is invalid.") from exc
        except SQLAlchemyError as exc:
            db.rollback()
            logger.error("Permission record persistence failed (%s)", type(exc).__name__)
            raise HTTPException(503, "Permission authority could not be recorded.") from exc
        except BaseException:
            db.rollback()
            raise

    return await db_in_thread(run)


def _recorded(grant):
    return PermissionRecorded(grant_id=grant.grant_id, revision=grant.revision, state=grant.state)


@router.post("/resources", status_code=201, response_model=ResourceCreated)
async def create_resource(body: ResourceCreate, db: Session = Depends(get_db), admin=Depends(permission_admin)):
    def write(repo):
        _provider_identifiers(body.scope)
        return ResourceCreated(resource_id=repo.create_resource(body.scope, public=body.public).id)

    return await _mutation(db, write)


@router.post("/resources/{resource_id}/grants", status_code=201, response_model=PermissionRecorded)
async def issue_grant(resource_id: str, body: JsonProposal, db: Session = Depends(get_db), admin=Depends(permission_admin)):
    def write(repo):
        _provider_identifiers(body.scope)
        return _recorded(repo.issue(resource_id, body))

    return await _mutation(db, write)


@router.post("/grants/{grant_id}/revisions", response_model=PermissionRecorded)
async def revise_grant(grant_id: str, body: GrantRevision, db: Session = Depends(get_db), admin=Depends(permission_admin)):
    def write(repo):
        _provider_identifiers(body.proposal.scope)
        return _recorded(repo.issue(body.resource_id, body.proposal, grant_id=grant_id, expected_revision=body.expected_revision))

    return await _mutation(db, write)


@router.post("/grants/{grant_id}/revoke", response_model=PermissionRecorded)
async def revoke_grant(grant_id: str, body: GrantRevocation, db: Session = Depends(get_db), admin=Depends(permission_admin)):
    return await _mutation(db, lambda repo: _recorded(repo.revoke(grant_id, expected_revision=body.expected_revision, reason_reference=body.reason_reference)))


@router.get("/grants/{grant_id}", response_model=PermissionRecorded)
async def read_grant(grant_id: str, db: Session = Depends(get_db), admin=Depends(permission_admin)):
    # Re-reading a version for CAS never returns the protected evidence payload.
    return await _mutation(db, lambda repo: _recorded(repo.read_grant(grant_id)))
