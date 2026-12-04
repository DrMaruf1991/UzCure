"""S4: the web API has ONE plan-approval authority, POST /api/plans/jobs/{job_id}/approve.

Staging 2026-10-11 (staging-probes/S4b/before.txt, API 61743d5 / host af85e149): beside the
v2 approval use case, the web API mounted

* the legacy /api/plan-approval lifecycle (approve, reject, activate, create-version,
  validate, versions, pending): `/{plan_id}/approve` moved a RehabPlan to APPROVED through its
  own safety screen, not through approval readiness, findings decisions or the four-language gate;
* POST /api/actions/modify, whose `changes.status` drove RehabPlan.transition_to, so
  {"status": "approved"} approved a validated plan (and it rewrote an approved plan's text in place);
* POST /api/mdt/plan-change-proposals/{id}/approve, which wrote a new RehabPlan version set
  straight to status "approved" / is_approved=True (49e60038).

Invariant: on the web app, no route except the v2 job approval can approve a plan. The legacy
lifecycle and /modify answer 410 holding no session; the MDT approval records the team's
agreement and writes no plan (tests/api/test_mdt_structured_outcomes.py proves the rows).
The mobile service manifest still mounts the legacy router; it is outside the web scope.
"""

from __future__ import annotations

import inspect
import re
import sys
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, require_verified_doctor
from app.api.endpoints import actions, plan_approval, plan_approval_retired
from app.main import app

LEGACY = [
    ("POST", "/api/plan-approval/7/approve"),
    ("POST", "/api/plan-approval/7/reject"),
    ("POST", "/api/plan-approval/activate/7"),
    ("POST", "/api/plan-approval/create-version/7"),
    ("GET", "/api/plan-approval/validate/7"),
    ("GET", "/api/plan-approval/versions/7"),
    ("GET", "/api/plan-approval/pending"),
]

DOCTOR = SimpleNamespace(id=7, role="doctor", is_active=True, is_verified=True)


def _mounted(routes=None):
    """(method, effective path, endpoint) of every HTTP route of the web app. The routers are
    included lazily (fastapi `_IncludedRouter`), so `app.routes` alone does not list them."""
    for route in app.routes if routes is None else routes:
        if type(route).__name__ == "_IncludedRouter":
            yield from _mounted(route.effective_candidates())
        elif type(route).__name__ == "_EffectiveRouteContext":
            original = route.original_route
            if isinstance(original, APIRoute):
                for method in original.methods:
                    yield method, route.path, original.endpoint
        elif isinstance(route, APIRoute):
            for method in route.methods:
                yield method, route.path, route.endpoint


@pytest.fixture
def client():
    app.dependency_overrides[get_current_user] = lambda: DOCTOR
    app.dependency_overrides[require_verified_doctor()] = lambda: DOCTOR
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(require_verified_doctor(), None)


@pytest.mark.parametrize("method,path", LEGACY)
def test_the_legacy_plan_lifecycle_is_gone_on_the_web_api(client, method, path):
    response = client.request(method, path, json={"checklist": {}})
    assert response.status_code == 410, (method, path, response.status_code, response.text[:200])
    assert "LEGACY_PLAN_APPROVAL_RETIRED" in response.text


def test_the_legacy_plan_lifecycle_requires_a_signed_in_caller():
    app.dependency_overrides.pop(get_current_user, None)
    response = TestClient(app, raise_server_exceptions=False).post("/api/plan-approval/7/approve")
    assert response.status_code in (401, 403), response.status_code


def test_plan_modify_is_gone_and_cannot_write(client):
    body = {"patient_id": 1, "plan_id": 2, "rationale": "r", "changes": {"status": "approved"},
            "changes_summary": "s"}
    response = client.post("/api/actions/modify", json=body)
    assert response.status_code == 410, response.text
    assert "PLAN_MODIFY_RETIRED" in response.text
    assert "db" not in inspect.signature(actions.modify_plan).parameters


def test_the_retired_lifecycle_holds_no_session():
    assert "db" not in inspect.signature(plan_approval_retired.legacy_plan_approval_retired).parameters


def test_no_legacy_approval_handler_is_mounted_on_the_web_api():
    legacy = {
        plan_approval.approve_plan_by_id, plan_approval.reject_plan, plan_approval.activate_plan,
        plan_approval.create_new_version, plan_approval.validate_plan, plan_approval.get_plan_versions,
        plan_approval.get_pending_plans,
    }
    mounted = {endpoint for _, _, endpoint in _mounted()}
    assert not (legacy & mounted)


# Statement shapes that move a RehabPlan to APPROVED. A web route module may hold none of them;
# the v2 approval use case (app.features.plan_generation) is the one authority and is excluded.
_APPROVAL_WRITES = re.compile(
    r"transition_to\(\s*(PlanStatus\.APPROVED|[\"']approved[\"']|_?new_status)"
    r"|\b\w*plan\w*\.status\s*=\s*[\"']approved[\"']"
    r"|\b\w*plan\w*\.is_approved\s*=\s*True",
    re.IGNORECASE,
)


def test_no_web_route_module_outside_the_v2_job_approval_writes_an_approval():
    modules = {
        endpoint.__module__ for _, _, endpoint in _mounted()
        if not endpoint.__module__.startswith("app.features.plan_generation")
    }
    assert len(modules) > 50, "the scan would be vacuous"
    hits = []
    for name in sorted(modules):
        for number, line in enumerate(inspect.getsource(sys.modules[name]).splitlines(), 1):
            if not line.lstrip().startswith("#") and _APPROVAL_WRITES.search(line):
                hits.append(f"{name}:{number}: {line.strip()}")
    assert hits == [], "a second plan-approval authority is mounted on the web API:\n" + "\n".join(hits)


def test_the_scan_refuses_each_removed_shape():
    for line in ('_transitioned = plan.transition_to(PlanStatus.APPROVED.value, actor_id=user_id)',
                 'if not plan.transition_to(_new_status, actor_id=current_user.id):',
                 'new_plan.status = "approved"',
                 'new_plan.is_approved = True'):
        assert _APPROVAL_WRITES.search(line), line


def test_the_one_approval_path_stays_mounted():
    paths = {(method, path) for method, path, _ in _mounted()}
    assert ("POST", "/api/plans/jobs/{job_id}/approve") in paths
