"""A stop decided after the demonstrations are bound is never stored as a binding failure (ledger OM-92).

Staging job a0ec0a4d (old engine) failed on a required-coverage check, and the job row kept
progress_step `bind_demonstrations`: the last step the pipeline had reported before the
post-verification checks ran, so every forensic reading started from media binding. In v2 the
post-verification checks still run after `report("bind_demonstrations")`
(candidate_pipeline: disclosure contract ~3814, delivered-coverage identity ~3984), and a job that
ended there was failed with that step (status `failed`, progress_step kept by mark_failed).

Since NEVER-FAIL (b9d509f) such a stop is delivered to the doctor as a draft through one funnel
(doctor_draft.deliver_stop_as_draft): the job succeeds, its step is `done`, and the draft's own stop
record names the layer whose content was judged (`verify`) and the kind of stop, not media binding.
The real worker runs the real three-call pipeline here (offline schema-driven answers, no network);
only the post-verification check is made to refuse.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tests.fixture_schema import create_tables

pytestmark = pytest.mark.asyncio


# A self-contained real-worker harness (the shared one in this directory uses APIs newer than the
# NEVER-FAIL funnel, so this file also runs, and fails, on the commit before it).
def _worker_db(monkeypatch, tmp_path):
    import app.models  # noqa: F401 - registers every table on Base.metadata
    from app.core import db_retry
    from app.db import database
    from app.features.plan_generation.jobs import worker
    from app.models.ai_audit_log import AIAuditLog
    from app.models.llm_usage_log import LLMUsageLog
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import AiSuggestedExercise, PlanGenerationJob
    from app.services import generation_notifications

    engine = create_engine(f"sqlite:///{tmp_path / 'om92.db'}", connect_args={"check_same_thread": False})
    create_tables(engine, [
        PlanGenerationJob.__table__, PlanGenerationCall.__table__, PlanGenerationEvent.__table__,
        AiSuggestedExercise.__table__, AIAuditLog.__table__, LLMUsageLog.__table__,
    ])
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0, 0))
    monkeypatch.setattr(generation_notifications, "queue_completion_notices", lambda *a, **k: True)
    return factory


def _wire(monkeypatch, tmp_path):
    from app.features.plan_generation.application import candidate_recovery
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.features.plan_generation.jobs import worker
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider

    factory = _worker_db(monkeypatch, tmp_path)
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    monkeypatch.setattr(candidate_recovery, "_jittered", lambda seconds: 0.0, raising=False)
    leaf = SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS), word="alfa")
    policy = bundle_from_payload({
        **BENCH_POLICY_PAYLOAD,
        "provider_privacy_policies": [
            {**row, "provider": "openai"} for row in BENCH_POLICY_PAYLOAD["provider_privacy_policies"]
        ],
    })
    monkeypatch.setattr(worker, "build_llm_provider", lambda: RecordingLLMProvider(leaf))
    monkeypatch.setattr(worker, "_candidate_policy", lambda: policy)
    monkeypatch.setattr(worker, "build_evidence_retriever", lambda *a, **k: BenchEvidence())
    monkeypatch.setattr(worker, "SqlExerciseRepo", lambda db, *, permission_use=None: BenchExerciseRepo(pool=bench_pool(24)))
    monkeypatch.setattr(worker, "resolve_timeout_budget", lambda: ("bench", (260, 200), "derived"))
    return factory


def _payload():
    from app.features.plan_generation.domain.patient_label_ambiguity import ambiguous_label_keys
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    return {"doctor_id": 1, "clinic_id": 1, "case_history_text": CASE, "output_language": "en",
            "withhold_ambiguous_label_lines": list(ambiguous_label_keys({"case_history": CASE}))}


def _seed(factory, job_id):
    from app.models.plan_generation_job import PlanGenerationJob

    with factory() as s:
        s.add(PlanGenerationJob(id=job_id, doctor_id=1, clinic_id=1, status="queued", progress_step="queued",
                                request_payload=_payload(), request_hash=job_id,
                                created_at=datetime.now(timezone.utc)))
        s.commit()


def _state(factory, job_id):
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    with factory() as s:
        job = s.get(PlanGenerationJob, job_id)
        failed = [e.event_type for e in s.query(PlanGenerationEvent).filter_by(job_id=job_id)
                  if e.to_state == "failed"]
        return SimpleNamespace(status=job.status, step=job.progress_step, error=job.error_code,
                               result=job.result_json or {}, failed_events=failed)


def _refuse_disclosures(monkeypatch):
    from app.features.plan_generation.application import candidate_pipeline

    def refused(*args, **kwargs):
        raise ValueError("a required disclosure source is missing among the claims")

    monkeypatch.setattr(candidate_pipeline, "disclosures_for_delivery", refused)
    return "claim_unverified"


def _refuse_coverage(monkeypatch):
    """The delivered-coverage identity check. It runs under the typed evidence-need contract of the
    live staging policy (evidence_need_contract typed-v1, external_search_mode required_only), set
    here on the worker's own pipeline the way tests/unit/test_evidence_needs_generate_broadly.py does."""
    from dataclasses import replace

    from app.features.plan_generation.application import recommendation_coverage
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from tests.bench import candidate_hooks

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        for query in value["evidence_queries"]:
            query.setdefault("need_state", "CLINICAL_EVIDENCE_GAP")
            query["status"] = "REQUIRED"
        return value

    monkeypatch.setitem(candidate_hooks.HOOKS, "assess_patient_context", assess)
    real_init = CandidatePipeline.__init__

    def typed_init(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        self._execution = replace(self._execution, minimum_evidence=True, explicit_need_states=True)

    monkeypatch.setattr(CandidatePipeline, "__init__", typed_init)
    real = recommendation_coverage.build_coverage

    def unresolved(**kwargs):
        coverage = real(**kwargs)
        coverage["recommendations"].append({
            "requirement_id": "om92", "claim_path": "phases[0].goal", "state": "TECHNICAL_FAILURE",
            "withheld": False, "associated_need_ids": [], "review_dependency": None,
        })
        return coverage

    monkeypatch.setattr(recommendation_coverage, "build_coverage", unresolved)
    return "missing_required_fields"


@pytest.mark.parametrize("refuse", [_refuse_disclosures, _refuse_coverage])
async def test_a_post_verification_stop_is_a_draft_with_its_own_stage(monkeypatch, tmp_path, refuse):
    kind = refuse(monkeypatch)
    factory = _wire(monkeypatch, tmp_path)
    steps: list[str] = []
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo

    real_update = SqlJobRepo.update_progress

    async def recording(self, *, job_id, step, **kw):
        steps.append(step)
        return await real_update(self, job_id=job_id, step=step, **kw)

    monkeypatch.setattr(SqlJobRepo, "update_progress", recording)
    from app.features.plan_generation.jobs import worker

    _seed(factory, "om92")
    await worker._run_job(job_id="om92", payload=_payload())
    final = _state(factory, "om92")
    # Before NEVER-FAIL: ('failed', 'bind_demonstrations', 'CANDIDATE_TECHNICAL_FAILURE:...').
    assert (final.status, final.step) == ("succeeded", "done"), (final.status, final.step, final.error)
    assert final.failed_events == [], final.failed_events
    # The stop happened after binding was reported ...
    assert "bind_demonstrations" in steps
    # ... and the delivered draft names the layer that was judged and the kind of stop.
    draft = ((final.result.get("__meta") or {}).get("artifact") or {}).get("draft") or {}
    assert draft.get("failure") == kind, draft
    assert draft.get("stage") == "verify", draft


@pytest.mark.parametrize("doctor_gated", [False, None, "not-a-doctor-gate"])
async def test_only_an_explicit_doctor_gate_exempts_a_delivered_coverage_failure(monkeypatch, tmp_path, doctor_gated):
    from app.features.plan_generation.application import recommendation_coverage
    from app.features.plan_generation.jobs import worker

    kind = _refuse_coverage(monkeypatch)
    original = recommendation_coverage.build_coverage

    def malformed_exemption(**kwargs):
        coverage = original(**kwargs)
        coverage["recommendations"][-1]["doctor_gated"] = doctor_gated
        return coverage

    monkeypatch.setattr(recommendation_coverage, "build_coverage", malformed_exemption)
    factory = _wire(monkeypatch, tmp_path)
    _seed(factory, "om92-gate")
    await worker._run_job(job_id="om92-gate", payload=_payload())
    final = _state(factory, "om92-gate")
    assert (final.status, final.step) == ("succeeded", "done"), (final.status, final.step, final.error)
    assert final.failed_events == []
    draft = ((final.result.get("__meta") or {}).get("artifact") or {}).get("draft") or {}
    assert draft.get("failure") == kind and draft.get("stage") == "verify", draft
