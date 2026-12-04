"""A generated plan reaches the patient only after the doctor reviews and confirms it.

Owner decision 2026-10-09: there is no patient consent-for-AI gate ("remove that ... the doctor will
confirm after reviewing the plan"). The doctor's confirmation IS the safety gate, so this invariant is
asserted end to end, in both directions, through the real HTTP routes on PostgreSQL:

1. Generated, not reviewed: the plan exists only as the doctor's generation job. As the patient, no
   patient-reachable read returns any of its content, and the job routes refuse the patient.
2. Approved by the doctor, not yet sent: still invisible to the patient on every read.
3. Delivered by the doctor: the patient now receives it (the plan, its exercises, its id).

"Content" is checked by marker, not by field: the plan's exercise names, registry ids and diagnosis
must not appear in any patient response body before delivery, whatever field might carry them. Every
probed path is first proven to be a routed endpoint, so a renamed route cannot make the sweep vacuous.

The FHIR gateway (flag `fhir_endpoints`, on here) is part of the sweep: before 2026-10-09 its patient
branch applied ownership only (app/api/endpoints/fhir.py get_fhir_careplan / search_fhir_careplans /
search_fhir_conditions), so a validated or approved-undelivered plan reached the patient there.
"""

from __future__ import annotations

from tests.features.plan_generation.api.current_plan_fixture import review_fields
import json
import os
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, require_verified_doctor
from app.main import app
from tests.features.plan_generation.api import test_approval as approval

_disable_rate_limit = approval._disable_rate_limit
_seed_fk_targets = approval._seed_fk_targets
client = approval.client
db_session = approval.db_session

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="the doctor-gate journey requires Postgres",
    ),
]

PATIENT_ID = approval._TEST_PATIENT_ID
# What the generated plan says (tests/features/plan_generation/api/test_approval.py::_synthetic_plan).
MARKERS = ("Quad sets", "Heel slides", "ORTHO_KNEE_QUADSET_001", "ORTHO_KNEE_HEELSLIDE_002",
           "Stage K test diagnosis")


def _patient_subject():
    # The seeded patient row (id 1) belongs to user 7; a patient-role identity with that id is it.
    return SimpleNamespace(id=approval._TEST_DOCTOR_ID, user_id=approval._TEST_DOCTOR_ID, role="patient",
                           is_active=True, phone_verified=True)


def _as_patient():
    # The approval `client` fixture also overrides the (memoized) verified-doctor dependency; a patient
    # request must meet the real one, or every doctor-only route would answer the patient as a doctor.
    app.dependency_overrides.pop(require_verified_doctor(), None)
    app.dependency_overrides[get_current_user] = _patient_subject


def _as_doctor():
    doctor = approval._FakeUser()
    app.dependency_overrides[get_current_user] = lambda: doctor
    app.dependency_overrides[require_verified_doctor()] = lambda: doctor


_TEMPLATES: list[tuple[str, re.Pattern]] = []


def _routed(method: str, path: str) -> bool:
    if not _TEMPLATES:
        for template, item in app.openapi()["paths"].items():
            parts = re.split(r"(\{[^/]+\})", template)
            pattern = re.compile(
                "^" + "".join("[^/]+" if part.startswith("{") else re.escape(part) for part in parts) + "$"
            )
            for verb in item:
                _TEMPLATES.append((verb.upper(), pattern))
    bare = path.split("?", 1)[0]
    return any(verb == method and pattern.match(bare) for verb, pattern in _TEMPLATES)


def _reads(plan_id: int | None, job_id: str) -> list[tuple[str, str]]:
    reads = [
        ("GET", "/api/plans/my"), ("GET", "/api/plans/my/current"), ("GET", "/api/plans/my/active"),
        ("GET", "/api/patient/plan"), ("GET", "/api/patient/exercises"), ("GET", "/api/patient/home"),
        ("GET", "/api/patient/progress"), ("GET", "/api/patient/upcoming"), ("GET", "/api/exercises/my"),
        ("GET", "/api/dashboard/today"), ("GET", "/api/dashboard/preview"), ("GET", "/api/dashboard/window"),
        ("GET", "/api/dashboard/phases"), ("GET", "/api/dashboard/progress"),
        ("GET", "/api/patient/education"), ("GET", "/api/patient/documents"),
        ("GET", "/api/patient/documents/summary"), ("GET", "/api/patient/notifications"),
        ("GET", "/api/patient/learning/cards"), ("GET", "/api/plans/today"), ("GET", "/api/tasks/today"),
        ("GET", "/api/sessions/today"), ("GET", "/api/notifications/"),
        ("GET", f"/api/fhir/CarePlan?patient={PATIENT_ID}"), ("GET", f"/api/fhir/Condition?patient={PATIENT_ID}"),
        ("GET", f"/api/plans/patient/{PATIENT_ID}"), ("GET", f"/api/plans/episodes/patient/{PATIENT_ID}"),
        ("GET", f"/api/plans/job-receipts/{PATIENT_ID}"),
        ("GET", f"/api/plans/jobs/{job_id}"), ("GET", f"/api/plans/jobs/{job_id}/patient-preview"),
        ("GET", f"/api/plans/jobs/{job_id}/original"), ("GET", f"/api/plans/jobs/{job_id}/case-input"),
        ("GET", f"/api/plans/jobs/{job_id}/activation"),
    ]
    if plan_id is not None:
        reads += [
            ("GET", f"/api/plans/{plan_id}/full"), ("GET", f"/api/plans/{plan_id}/clinical-summary"),
            ("GET", f"/api/plans/{plan_id}/schedule-status"), ("GET", f"/api/plans/{plan_id}/delivery"),
            ("GET", f"/api/plans/today?plan_id={plan_id}"), ("GET", f"/api/plans/today/status?plan_id={plan_id}"),
            ("GET", f"/api/fhir/CarePlan/{plan_id}"), ("GET", f"/api/plan-exercises/plan/{plan_id}/exercises"),
            ("GET", f"/api/plans/feedback/history/{plan_id}"),
        ]
    return reads


