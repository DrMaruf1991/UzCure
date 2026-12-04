"""Regression: GET /api/patients/stats must not be shadowed by /{patient_id}.

Root defect (UAT audit): `/{patient_id}` was declared with a str-default path
param, so its compiled regex (`^/[^/]+$`) also matched the sibling static route
`/stats` (registered later) — making GET /api/patients/stats unreachable. The
fix constrains the param to an int converter (`/{patient_id:int}`), so only
numeric IDs match and static siblings resolve correctly. This test pins it.
"""

from __future__ import annotations

import tests.conftest  # noqa: F401 — sets test env + forces sqlite before app import
from app.api.endpoints.patients import router


def _route(name: str):
    for rt in router.routes:
        if getattr(getattr(rt, "endpoint", None), "__name__", "") == name and "GET" in getattr(
            rt, "methods", set()
        ):
            return rt
    raise AssertionError(f"route {name} not found")


def test_patient_id_route_is_int_only_and_does_not_match_stats():
    rx = _route("get_patient_by_id").path_regex
    assert rx.match("/123") is not None, "numeric patient_id must still match"
    assert rx.match("/stats") is None, "static sibling /stats must NOT be swallowed"
    assert rx.match("/me") is None, "static sibling /me must NOT be swallowed"


def test_both_paths_registered_in_openapi():
    from app.main import app

    paths = app.openapi()["paths"]
    assert "/api/patients/stats" in paths
    assert "/api/patients/{patient_id}" in paths
