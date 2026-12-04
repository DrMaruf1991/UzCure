from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.endpoints import patient_dashboard


def test_legacy_dashboard_unlock_is_non_mutating_alias_to_canonical_progression():
    app = FastAPI()
    app.include_router(patient_dashboard.router, prefix="/api/dashboard")
    verified_dependencies = {
        dependency.call
        for route in patient_dashboard.router.routes
        if isinstance(route, APIRoute)
        for dependency in route.dependant.dependencies
        if getattr(dependency.call, "__name__", "") == "verified_doctor_checker"
    }
    assert verified_dependencies
    for dependency in verified_dependencies:
        app.dependency_overrides[dependency] = lambda: SimpleNamespace(id=10)

    response = TestClient(app, follow_redirects=False).post(
        "/api/dashboard/unlock-phase/7"
    )

    assert response.status_code == 307
    assert response.headers["location"] == "/api/progression/plans/7/advance-phase"
