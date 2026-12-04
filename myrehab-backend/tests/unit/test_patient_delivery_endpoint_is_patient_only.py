"""The patient delivery endpoints tell a doctor they are patient-only, instead
of "Patient not found" (36 production 404s for one plan, spec §2.2)."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints import plan_delivery
from app.db.database import get_db

_PATIENT_ONLY = {
    ("GET", "/{plan_id}/delivery"),
    ("POST", "/{plan_id}/delivery/opened"),
    ("POST", "/{plan_id}/delivery/acknowledge"),
}


@pytest.mark.parametrize("method, path", sorted(_PATIENT_ONLY))
def test_a_doctor_asking_a_patient_delivery_endpoint_is_told_it_is_patient_only(method, path):
    app = FastAPI()
    app.include_router(plan_delivery.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=7, role="doctor")
    app.dependency_overrides[get_current_clinic_id] = lambda: 1
    app.dependency_overrides[get_db] = lambda: object()
    reply = TestClient(app).request(method, path.format(plan_id=5), json={})
    assert reply.status_code == 403, reply.text


def test_the_patient_only_rule_is_the_shared_require_patient_dependency():
    guarded = {
        (method, route.path)
        for route in plan_delivery.router.routes
        for method in route.methods
        if any(
            dependency.call.__qualname__ == "require_patient.<locals>.patient_checker"
            for dependency in route.dependant.dependencies
        )
    }
    assert guarded == _PATIENT_ONLY
