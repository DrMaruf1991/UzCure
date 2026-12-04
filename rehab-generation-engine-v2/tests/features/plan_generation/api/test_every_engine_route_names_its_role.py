"""Every route the engine serves requires a verified doctor, or checks access per record (OP-8).

OP-8 (old backend): the pipeline-health routes accepted any logged-in role.
v2 serves no pipeline-health route; its operator telemetry stays in the
database. This inventory pins that every route on the engine's router depends
on require_verified_doctor(), except the demonstration-video content route,
which authenticates with get_current_user and authorises each asset itself
(patient assignment, then the owning doctor or the patient), so a patient can
play a video from their own plan.
"""

from __future__ import annotations

from fastapi.routing import APIRoute

from app.api.deps import require_verified_doctor
from app.features.plan_generation.api.routes import router

# Playback handles (media_playback.py): issuance authenticates with get_current_user
# and runs the same per-asset authorization as the content route; the handle read
# authenticates the same live session cookie and re-authorizes every request.
PER_RECORD_ACCESS = {
    ("GET", "/jobs/{job_id}/media/{asset_id}/content"),
    ("HEAD", "/jobs/{job_id}/media/{asset_id}/content"),
    ("POST", "/jobs/{job_id}/media/{asset_id}/playback"),
    ("GET", "/media/playback/{handle}"),
    ("HEAD", "/media/playback/{handle}"),
}


def _dependency_calls(route: APIRoute) -> set:
    calls, stack = set(), list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        calls.add(dep.call)
        stack.extend(dep.dependencies)
    return calls


def test_no_route_serves_pipeline_health():
    paths = [route.path for route in router.routes if isinstance(route, APIRoute)]
    assert not [p for p in paths if "health" in p.lower() or "pipeline" in p.lower()], paths


def test_every_route_requires_a_verified_doctor_or_checks_each_record():
    doctor = require_verified_doctor()
    open_routes = []
    for route in router.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in route.methods:
            if (method, route.path) in PER_RECORD_ACCESS:
                continue
            if doctor not in _dependency_calls(route):
                open_routes.append((method, route.path))
    assert open_routes == [], f"routes any logged-in role may call: {open_routes}"
