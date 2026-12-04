"""A04-3 and C4-8: the local fixture provider bills nothing and answers recheck.

A04-3: a RECORDED answer kept the historical `estimated_cost_usd` of the live
call it was exported from (e.g. USD 0.50) and was not marked replayed, so a
local fixture run added real-looking spend to every spend figure. Synthesised
answers were already zero ("a local run must not add a cent").

C4-8: `_CANDIDATE_ANSWERS` had assess, author, verify and repair but no answer
for `recheck_repaired_artifact_paths`, the bounded recheck inside logical call 3,
so a local run that reached a repair died with "local fixture has no answer".
The recheck is sent with the verify schema and payload (pipeline/verification.py
`one()`), so it is answered the way verify is.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

from jsonschema import Draft202012Validator

from app.features.plan_generation.application import spend_ledger
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.infrastructure.fixture_provider import (
    FixtureEvidenceRetriever,
    FixtureLLMProvider,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchExerciseRepo, bench_pool


class _Capturing(FixtureLLMProvider):
    def __init__(self):
        super().__init__()
        self.requests: list[LLMRequest] = []

    async def call_with_tool(self, req):
        self.requests.append(req)
        return await super().call_with_tool(req)


async def _no_sleep(_):
    pass


def _verify_request() -> LLMRequest:
    provider = _Capturing()
    pipeline = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=_no_sleep),
        evidence_retriever=FixtureEvidenceRetriever(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    asyncio.run(
        pipeline.run(
            case_text="Adult after knee surgery. Walking with a frame and clinically stable.",
            target_language="en",
            source_ids=["case_history"],
        )
    )
    return next(r for r in provider.requests if r.generation_stage == "verify_complete_artifact")


def test_the_fixture_answers_the_bounded_recheck_with_a_schema_valid_verdict_set():
    verify = _verify_request()
    recheck = replace(verify, generation_stage="recheck_repaired_artifact_paths")

    answer = asyncio.run(FixtureLLMProvider().call_with_tool(recheck))

    assert not list(Draft202012Validator(recheck.tool_schema).iter_errors(answer.tool_input))
    claims = json.loads(recheck.user_message)["claims"]
    assert [v["claim_path"] for v in answer.tool_input["verdicts"]] == [
        c["claim_path"] for c in claims
    ]


def test_a_recorded_fixture_answer_adds_nothing_to_spend(tmp_path: Path):
    schema = {
        "type": "object",
        "required": ["facts"],
        "properties": {"facts": {"type": "array", "items": {"type": "string"}}},
    }
    (tmp_path / "recording.json").write_text(
        json.dumps(
            {
                "calls": [
                    {
                        "stage": "assess_patient_context",
                        "prompt_sha": "*",
                        "outcome": "completed",
                        "response_json": {"facts": ["recorded"]},
                        "input_tokens": 12000,
                        "output_tokens": 3000,
                        "estimated_cost_usd": 0.5,
                        "model": "gpt-5.6-luna",
                        "provider": "openai",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    provider = FixtureLLMProvider(fixture_dir=str(tmp_path))
    request = LLMRequest(
        system=[], user_message="{}", tool_schema=schema, tool_name="assess",
        generation_stage="assess_patient_context",
    )

    token = spend_ledger._CALLS.set([])
    try:
        answer = asyncio.run(provider.call_with_tool(request))
        spend_ledger.record(answer, generation_stage="assess_patient_context")
        totals = spend_ledger.totals()
    finally:
        spend_ledger._CALLS.reset(token)

    assert answer.tool_input == {"facts": ["recorded"]}
    assert answer.estimated_cost_usd == 0.0
    assert answer.provider == "local-fixture"
    assert totals["estimated_cost_usd"] == 0.0
