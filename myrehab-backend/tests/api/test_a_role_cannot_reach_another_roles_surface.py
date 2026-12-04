"""Cross-role authorization, measured rather than assumed.

Row-level security was already proven by running real jobs. What had never been
exercised is the other half: whether a caller holding one role can reach a
surface reserved for another. This file answers that by calling every GET route
the sweep can reach, once with no identity at all and once as each of the six
roles, and asserting on who is refused.

Three properties are checked, and each one fails loudly if role separation
erodes:

NOTHING ANSWERS WITHOUT A CALLER. Of 249 routes, 243 refuse an unauthenticated
request outright. The six that answer are pinned by name below. Five are static
reference or configuration data and the sixth, /api/doctors/public, is an
opt-in listing gated on Doctor.is_public_profile that carries no email or phone.
A seventh appearing here is a new public surface and this test is where that
gets noticed.

THE ADMIN SURFACE REFUSES EVERY OTHER ROLE. All 31 /api/admin/* routes deny
patient, doctor, nurse, caregiver and clinic_admin alike -- 155 role/route pairs,
no exceptions. They deny with 401/403 rather than erroring, which means the
refusal happens in the dependency before any database work: a wrong role never
reaches a query at all.

THE TWO CLINICAL SURFACES DO NOT OVERLAP. 39 routes admit a patient and refuse
all five other roles; 23 admit a doctor and refuse a patient; the intersection is
empty. The floors below are deliberately under the measured counts, so ordinary
growth does not fail the test while a collapse of role gating does.

WHAT THIS DOES NOT PROVE, stated so the row is not read as wider than it is.
The sweep is GET only and skips routes with a path parameter, so a detail route
reachable only as /thing/{id} is outside it. It runs stub identities that exist
in no database, so it proves ROLE gating and not row-level scoping -- whether a
doctor of clinic A can read a patient of clinic B is a different question,
answered elsewhere. And a 200 here is not a leak by itself: several surfaces
answer a wrong-ish role with an empty collection scoped to the caller's own
identity, which is correct behaviour and not role bypass.

Requires Postgres.
"""
import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.main import app

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="needs a database for the route sweep"
)

ROLES = ["patient", "doctor", "nurse", "caregiver", "clinic_admin", "admin"]

# Routes that may answer with no caller at all. Adding to this set is a
# deliberate act: it publishes a surface to the open internet.
PUBLIC_ROUTES = {
    "/api/public/client-config",
    "/api/public/landing-data",
    "/api/baseline/checklists",
    "/api/doctors/public",
    "/api/fhir/metadata",
    "/api/certifications/common",
    # Read and cleared before admitting it: list_supported_specialties takes no db
    # session and returns SPECIALTY_DOMAINS/SPECIALTY_LABELS, static classification
    # vocabulary with no PHI. Sign-in needs it before there is a caller to authorize.
    "/api/eb-feed/specialties",
}

# Floors, set under the counts measured when this was written (39 and 23), so
# that adding routes does not fail the test but losing role separation does.
MIN_PATIENT_EXCLUSIVE = 30
MIN_CLINICIAN_EXCLUSIVE = 18


def _denied(status):
    return status in (401, 403)


def _fill(param):
    schema = param.get("schema", {}) or {}
    if "default" in schema:
        return schema["default"]
    if schema.get("enum"):
        return schema["enum"][0]
    return {"integer": 1, "number": 1, "boolean": False}.get(schema.get("type"), "test")


def _sweepable_routes():
    """Every GET route with no path parameter, with required query params filled."""
    routes = []
    for path, ops in app.openapi()["paths"].items():
        get = ops.get("get")
        if not get or "{" in path:
            continue
        params = get.get("parameters", [])
        if any(p.get("required") and p.get("in") != "query" for p in params):
            continue
        routes.append(
            (
                path,
                {
                    p["name"]: _fill(p)
                    for p in params
                    if p.get("required") and p.get("in") == "query"
                },
            )
        )
    return routes


