"""Every stage the Progression Tool shows is a boundary the backend actually reports (OB-2, CB§7, H1-N5, CAP).

L1 §20: two of the ten progression substates of the old screen ("Resolving
Instructions", "Preparing Monitoring/Safety") had no backend stage, so the
dial painted work nothing had done. The v2 contract is ten-clinical-stages/v1
(clinical_stages.CLINICAL_STAGE_ORDER), read by the web client as
`clinical_stages` (clinical-progress-stages.ts lists exactly these ids). This
runs the real three-layer pipeline (recorded-style provider answers, no
network) and the real durable projection, and requires that each of the ten
is reported as a boundary in order, and that a successful run ends with all
ten done; no stage is ever synthesized from time or status.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure.clinical_stages import (
    CLINICAL_STAGE_ORDER,
    CONTRACT_VERSION,
    OPTIONAL_STAGE_ORDER,
    advance_clinical_stage,
    clinical_stages,
    finish_clinical_stage,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.models.plan_generation_event import PlanGenerationEvent
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_final_plan_contract import BENCH_POLICY_PAYLOAD, CASE
from tests.fixture_schema import create_tables

# The worker reports this one after the pipeline returns (jobs/worker.py).
WORKER_REPORTED = {"prepare_review"}


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _reported_steps() -> list[str]:
    steps: list[str] = []

    async def report(step, *args, **kwargs):
        steps.append(str(step))

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(SchemaDrivenProvider(hooks=candidate_hooks.HOOKS), sleep=no_sleep),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipe.run(case_text=CASE, target_language="en", source_ids=["case_history"], report_progress=report)
    )
    assert outcome.disposition == "PROCEED", outcome.findings
    return steps


def test_the_contract_has_ten_stages_and_names_its_version():
    assert CONTRACT_VERSION == "ten-clinical-stages/v1"
    assert len(CLINICAL_STAGE_ORDER) == len(set(CLINICAL_STAGE_ORDER)) == 10


def test_a_real_run_reports_every_pipeline_stage_in_order():
    steps = _reported_steps()
    boundaries = [step for step in steps if step in CLINICAL_STAGE_ORDER]
    expected = [stage for stage in CLINICAL_STAGE_ORDER if stage not in WORKER_REPORTED]
    unreported = [stage for stage in expected if stage not in boundaries]
    assert not unreported, f"stages the screen shows that the pipeline never reports: {unreported}"
    first_seen = sorted(set(boundaries), key=boundaries.index)
    assert first_seen == expected, first_seen


def test_the_reported_boundaries_project_to_ten_completed_stages():
    engine = create_engine("sqlite://")
    create_tables(engine, PlanGenerationEvent)
    with Session(engine) as db:
        for step in _reported_steps() + sorted(WORKER_REPORTED):
            if step in CLINICAL_STAGE_ORDER or step in OPTIONAL_STAGE_ORDER:
                advance_clinical_stage(db, "job", step)
                db.commit()
        finish_clinical_stage(db, "job", "succeeded")
        db.commit()
        rows = [row for row in clinical_stages(db, "job") if row["id"] in CLINICAL_STAGE_ORDER]
    engine.dispose()
    assert [row["id"] for row in rows] == list(CLINICAL_STAGE_ORDER)
    assert all(row["state"] == "done" and row["started_at"] and row["completed_at"] for row in rows), rows
