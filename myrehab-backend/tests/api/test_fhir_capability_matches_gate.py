"""The FHIR CapabilityStatement must describe the server that actually answers.

`/fhir/metadata` used to return a hardcoded literal advertising Patient,
Condition, CarePlan and Observation. Every one of those routes is gated behind
the `fhir_endpoints` feature flag, and in production that flag was OFF — so the
statement promised four resources while all four returned
503 "FHIR endpoints not enabled".

A CapabilityStatement is not documentation, it is the contract a FHIR client
generates itself from. Advertising resources the server refuses to serve sends
an integrator to build against an interface that does not exist.

These tests pin the invariant in BOTH directions, because a fix that always
returned an empty list would pass a one-directional test while breaking every
real integrator:

  flag ON   -> the statement lists exactly the resources the routes serve
  flag OFF  -> the statement lists none, and says why

The second test is the one that fails against the old code.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps.tenant import get_optional_current_user
from app.api.endpoints.fhir import _fhir_resources, router as fhir_router
from app.db.database import get_db


@pytest.fixture
def client(monkeypatch):
    """Mini-app with the FHIR router mounted; no Postgres, no real auth."""

    def _build(flag_enabled: bool, user):
        app = FastAPI()
        app.include_router(fhir_router, prefix="/api/fhir")
        app.dependency_overrides[get_db] = lambda: SimpleNamespace()
        app.dependency_overrides[get_optional_current_user] = lambda: user

        seen: dict = {}

        def fake_is_enabled(flag_name, user_id=None, clinic_id=None, db=None):
            seen["flag_name"] = flag_name
            seen["user_id"] = user_id
            return flag_enabled

        monkeypatch.setattr("app.api.endpoints.fhir.is_enabled", fake_is_enabled)
        return TestClient(app), seen

    return _build


def test_statement_lists_the_served_resources_when_the_gateway_is_on(client):
    c, _ = client(flag_enabled=True, user=SimpleNamespace(id=7))
    body = c.get("/api/fhir/metadata").json()

    assert body["resourceType"] == "CapabilityStatement"
    rest = body["rest"][0]
    assert [r["type"] for r in rest["resource"]] == [r["type"] for r in _fhir_resources()]
    # Nothing to explain away when the gateway is live.
    assert "documentation" not in rest


def test_statement_advertises_nothing_when_the_gateway_is_off(client):
    """The regression. Against the old hardcoded literal this fails, because it
    listed all four resources regardless of the flag."""
    c, _ = client(flag_enabled=False, user=SimpleNamespace(id=7))
    body = c.get("/api/fhir/metadata").json()

    rest = body["rest"][0]
    assert rest["resource"] == [], (
        "the statement still advertises resources that every route answers 503 for"
    )
    # An empty list alone reads like a broken server; say why it is empty.
    assert "not enabled" in rest["documentation"]

    # Still a valid, servable CapabilityStatement — a FHIR client must be able to
    # discover the server even when it currently offers nothing.
    assert body["resourceType"] == "CapabilityStatement"
    assert body["fhirVersion"] == "4.0.1"


def test_the_statement_consults_the_same_flag_the_routes_consult(client):
    """Same flag name, and evaluated for the caller — otherwise the two could
    drift apart again the moment the flag gains a per-user rollout."""
    c, seen = client(flag_enabled=True, user=SimpleNamespace(id=42))
    c.get("/api/fhir/metadata")
    assert seen["flag_name"] == "fhir_endpoints"
    assert seen["user_id"] == 42


def test_anonymous_discovery_still_works(client):
    """/metadata must not require auth: a FHIR client reads it to learn how to
    authenticate in the first place."""
    c, seen = client(flag_enabled=False, user=None)
    r = c.get("/api/fhir/metadata")
    assert r.status_code == 200
    assert seen["user_id"] is None
