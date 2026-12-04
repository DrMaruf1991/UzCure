"""HTTP adapter plus real ORM authority: no provider or invented grants."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.rls_session import reset_current_user, set_current_user
from app.features.plan_generation.api import source_permission_routes as routes
from app.models.source_permission import SourcePermissionGrant, SourcePermissionRevision
from tests.unit.test_source_permission_repository import MODELS, draft
from tests.migrations.test_v1197_source_permissions import parents
from tests.fixture_schema import copy_tables


@pytest.fixture
def boundary():
    from sqlalchemy import MetaData

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as conn:
        parents(conn)
    metadata = MetaData()
    for model in MODELS:
        copy_tables(metadata, model)
    # Referenced tables already exist; copying parent metadata only resolves FKs.
    metadata.reflect(engine, only=["clinics", "users", "patients", "plan_generation_jobs"])
    metadata.create_all(engine)
    identity = {"id": 1}
    with Session(engine) as db:
        app = FastAPI()
        app.include_router(routes.router)
        app.dependency_overrides[routes.get_db] = lambda: db

        async def authenticated_admin_boundary():
            token = set_current_user(identity["id"])
            try:
                # Deliberately bypass the outer role gate: repository must still
                # reject a forged/inactive/nonadmin authenticated actor.
                yield SimpleNamespace(id=identity["id"], role="admin")
            finally:
                reset_current_user(token)

        app.dependency_overrides[routes.permission_admin] = authenticated_admin_boundary
        with TestClient(app) as client:
            yield client, db, identity
    engine.dispose()


def create(client):
    proposal = draft().model_dump(mode="json")
    response = client.post("/source-permissions/resources", json={"scope": proposal["scope"], "public": True})
    assert response.status_code == 201, response.text
    return response.json()["resource_id"], proposal


@pytest.mark.parametrize("actor", [None, 2, 3, 5, 999])
def test_http_role_claim_cannot_replace_actual_active_admin(boundary, actor):
    client, db, identity = boundary
    identity["id"] = actor
    response = client.post("/source-permissions/resources", json={"scope": draft().scope.model_dump(mode="json"), "public": True})
    assert response.status_code == 403
    assert db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar() == 0


def test_http_explicit_issue_revoke_and_stale_revision_preserve_history(boundary):
    client, db, _ = boundary
    resource, proposal = create(client)
    issued = client.post(f"/source-permissions/resources/{resource}/grants", json=proposal)
    assert issued.status_code == 201, issued.text
    grant = issued.json()
    assert grant["revision"] == 1 and grant["state"] == "approved"
    assert "controlled-evidence" not in issued.text
    row = db.query(SourcePermissionRevision).one()
    assert row.recorded_by == row.reviewed_by == 1
    body = {"expected_revision": 1, "reason_reference": "controlled-revocation"}
    revoked = client.post(f"/source-permissions/grants/{grant['grant_id']}/revoke", json=body)
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["state"] == "revoked" and revoked.json()["revision"] == 2
    stale = client.post(f"/source-permissions/grants/{grant['grant_id']}/revoke", json=body)
    assert stale.status_code == 409
    assert db.query(SourcePermissionRevision).count() == 2
    assert db.query(SourcePermissionGrant).one().current_revision == 2
    current = client.get(f"/source-permissions/grants/{grant['grant_id']}")
    assert current.status_code == 200
    assert current.json() == revoked.json()
    assert db.query(SourcePermissionRevision).count() == 2


def test_http_client_cannot_fabricate_reviewer_or_issue_time(boundary):
    client, db, _ = boundary
    resource, proposal = create(client)
    for key in ("reviewed_by", "issued_at", "recorded_by"):
        response = client.post(f"/source-permissions/resources/{resource}/grants", json=proposal | {key: "forged"})
        assert response.status_code == 422
    assert db.query(SourcePermissionGrant).count() == 0


def test_http_approval_without_evidence_does_not_create_partial_authority(boundary):
    client, db, _ = boundary
    resource, proposal = create(client)
    proposal.update(authority_basis=None, evidence_reference=None, evidence_sha256=None)
    response = client.post(f"/source-permissions/resources/{resource}/grants", json=proposal)
    assert response.status_code == 403
    assert db.query(SourcePermissionGrant).count() == 0
    assert db.query(SourcePermissionRevision).count() == 0


def test_http_persistence_failure_rolls_back_and_does_not_echo_private_error(boundary, monkeypatch):
    from sqlalchemy.exc import OperationalError

    client, db, _ = boundary

    def fail_commit():
        raise OperationalError("private-statement", {}, RuntimeError("private-database-detail"))

    monkeypatch.setattr(db, "commit", fail_commit)
    response = client.post("/source-permissions/resources", json={"scope": draft().scope.model_dump(mode="json"), "public": True})
    assert response.status_code == 503
    assert "private" not in response.text
    assert db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar() == 0


@pytest.mark.parametrize("field,value", [("public", "true"), ("public", 1)])
def test_http_json_adapter_does_not_weaken_boolean_validation(boundary, field, value):
    client, db, _ = boundary
    body = {"scope": draft().scope.model_dump(mode="json"), "public": True}
    body[field] = value
    assert client.post("/source-permissions/resources", json=body).status_code == 422
    assert db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar() == 0
