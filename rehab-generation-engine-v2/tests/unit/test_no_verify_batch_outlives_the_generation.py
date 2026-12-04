"""No verification call can run past the one generation deadline.

LEDGER HX FA F3 / H1 Graph3: staging d80a9ca7 billed sibling verification
batches for 8.5 minutes after the job had died: each batch ran to its own end
(asyncio.gather, no gather_or_cancel) under a per-stage deadline unrelated to
the job's. In v2 every physical call is bound to what remains of the one
generation deadline (CandidateRecoveryProvider -> bind_to_generation_deadline).

Under the three-call contract (owner, 2026-10-09) VERIFY is one request, never
batches: a plan of 200 claims (beyond the old 120-claim batch size) is judged in
one call, and that call's dispatched deadline must not exceed the generation
time remaining when it was sent, which is what stops a hung verifier at the
generation's end rather than its own.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from app.features.plan_generation.application import dispatch_budget
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_final_plan_contract import CASE


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 200)


def test_the_one_verification_call_is_bound_to_the_generation_remaining():
    seen = []

    def verify(req, value):
        if req.generation_stage == "verify_complete_artifact":
            remaining = dispatch_budget.generation_seconds_remaining(req.generation_deadline_monotonic)
            seen.append((req.deadline_s, remaining))
        return candidate_hooks.verify(req, value)

    from app.features.plan_generation.application.dispatch_budget import GENERATION_DEADLINE_SECONDS
    deadline = time.monotonic() + GENERATION_DEADLINE_SECONDS  # the worker's one generation deadline

    async def no_sleep(_):
        pass

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep, generation_deadline_monotonic=deadline),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
        generation_deadline_monotonic=deadline,
    )
    asyncio.run(pipe.run(case_text=CASE, target_language="en", source_ids=["case_history"]))
    assert len(seen) == 1, "200 claims are one verification request"
    [(deadline_s, remaining)] = seen
    assert remaining is not None, "the call carries the generation deadline"
    assert deadline_s <= remaining + 1.0, (deadline_s, remaining)
