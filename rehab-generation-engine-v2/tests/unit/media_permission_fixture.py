"""Explicit synthetic rights review for hermetic media workflow tests only."""

from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
import hashlib

from app.db.rls_session import set_current_user, reset_current_user
from app.features.plan_generation.domain.source_permissions import (
    ActionPermission, GrantScope, PermissionAction, PermissionObligations,
)
from app.features.plan_generation.infrastructure.source_permission_repo import (
    PermissionDraft, SourcePermissionRepository,
)
from app.models.patient import Patient
from app.models.user import User
from tests.unit.test_source_permission_repository import MODELS
from tests.fixture_schema import create_tables


def install_media_permissions(db, *, url, content):
    create_tables(db.get_bind(), Patient)
    for model in MODELS:
        create_tables(db.get_bind(), model)
    db.add(User(id=1, role="patient", is_active=True))
    db.add(Patient(id=1, clinic_id=1, user_id=1))
    db.add(User(id=900, role="admin", is_active=True))
    db.commit()
    return grant_media_url(db, url=url, content=content)


@contextmanager
def media_actor(actor):
    token = set_current_user(actor)
    try:
        yield
    finally:
        reset_current_user(token)


def grant_media_url(db, *, url, content):
    if db.get(User,900) is None:
        db.add(User(id=900,role="admin",is_active=True))
        db.commit()
    token = set_current_user(900)
    try:
        repo = SourcePermissionRepository(db)
        now = datetime.now(timezone.utc)
        grants = []
        for layer in ("source", "resource"):
            scope = GrantScope(source_id="synthetic-media", dataset_id="synthetic-fixture",
                **(dict(resource_id=hashlib.sha256(url.encode()).hexdigest(), resource_version="1",
                        source_uri_sha256=hashlib.sha256(url.encode()).hexdigest(),
                        content_sha256=hashlib.sha256(content).hexdigest())
                   if layer == "resource" else {}))
            resource = repo.create_resource(scope, public=True)
            grants.append(repo.issue(resource.id, PermissionDraft(
                layer=layer, scope=scope, state="approved", valid_from=now-timedelta(days=1),
                expires_at=now+timedelta(days=1),
                permissions=tuple(ActionPermission(action=action, effect="allow")
                                  for action in PermissionAction),
                obligations=PermissionObligations(allowed_use_scopes=frozenset({"plan"})),
                authority_basis="contract", evidence_reference="synthetic-test-contract",
                evidence_sha256="a"*64, reason_reference="synthetic-test-review",
            )))
        db.commit()
        return grants
    finally:
        reset_current_user(token)
