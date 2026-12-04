"""An admitted experiment does not retain eligibility after its server grant changes."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.application.approval_use_case import ApprovePlanUseCase
from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind, TenancyViolation
from app.features.plan_generation.jobs import worker
from app.models.plan_generation_job import PlanGenerationJob
from tests._reference_rows import seed
from tests.fixture_schema import create_tables
from tests.features.plan_generation.contract.scenarios import SCENARIOS
from tests.features.plan_generation.contract.test_readiness_is_the_approve_gate import _Jobs, _Writer, _job
from tests.features.plan_generation.jobs.test_worker import (
    _patch_repo, _patch_session, fake_job_repo,  # noqa: F401 - fixture
)

CASES = [
    ("single_llm", "staging", "166", 166, True),
    ("single_llm", "staging", "166", 1, False),
    ("single_llm", "staging", "", 166, False),
    ("single_llm", "production", "166", 166, False),
    ("single_llm", "test", "166", 166, False),
    ("three_stage", "production", "", 1, True),
    (None, "test", "", 1, True),
]


def _settings(monkeypatch, deployment, allowed):
    monkeypatch.setenv("DEPLOYMENT_CLASS", deployment)
    settings = SimpleNamespace(PLAN_GENERATION_EXPERIMENT_PATIENT_IDS=allowed)
    monkeypatch.setattr("app.features.plan_generation.settings.get_plan_v2_settings", lambda: settings)
    monkeypatch.setattr(worker, "get_plan_v2_settings", lambda: settings)


@pytest.mark.parametrize("strategy,deployment,allowed,patient,permitted", CASES)
def test_approval_rechecks_the_durable_jobs_current_experiment_eligibility(
    monkeypatch, strategy, deployment, allowed, patient, permitted,
):
    _settings(monkeypatch, deployment, allowed)
    scenario = next(s for s in SCENARIOS if s.name == "approvable")
    job = _job(scenario)
    job.generation_strategy, job.patient_id = strategy, patient
    jobs = _Jobs(job)
    jobs.claims = 0

    async def claim(**kwargs):
        jobs.claims += 1
        return True

    jobs.claim_for_approval = claim
    master = job.result["__meta"]["artifact"]["clinical_master"]["revision"]
    decision = ApprovalDecision(job_id="job-1", doctor_id=7, clinic_id=11,
                                kind=ApprovalDecisionKind.APPROVE, expected_edit_count=0,
                                expected_master_revision=master)
    use_case = ApprovePlanUseCase(jobs, _Writer())
    if permitted:
        asyncio.run(use_case.execute(decision))
        assert jobs.claims == 1
    else:
        with pytest.raises(TenancyViolation):
            asyncio.run(use_case.execute(decision))
        assert jobs.claims == 0


@pytest.mark.parametrize("strategy,deployment,allowed,patient,permitted", CASES)
def test_worker_rechecks_before_any_case_or_provider_processing(
    monkeypatch, fake_job_repo, strategy, deployment, allowed, patient, permitted,  # noqa: F811
):
    _worker_probe(monkeypatch, fake_job_repo, strategy, deployment, allowed, patient,
                  permitted=permitted, payload_patient=patient)


def test_an_allowlisted_payload_cannot_replace_the_durable_jobs_patient(monkeypatch, fake_job_repo):  # noqa: F811
    _worker_probe(monkeypatch, fake_job_repo, "single_llm", "staging", "166", 1,
                  permitted=False, payload_patient=166)


def _worker_probe(monkeypatch, repo, strategy, deployment, allowed, patient, *, permitted, payload_patient):
    _settings(monkeypatch, deployment, allowed)
    _patch_session(monkeypatch)
    _patch_repo(monkeypatch, repo)
    engine = sa.create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_tables(engine, PlanGenerationJob)
    factory = sessionmaker(bind=engine)
    payload = {"doctor_id": 7, "clinic_id": 11, "patient_id": payload_patient,
               "case_history_text": "synthetic source context " * 4,
               **({"generation_strategy": strategy} if strategy else {})}
    with factory() as session:
        seed(session, users=[7], patients=[(patient, 11)])
        session.add(PlanGenerationJob(id="eligibility-job", doctor_id=7, clinic_id=11,
                                      patient_id=patient, request_payload=payload,
                                      generation_strategy=strategy, request_hash="eligibility", status="queued"))
        session.commit()
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(worker, "_claimed_attempt_no", AsyncMock(return_value=1))
    monkeypatch.setattr(worker, "_heartbeat_loop", AsyncMock())
    monkeypatch.setattr(worker, "audit_failure", AsyncMock())
    monkeypatch.setattr(worker, "_record_terminal_failure", lambda **kwargs: None)
    monkeypatch.setattr(worker, "_canonical_usage_if_claim_current", lambda *a, **k: {"legacy_ambiguous_calls": 0})
    reached = []

    def case_processing(command):
        reached.append(command.patient_id)
        raise asyncio.CancelledError("probe stops before case/provider processing")

    monkeypatch.setattr(worker, "_verified_snapshot_sources", case_processing)
    try:
        try:
            asyncio.run(worker._run_job_inner(job_id="eligibility-job", payload=payload))
        except asyncio.CancelledError:
            pass
        assert bool(reached) is permitted
        failed = [call for call in repo.calls if call[0] == "mark_failed"]
        if permitted:
            assert failed == []
        else:
            assert len(failed) == 1 and failed[0][2] == "TENANCY_VIOLATION"
    finally:
        engine.dispose()