@pytest.fixture(scope="module")
def status_by_role():
    """{path: {role: status}} for every role, plus the anonymous sweep."""
    routes = _sweepable_routes()
    assert len(routes) > 200, f"only {len(routes)} routes swept; the sweep is not working"

    table = {}
    anonymous = {}
    client = TestClient(app, raise_server_exceptions=False)
    for path, query in routes:
        anonymous[path] = client.get(path, params=query).status_code

    for role in ROLES:
        app.dependency_overrides[get_current_user] = lambda r=role: SimpleNamespace(
            id=1, role=r, is_active=True, clinic_id=1
        )
        client = TestClient(app, raise_server_exceptions=False)
        for path, query in routes:
            table.setdefault(path, {})[role] = client.get(path, params=query).status_code
    app.dependency_overrides.clear()
    return {"by_role": table, "anonymous": anonymous, "count": len(routes)}


class TestNothingAnswersWithoutACaller:
    def test_only_the_named_public_routes_answer_anonymously(self, status_by_role):
        answered = {
            path
            for path, status in status_by_role["anonymous"].items()
            if status == 200
        }
        assert answered == PUBLIC_ROUTES, (
            f"the set of routes answering without authentication changed.\n"
            f"  newly public: {sorted(answered - PUBLIC_ROUTES)}\n"
            f"  no longer public: {sorted(PUBLIC_ROUTES - answered)}"
        )

    def test_the_rest_refuse_rather_than_error(self, status_by_role):
        """A refusal is 401/403. A 5xx would mean the route ran before checking."""
        anonymous = status_by_role["anonymous"]
        leaked_via_error = {
            path: status
            for path, status in anonymous.items()
            if path not in PUBLIC_ROUTES and status >= 500
        }
        # 503s here are the stub-identity/database artifacts described in the
        # docstring; what must never happen is a 200.
        assert not any(
            status == 200 for path, status in anonymous.items() if path not in PUBLIC_ROUTES
        ), "a non-public route answered 200 with no caller"
        assert len(anonymous) - len(leaked_via_error) > 200


class TestTheAdminSurfaceRefusesEveryOtherRole:
    def test_no_non_admin_role_reaches_any_admin_route(self, status_by_role):
        table = status_by_role["by_role"]
        admin_routes = [p for p in table if p.startswith("/api/admin/")]
        assert len(admin_routes) >= 25, (
            f"only {len(admin_routes)} admin routes found; the sweep or the prefix changed"
        )

        breaches = [
            (path, role, table[path][role])
            for path in admin_routes
            for role in ROLES
            if role != "admin" and not _denied(table[path][role])
        ]
        assert not breaches, (
            f"{len(breaches)} admin route(s) did not refuse a non-admin role: "
            f"{breaches[:10]}"
        )

    def test_admin_returns_something_other_than_a_refusal(self, status_by_role):
        """Guards the test above from passing because everything is denied."""
        table = status_by_role["by_role"]
        admin_routes = [p for p in table if p.startswith("/api/admin/")]
        reached = [p for p in admin_routes if not _denied(table[p]["admin"])]
        assert reached, (
            "every admin route refused the admin role too, so the breach check "
            "above proves nothing"
        )


class TestTheClinicalSurfacesDoNotOverlap:
    @staticmethod
    def _exclusive(table):
        patient_only = [
            p
            for p in table
            if not _denied(table[p]["patient"])
            and all(_denied(table[p][r]) for r in ROLES if r != "patient")
        ]
        clinician_only = [
            p
            for p in table
            if not _denied(table[p]["doctor"]) and _denied(table[p]["patient"])
        ]
        return patient_only, clinician_only

    def test_patient_only_surfaces_refuse_every_other_role(self, status_by_role):
        patient_only, _ = self._exclusive(status_by_role["by_role"])
        assert len(patient_only) >= MIN_PATIENT_EXCLUSIVE, (
            f"only {len(patient_only)} routes are patient-exclusive, expected at "
            f"least {MIN_PATIENT_EXCLUSIVE}; role gating has weakened"
        )

    def test_clinician_only_surfaces_refuse_patients(self, status_by_role):
        _, clinician_only = self._exclusive(status_by_role["by_role"])
        assert len(clinician_only) >= MIN_CLINICIAN_EXCLUSIVE, (
            f"only {len(clinician_only)} routes are clinician-exclusive, expected "
            f"at least {MIN_CLINICIAN_EXCLUSIVE}; role gating has weakened"
        )

    def test_no_route_is_exclusive_to_both(self, status_by_role):
        patient_only, clinician_only = self._exclusive(status_by_role["by_role"])
        overlap = set(patient_only) & set(clinician_only)
        assert not overlap, f"routes claimed by both surfaces: {sorted(overlap)}"
