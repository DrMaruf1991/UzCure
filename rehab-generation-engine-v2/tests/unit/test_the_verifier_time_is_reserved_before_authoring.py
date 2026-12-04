"""The verifier's time is reserved before the author may spend it.

LEDGER LM-17 / E-08: the author's deadline was everything that remained of the
generation (candidate_pipeline._author -> budget_for(remaining_job_seconds=
remaining)), so a long authoring call could leave the mandatory verification
unfundable and lose every paid call before it. The author now stops short of
VERIFY_RESERVE_SECONDS (slowest recorded verification, rounded up) beyond the
finalization reserve every call keeps (dispatch_budget.STAGE_RESERVE_SECONDS).
"""

from __future__ import annotations

import asyncio
import time

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.dispatch_budget import (
    GENERATION_FINALIZATION_RESERVE_SECONDS,
    generation_seconds_remaining,
    stage_reserve_seconds,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_final_plan_contract import CASE


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def test_the_author_deadline_leaves_the_verifier_its_reserve():
    seen = {}

    def author(req, value):
        seen["deadline"] = req.deadline_s
        seen["remaining"] = generation_seconds_remaining(req.generation_deadline_monotonic)
        return candidate_hooks.author(req, value)

    # A fresh attempt (decision D-1, 240 s): the assessment keeps the author's
    # and the verifier's reserves; the author keeps the verifier's.
    from app.features.plan_generation.application.dispatch_budget import GENERATION_DEADLINE_SECONDS
    deadline = time.monotonic() + GENERATION_DEADLINE_SECONDS

    async def no_sleep(_):
        pass

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author})
    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep, generation_deadline_monotonic=deadline),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
        generation_deadline_monotonic=deadline,
    )
    asyncio.run(pipe.run(case_text=CASE, target_language="en", source_ids=["case_history"]))
    # `remaining` already excludes the finalization reserve
    # (generation_seconds_remaining); the verifier's reserve is kept on top.
    assert GENERATION_FINALIZATION_RESERVE_SECONDS > 0
    reserve = stage_reserve_seconds("author_grounded_rehabilitation_plan", seen["remaining"])
    assert reserve > 0
    assert seen["deadline"] == pytest.approx(seen["remaining"] - reserve, abs=1.0), seen
