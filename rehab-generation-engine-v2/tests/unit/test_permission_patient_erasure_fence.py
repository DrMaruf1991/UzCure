"""Erasure cannot be undone by a delayed permission receipt or grant issuance."""

import pytest
from sqlalchemy import text

from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.features.plan_generation.domain.source_permissions import UsageContext
from tests.unit.test_source_permission_repository import store as _store_fixture, draft, request
from app.db.rls_session import set_current_user, reset_current_user

store = _store_fixture


def mark_erased(db):
    db.execute(text("UPDATE patients SET source_permission_erased_at=CURRENT_TIMESTAMP WHERE id=10"))


def test_erased_patient_cannot_receive_new_permission_receipt(store):
    db, repo = store
    for layer in ("source", "resource"):
        proposal = draft(layer)
        resource = repo.create_resource(proposal.scope, public=True)
        repo.issue(resource.id, proposal)
    mark_erased(db)
    actor = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError, match="erased"):
            repo.record_usage(request(), operation_key="late-after-erasure")
    finally:
        reset_current_user(actor)


def test_erased_patient_cannot_receive_new_patient_scoped_authority(store):
    db, repo = store
    proposal = draft(private=True)
    resource = repo.create_resource(proposal.scope.model_copy(update={"context": UsageContext(clinic_id=proposal.scope.context.clinic_id)}), public=False)
    mark_erased(db)
    with pytest.raises(PermissionAuthorityError, match="erased"):
        repo.issue(resource.id, proposal)


def test_patient_erasure_does_not_revoke_unrelated_public_source_authority(store):
    db, repo = store
    mark_erased(db)
    proposal = draft("source")
    resource = repo.create_resource(proposal.scope, public=True)
    grant = repo.issue(resource.id, proposal)
    assert repo.read_grant(grant.grant_id).state == "approved"
