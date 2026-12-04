"""Candidate-policy retrieval choices and the actual worker/storage/read path."""

import asyncio
import json
from pathlib import Path

import pytest

from app.features.plan_generation.api.routes import _clinical_result_view
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_runner import candidate_safety_meta
from app.features.plan_generation.application.ports import GenerationOutcome
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.worker import _outcome_to_result
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.models.plan_generation_job import PlanGenerationJob
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.features.plan_generation.jobs.test_worker import _good_plan
from tests.unit.test_registry_gaps_follow_job_commit import db as db
from tests.unit.test_registry_gaps_follow_job_commit import job

POLICY = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "policy_bundles/uzcure-rehab-policy-2026-10-01.candidate.json"
    ).read_text(encoding="utf-8")
)


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
@pytest.mark.parametrize("has_gap", [False, True])
def test_october_registry_covered_case_uses_zero_external_calls_and_gap_is_retained(
    monkeypatch, language, has_gap
):
    # Controlled assessment result tests policy execution, not a live LLM choice.
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        if not has_gap:
            value["evidence_queries"] = []
        return value

    provider = SchemaDrivenProvider(
        hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess}
    )
    evidence = BenchEvidence()
    registry = BenchExerciseRepo()
    outcome = asyncio.run(
        CandidatePipeline(
            llm=provider,
            evidence_retriever=evidence,
            exercise_repo=registry,
            policy=bundle_from_payload(POLICY),
            provider_name="openai",
        ).run(
            case_text="Stable adult after knee surgery. Walking with a frame.",
            target_language=language,
            source_ids=["case_history"],
        )
    )
    assert outcome.disposition == "PROCEED", outcome.failure
    assert outcome.registry_offered > 0
    assert len(outcome.logical_stages) == outcome.physical_calls == 3
    assert len(evidence.retrievals) == (1 if has_gap else 0)
    if has_gap:
        assert all(query.status == "REQUIRED" for query in evidence.retrievals)
    else:
        # Call 1 asked nothing (evidence.retrievals above); the one physical search is the
        # exercise need's conditional question (owner retrieval contract 2026-10-13).
        assert outcome.evidence_retrievals == 1
        assert [q.query_id for q in evidence.need_retrievals] == ["gap:need-exercise"]


def test_http_accounting_survives_worker_persistence_and_doctor_projection(db, monkeypatch):
    # Notification delivery is outside this storage/read projection boundary.
    monkeypatch.setattr("app.services.generation_notifications.queue_completion_notices", lambda *a, **k: True)
    from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome

    candidate = CandidateOutcome(disposition="PROCEED", artifact={})
    candidate.evidence_query_audit = [dict(kind="probe", ordinal=i) for i in range(75)] + [
        dict(
            kind="pubmed_dispatch",
            http_requests=[
                dict(request_id="http-one", attempt=1, endpoint="esearch.fcgi", http_status=429),
                dict(request_id="http-two", attempt=2, endpoint="esearch.fcgi", http_status=200),
            ],
        )
    ]
    safety = candidate_safety_meta(candidate)
    outcome = GenerationOutcome(
        plan=_good_plan(),
        llm_input_tokens=0,
        llm_output_tokens=0,
        llm_cache_read_tokens=0,
        llm_latency_ms=0,
        estimated_cost_usd=0,
        ai_suggested_exercise_count=0,
        safety_meta=safety,
    )
    result = _outcome_to_result(outcome)
    row = job(db)
    assert asyncio.run(
        SqlJobRepo(db).mark_succeeded(job_id=row.id, worker_id="owner", result=result)
    )
    db.expire_all()
    stored = db.get(PlanGenerationJob, row.id).result_json
    assert stored["__meta"]["safety"]["evidence_query_audit"] == candidate.evidence_query_audit
    doctor = _clinical_result_view(stored)
    # The per-query audit is the operators' (stored above); no screen reads it,
    # so the doctor's read carries its HTTP accounting, not the list (L-18).
    assert "evidence_query_audit" not in doctor["__meta"]["safety"]
    for key in (
        "evidence_ncbi_http_requests",
        "evidence_ncbi_http_retries",
        "evidence_ncbi_http_429s",
        "evidence_ncbi_http_accounting_complete",
    ):
        assert doctor["__meta"]["safety"][key] == safety[key]
    assert doctor["__meta"]["safety"]["evidence_ncbi_http_requests"] == 2
    assert "model" not in doctor["__meta"]