# Reads the web API retired (S4: the legacy /api/plan-approval lifecycle answers 410 to every
# caller and holds no session). They are out of the schema, so `_routed` cannot list them; each
# is still requested and must answer 410, so a retired read can neither leak nor come back unseen.
_RETIRED_READS = (("GET", f"/api/plan-approval/versions/{PATIENT_ID}"),)


def _sweep(http: TestClient, plan_id: int | None, job_id: str) -> dict[str, tuple[int, str]]:
    _as_patient()
    seen = {}
    for method, path in _reads(plan_id, job_id):
        assert _routed(method, path), f"{method} {path} is not a routed endpoint: the sweep would be vacuous"
        reply = http.request(method, path)
        seen[f"{method} {path}"] = (reply.status_code, reply.text)
    for method, path in _RETIRED_READS:
        reply = http.request(method, path)
        assert reply.status_code == 410, f"{method} {path} answered {reply.status_code}: a retired read is back"
        seen[f"{method} {path}"] = (reply.status_code, reply.text)
    return seen


def _leaks(seen: dict[str, tuple[int, str]]) -> list[str]:
    return [
        f"{call} -> {status}: {[m for m in MARKERS if m in body]}"
        for call, (status, body) in seen.items()
        if any(marker in body for marker in MARKERS)
    ]


def _refused(seen: dict[str, tuple[int, str]], prefix: str) -> list[str]:
    # A route the patient may not use at all answers 401/403/404, never 2xx.
    return [f"{call} -> {status}" for call, (status, _) in seen.items()
            if call.startswith(prefix) and 200 <= status < 300]


def test_a_generated_plan_is_invisible_to_the_patient_until_the_doctor_confirms_and_sends_it(
    client, db_session, monkeypatch
):
    monkeypatch.setenv("FEATURE_FLAG_FHIR_ENDPOINTS", "true")
    job_id = approval._seed_current_job(db_session)  # four current presentations: the approval gate must pass on content, not be bypassed
    try:
        # 1. Generated, awaiting the doctor: nothing of it reaches the patient.
        before = _sweep(client, None, job_id)
        leaks = _leaks(before)
        assert not leaks, ["a generated, unreviewed plan reached the patient", *leaks]
        assert _refused(before, f"GET /api/plans/jobs/{job_id}") == [], "the patient opened the job"

        # 2. The doctor approves: still not sent, still invisible.
        _as_doctor()
        approved = client.post(f"/api/plans/jobs/{job_id}/approve",
                               json={**review_fields(client, job_id), "expected_edit_count": 0})
        assert approved.status_code == 201, approved.text
        plan_id = approved.json()["plan_id"]
        held = _sweep(client, plan_id, job_id)
        leaks = _leaks(held)
        assert not leaks, ["an approved plan reached the patient before the doctor sent it", *leaks]
        assert held[f"GET /api/fhir/CarePlan/{plan_id}"][0] in (403, 404), held[f"GET /api/fhir/CarePlan/{plan_id}"]

        # 3. The doctor delivers: the patient now receives the plan, by id and by content.
        _as_doctor()
        assert client.post(f"/api/plans/{plan_id}/deliver").status_code == 200
        after = _sweep(client, plan_id, job_id)
        status, body = after["GET /api/plans/my/current"]
        assert status == 200 and (json.loads(body).get("plan") or {}).get("plan_id") == plan_id, body
        for call in ("GET /api/patient/exercises", "GET /api/patient/plan", f"GET /api/fhir/CarePlan/{plan_id}"):
            status, body = after[call]
            assert status == 200, (call, body[:300])
        exercises = after["GET /api/patient/exercises"][1]
        assert "Quad sets" in exercises or "ORTHO_KNEE_QUADSET_001" in exercises, exercises[:500]
        assert _refused(after, f"GET /api/plans/jobs/{job_id}") == [], "the patient opened the job"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        approval._cleanup_job(db_session, job_id)
