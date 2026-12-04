"""A provider call that fails is still a physical call (Codex re-audit 2026-09-05).

The run that died on its first call reported zero physical calls, so the
record understated what was spent and how far the run got.
"""
from __future__ import annotations

import asyncio

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool


class _Dies:
    async def call_with_tool(self, request):
        raise RuntimeError("provider exploded")


class _Mute:
    async def call_with_tool(self, request):
        class R:
            tool_input = None
            input_tokens = 123
            output_tokens = 4
            cache_read_tokens = 0
            latency_ms = 250

        return R()


def _run(provider):
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(4)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    return asyncio.run(
        pipeline.run(case_text="A patient after knee surgery.", target_language="en", source_ids=["src-1"])
    )


def test_a_call_that_raised_is_counted_once():
    outcome = _run(_Dies())
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.physical_calls == 1
    assert outcome.calls[0].logical_stage == "assess_patient_context"


def test_a_call_with_no_structured_output_is_counted_with_its_tokens():
    outcome = _run(_Mute())
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.physical_calls == 1
    assert outcome.calls[0].input_tokens == 123
    assert outcome.calls[0].latency_ms == 250
