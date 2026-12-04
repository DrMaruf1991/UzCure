"""Measured visible-output capacity must bound every verification batch."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from app.features.plan_generation.application.candidate_budget import CaseSignal
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.context_estimator import VERIFY_FIXED_VISIBLE, VERIFY_PER_CLAIM_VISIBLE
from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION
from app.features.plan_generation.domain.errors import ToolCallMissingError
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.unit.test_candidate_durable_recovery import no_sleep, response


class CapacityProvider:
    def __init__(self):
        self.requests = []

    async def call_with_tool(self, request):
        self.requests.append(request)
        claims = json.loads(request.user_message)["claims"]
        needed = VERIFY_FIXED_VISIBLE + len(claims) * VERIFY_PER_CLAIM_VISIBLE
        if needed > request.max_output_tokens:
            raise ToolCallMissingError("Injected visible output truncation at measured verdict cost.")
        return replace(response(), tool_input={
            "contract_version": CONTRACT_VERSION, "policy_version": "test-policy",
            "verdicts": [{"claim_path": claim["claim_path"], "verdict": "SUPPORTED",
                          "reason_codes": [], "source_ids": [], "repairable": False} for claim in claims],
        })


@pytest.mark.asyncio
async def test_sixty_distinct_claims_fit_every_batch_without_retry_or_dropped_claims():
    provider = CapacityProvider()
    pipeline = CandidatePipeline(llm=CandidateRecoveryProvider(provider, sleep=no_sleep), evidence_retriever=None,
        exercise_repo=None, policy=bundle_from_payload(BENCH_POLICY_PAYLOAD))
    claims = [{"claim_path": f"reassessment.{index}", "text": f"Distinct statement {index}",
               "provenance": {"grounding_source": "patient_context"}} for index in range(60)]
    verdicts, calls = await pipeline._verify(statements=claims, assessment={}, pack=[],
                                            target_language="en", signal=CaseSignal(claim_count=60))
    assert {row["claim_path"] for row in verdicts} == {row["claim_path"] for row in claims}
    assert len(calls) == len(provider.requests)  # no paid retry of an oversized batch
    assert len(provider.requests) == 1
    assert {req.generation_stage for req in provider.requests} == {"verify_complete_artifact"}
    shared = [json.loads(req.user_message)["shared_context"] for req in provider.requests]
    assert all(item == shared[0] for item in shared)
