"""NEVER-FAIL e9 (owner 2026-10-04; decision OM-5): a deploy mid-job never fails it.

A deploy that changes a prompt, a schema or the policy while a job runs meets
the job's checkpoint under the old contract (CheckpointContractChanged). The
run stopped with CONTRACT_CHANGED, the worker found no transient or operator
class for that code and marked the job FAILED; only the doctor's manual Retry
carried the completed calls forward (job_repo.requeue_for_manual_retry). Now
the job waits like any transient cause, and the wait itself does what the
retry did: every completed call and evidence snapshot is carried forward under
its own request hash (candidate_checkpoint.carry_forward_for_new_contract), so
the next attempt, under the new build, buys only what changed.

The pipeline-to-runner seam is the real bench pipeline; the worker half runs
the real worker, SqlJobRepo and wait mechanics over SQLite.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.features.plan_generation.jobs import worker
from app.features.plan_generation.jobs.ai_service_wait import WAIT_EVENT, WAIT_STEP
from tests.features.plan_generation.jobs.real_worker_harness import (  # noqa: F401
    PAYLOAD,
    RecordedLeaf,
    job_row,
    patch_pipeline,
    real_db,
    seed_job,
)
from tests.fixture_schema import create_tables

OLD, NEW = "contract-of-the-old-build", "contract-of-the-new-build"


async def test_the_pipeline_stops_a_stale_checkpoint_as_contract_changed_for_the_worker(monkeypatch):
    """The seam the worker sees: the runner raises the typed CONTRACT_CHANGED code."""
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from tests.features.plan_generation.jobs.test_retry_resumes_from_the_checkpoint import (
        ContractCheckpoint,
        _bench,
    )

    healthy, authoring_times_out, run = _bench(monkeypatch)
    store = ContractCheckpoint("build-1")
    await run(authoring_times_out, store)
    store.contract = "build-2"
    stale = await run(healthy, store)
    with pytest.raises(Exception) as raised:
        to_generation_outcome(stale, "en")
    assert getattr(raised.value, "code", None) == "CONTRACT_CHANGED"


def _seed_checkpoint(factory, job_id: str) -> None:
    from app.features.plan_generation.infrastructure.checkpoint_entries import _model
    from app.models.plan_generation_job import PlanGenerationJob

    create_tables(factory.kw["bind"], _model())
    with factory() as s:
        row = s.get(PlanGenerationJob, job_id)
        row.candidate_checkpoint_json = {
            "identity": {
                "job_id": job_id, "patient_id": None, "clinic_id": 1, "doctor_id": 1,
                "policy_hash": "p-old", "request_hash": row.request_hash,
                "contract": "candidate-checkpoint/v1", "contract_hash": OLD,
            },
            "entries": {
                "llm:assess_patient_context:aaa": {"state": "complete", "response": {"ok": True}},
                "llm:author_grounded_rehabilitation_plan:bbb": {"state": "failed", "attempts": 1},
                "retry:author_grounded_rehabilitation_plan": {"claimed": True},
                "evidence:q1": {"articles": []},
                "registry:snapshot": {"rows": []},
            },
        }
        s.commit()


def _checkpoint(factory, job_id: str) -> dict:
    from app.models.plan_generation_job import PlanGenerationJob

    with factory() as s:
        return s.get(PlanGenerationJob, job_id).candidate_checkpoint_json


def _wait_events(factory, job_id: str) -> list[dict]:
    from app.models.plan_generation_event import PlanGenerationEvent

    with factory() as s:
        rows = (
            s.query(PlanGenerationEvent.meta)
            .filter(PlanGenerationEvent.job_id == job_id, PlanGenerationEvent.event_type == WAIT_EVENT)
            .all()
        )
    return [dict(meta or {}) for (meta,) in rows]


async def test_a_contract_change_waits_carries_forward_and_is_adopted_by_the_next_attempt(
    real_db, monkeypatch
):
    from app.features.plan_generation.application.candidate_runner import CandidateTechnicalFailure
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        CARRIED_FORWARD_KEY,
        SqlCandidateCheckpoint,
    )

    seed_job(real_db.factory, "deploy")
    _seed_checkpoint(real_db.factory, "deploy")

    async def stale_contract(**_):
        # What run_candidate_generation raises for this stop (test above).
        raise CandidateTechnicalFailure("checkpointed under an older contract", code="CONTRACT_CHANGED")

    patch_pipeline(monkeypatch, RecordedLeaf(), stale_contract)
    await worker._run_job(job_id="deploy", payload=dict(PAYLOAD))

    row = job_row(real_db.factory, "deploy")
    assert row.status == "queued", (row.status, row.error_code)
    assert row.progress_step == WAIT_STEP and row.error_code is None and row.completed_at is None
    events = _wait_events(real_db.factory, "deploy")
    assert events and events[-1]["code"] == "CONTRACT_CHANGED"
    assert events[-1]["checkpoint_carried_forward"] == "CONTRACT_CHANGED" and events[-1]["carried_calls"] == 1

    document = _checkpoint(real_db.factory, "deploy")
    assert set(document["entries"]) == {"llm:assess_patient_context:aaa", "evidence:q1"}
    assert document["identity"][CARRIED_FORWARD_KEY] == OLD
    assert document["identity"]["contract_hash"] is None

    # The next attempt, under the new build, adopts it instead of refusing it.
    store = SqlCandidateCheckpoint(
        subject={"job_id": "deploy", "patient_id": None, "clinic_id": 1, "doctor_id": 1},
        policy_hash="p-new",
        worker_id="w",
    )
    store.contract_hash = NEW
    adopted = store._checked(job_row(real_db.factory, "deploy"), document)
    assert adopted["identity"]["contract_hash"] == NEW
    assert "llm:assess_patient_context:aaa" in adopted["entries"]


def test_contract_changed_is_a_waiting_cause():
    from app.features.plan_generation.jobs.ai_service_wait import is_transient

    assert is_transient("CONTRACT_CHANGED")
