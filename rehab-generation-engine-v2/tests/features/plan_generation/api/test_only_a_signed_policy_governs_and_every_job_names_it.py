"""Outside development only a signed bundle governs generation, and every job names it (CF-1).

Decision (ledger/decisions.md, CF-1, C8-1, F9, F14, OM-102, TD6): v2 refuses an
unsigned/draft policy bundle outside ENVIRONMENT=development and records the
bundle hash and version on every job.

Before: configured_policy accepted an unsigned draft under "local" as well,
and under any casing of the development labels; and no job recorded the
policy it was admitted under (the hash reached only a succeeded result's
`__meta` and the encrypted checkpoint), so a held, failed or cancelled job
could not say which policy graded it.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features.plan_generation.infrastructure import configured_policy
from app.features.plan_generation.policy.bundle import PolicyBundleError, bundle_from_payload

ROOT = Path(__file__).resolve().parents[4] / "policy_bundles"
DRAFT = (ROOT / "uzcure-rehab-policy-2026-10-03.staging.json").read_text(encoding="utf-8")
SIGNED = (ROOT / "uzcure-rehab-policy-2026-10-01.candidate.json").read_text(encoding="utf-8")


@pytest.fixture
def policy(monkeypatch):
    from app.features.plan_generation.settings import get_plan_v2_settings

    settings = get_plan_v2_settings()

    def use(bundle: str, approved_hash: str = "") -> None:
        monkeypatch.setattr(settings, "PLAN_V3_POLICY_BUNDLE", bundle, raising=False)
        monkeypatch.setattr(settings, "PLAN_V3_APPROVED_POLICY_HASH", approved_hash, raising=False)

    return use


# REWRITTEN (S1/ENV-1, 2026-10-11): these parametrised the ENVIRONMENT label.
# Staging's label is "development" (staging-probes/S1-engine/before.txt) and it
# ran this exact DRAFT (hash 9a6f509c); the label rule admitted it there. The
# decision is the declared DEPLOYMENT_CLASS; None is a process that declares
# none (treated as real). The label is held at "development" throughout.
@pytest.mark.parametrize("declared", ["staging", "production", None])
def test_a_draft_bundle_governs_nothing_in_a_real_deployment(policy, monkeypatch, declared):
    policy(DRAFT)
    monkeypatch.setenv("ENVIRONMENT", "development")
    if declared is None:
        monkeypatch.delenv("DEPLOYMENT_CLASS", raising=False)
    else:
        monkeypatch.setenv("DEPLOYMENT_CLASS", declared)
    with pytest.raises((PolicyBundleError, RuntimeError)):
        configured_policy.load_configured_policy()


@pytest.mark.parametrize("declared", ["local", "test"])
def test_local_and_the_test_harness_may_evaluate_a_draft(policy, monkeypatch, declared):
    policy(DRAFT)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DEPLOYMENT_CLASS", declared)
    assert configured_policy.load_configured_policy().policy_version.endswith("staging-draft")


def test_a_signed_bundle_with_its_approved_hash_governs_staging(policy, monkeypatch):
    signed_hash = bundle_from_payload(json.loads(SIGNED)).policy_hash()
    policy(SIGNED, signed_hash)
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")
    assert configured_policy.admitted_policy_identity() == {
        "policy_version": "uzcure-rehab-policy/2026-10-01.1",
        "policy_hash": signed_hash,
    }


def test_every_new_job_records_the_policy_it_was_admitted_under(monkeypatch):
    """Through POST /api/plans/jobs: the payload the job is created with."""
    from app.api.deps import get_current_clinic_id, require_verified_doctor
    from app.db.database import get_db
    from app.features.plan_generation.api import routes
    from app.features.plan_generation.domain import GeneratePlanCommand
    from app.features.plan_generation.infrastructure.request_receipts import EnqueuedSubmission

    captured: dict = {}

    async def enqueue_submission(db, *, prepare_payload, **_):
        payload, request_hash = await prepare_payload()
        captured.update(payload=payload, request_hash=request_hash)
        return EnqueuedSubmission("job-1", True, payload=payload)

    async def no_snapshot(*_, **__):
        return {}

    monkeypatch.setattr(routes, "enqueue_submission", enqueue_submission)
    monkeypatch.setattr(routes, "assemble_patient360_snapshot", no_snapshot)
    monkeypatch.setattr(routes, "assert_patient_access", lambda *a, **k: None)
    monkeypatch.setattr(routes, "schedule_job", lambda job_id, payload: None)
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/plans")
    app.dependency_overrides[get_db] = lambda: SimpleNamespace(query=None)
    app.dependency_overrides[require_verified_doctor()] = lambda: SimpleNamespace(id=7, role="doctor")
    app.dependency_overrides[get_current_clinic_id] = lambda: 11
    history = " ".join(["Sixty-eight year old man after right knee arthroplasty, walking with a cane."] * 2)
    response = TestClient(app).post(
        "/api/plans/jobs", json={"case_history_text": history, "output_language": "en"}
    )
    assert response.status_code == 202, response.text
    bundle = configured_policy.load_configured_policy()
    assert captured["payload"]["policy"] == {
        "policy_version": bundle.policy_version,
        "policy_hash": bundle.policy_hash(),
    }
    # The worker reads the same payload as its command.
    GeneratePlanCommand.model_validate(
        {k: v for k, v in captured["payload"].items() if k != "__trace_context"}
    )
