"""Call 3's request: one routing key across jobs, no per-disclosure schema copies, nothing sent twice.

Measured on the 22 verify requests of the recorded staging generations
(2026-10-04): 22 distinct wire schemas and 22 distinct prompt-cache keys while
the instructions were byte-identical in all 22, so no verify or recheck call
ever read the cache (0 of 22, 0 of 5). The schema was a median 27,245
characters, 18,846 of them the complete verdict schema repeated in 20 anyOf
branches - two for every disclosure. The claims repeated every disclosure's
source text (also in shared_context.required_disclosures) and a fixed label
and fixed provenance on every referenced plan leaf.

Verification is unchanged: an ordinary claim still cites only the run's
retained sources, a localization claim rests on its own source only, every
claim path is the submitted one, and the post-response membership gate stays.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from app.features.plan_generation.application.candidate_budget import CaseSignal
from app.features.plan_generation.application.candidate_pipeline import (
    CandidatePipeline,
    with_plan_leaf_claims,
)
from app.features.plan_generation.application.disclosure_localization import (
    disclosure_claims,
    required_disclosures,
)
from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION
from app.features.plan_generation.application.verifier_source_contract import (
    verifier_source_contract,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.features.plan_generation.policy.execution_contract import ExecutionContract
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.unit.test_candidate_durable_recovery import response


def _job(missing: list[str], plan: dict, facts: list[str], queries: list[str]):
    """One synthetic job's verify input: server leaves, localization claims, facts."""
    assessment = {
        "data_quality": {"missing_required_facts": missing, "blocking_missing_facts": []},
        "facts": [{"fact_id": fact} for fact in facts],
        "evidence_queries": [{"query_id": query} for query in queries],
    }
    authored = {
        "localized_disclosures": [
            {"disclosure_id": row["disclosure_id"], "text": "Translated: " + row["source_text"]}
            for row in required_disclosures(assessment)
        ]
    }
    statements = with_plan_leaf_claims([], plan) + disclosure_claims(assessment, authored)
    return assessment, statements, plan


JOB_A = _job(
    ["Allergy history", "Current weight"],
    {"goals": ["Walk 200 m"], "reassessment": ["Week 2 review"]},
    ["fact-01", "fact-02"],
    ["q_walk"],
)
JOB_B = _job(
    ["Blood pressure", "Pain score", "Discharge date", "Medication list"],
    {"goals": ["Climb stairs", "Stand 5 min"], "safety_alerts": ["Stop on chest pain"]},
    ["fact-01", "fact-07", "fact-09"],
    ["q_stairs", "q_balance"],
)


class Recording:
    """Answers every claim SUPPORTED exactly as the strict wire allows."""

    def __init__(self, typed: bool):
        self.requests = []
        self.typed = typed

    async def call_with_tool(self, request):
        self.requests.append(request)
        claims = json.loads(request.user_message)["claims"]
        rows = []
        for claim in claims:
            localization = bool(claim.get("disclosure_source"))
            row = {
                "claim_path": claim["claim_path"],
                "verdict": "SUPPORTED",
                "reason_codes": [],
                "source_ids": [] if localization else ["fact-01"],
                "repairable": False,
            }
            if self.typed:
                row["requirement_state"] = "PATIENT_FACT_MISSING" if localization else "SUPPORTED"
                row["associated_need_ids"] = []
            rows.append(row)
        return replace(
            response(),
            tool_input={"contract_version": CONTRACT_VERSION, "policy_version": "t", "verdicts": rows},
        )


async def _requests(job, *, typed=True):
    """Only the dispatched requests; what the pipeline makes of the answer is not under test."""
    from app.features.plan_generation.application.candidate_pipeline import LayerCallFailed

    try:
        requests, _ = await _verify(job, typed=typed)
    except LayerCallFailed as failure:
        requests = failure.requests
    return requests


async def _verify(job, *, typed=True):
    assessment, statements, plan = job
    provider = Recording(typed)
    pipe = CandidatePipeline(
        llm=provider,
        evidence_retriever=None,
        exercise_repo=None,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
    )
    pipe._execution = ExecutionContract(minimum_evidence=True, explicit_need_states=typed)
    try:
        rows, calls = await pipe._verify(
            statements=statements,
            assessment=assessment,
            pack=[],
            target_language="en",
            signal=CaseSignal(claim_count=len(statements)),
            plan=plan,
        )
    except Exception as failure:
        failure.requests = provider.requests
        raise
    return provider.requests, rows


async def _cache_key(request) -> str:
    """The prompt_cache_key the OpenAI adapter actually sends for this request (no network)."""
    from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
    from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
        _Client,
        _response,
    )

    client = _Client(
        _response({"contract_version": CONTRACT_VERSION, "policy_version": "t", "verdicts": []})
    )
    try:
        await OpenAILLMProvider(client=client, api_key="test").call_with_tool(request)
    except Exception:
        pass  # only the dispatched request is under test, not the synthetic answer
    return client.responses.kwargs["prompt_cache_key"]


@pytest.mark.asyncio
@pytest.mark.parametrize("typed", [True, False])
async def test_two_jobs_share_one_routing_key_for_byte_identical_instructions(typed):
    (first,) = await _requests(JOB_A, typed=typed)
    (second,) = await _requests(JOB_B, typed=typed)
    assert first.system == second.system
    # REWRITTEN (S8): this asserted the two jobs' wire schemas DIFFER (each job's claim
    # paths and sources enumerated) and only the routing key matched. With the schema at
    # the head of the cached prefix that left nothing cacheable: 0 cached tokens on every
    # staging verify call (staging-probes/S8/before.txt). The wire is one schema per stage.
    assert first.tool_schema == second.tool_schema
    assert await _cache_key(first) == await _cache_key(second)


@pytest.mark.parametrize("typed", [True, False])
@pytest.mark.parametrize("disclosures", [1, 4, 9])
def test_localization_claims_share_one_branch_pair_whatever_their_number(typed, disclosures):
    claims = [{"claim_path": "goals.0"}] + [
        {
            "claim_path": f"statements.disclosure_absence_x_{index}",
            "disclosure_source": {"disclosure_id": f"absence_x_{index}"},
        }
        for index in range(disclosures)
    ]
    contract = verifier_source_contract(
        claims, ["fact-01", "12345678"], coverage_need_ids=["q1"] if typed else None
    )
    assert contract.constrained
    branches = contract.schema["properties"]["verdicts"]["items"]["anyOf"]
    # Ordinary supported + refused and localization supported + refused (typed);
    # one ordinary and one localization branch (legacy). Never one per disclosure.
    assert len(branches) == (4 if typed else 2)
    assert contract.bound_sources == {
        f"statements.disclosure_absence_x_{index}": f"absence_x_{index}"
        for index in range(disclosures)
    }


@pytest.mark.asyncio
async def test_claims_name_what_shared_context_already_holds_and_lose_no_fact():
    (request,) = await _requests(JOB_B)
    payload = json.loads(request.user_message)
    shared, claims = payload["shared_context"], payload["claims"]
    sources = {row["disclosure_id"]: row for row in shared["required_disclosures"]}
    localization = [c for c in claims if c.get("disclosure_source")]
    leaves = [c for c in claims if c.get("server_leaf")]
    assert len(localization) == 4 and len(leaves) == 3
    for claim in localization:
        # Named once by id; the complete immutable source is beside it.
        assert claim["disclosure_source"] == {"disclosure_id": claim["disclosure_source"]["disclosure_id"]}
        assert sources[claim["disclosure_source"]["disclosure_id"]]["source_text"]
        assert claim["text"].startswith("Translated: ")
    for claim in leaves:
        # No fixed label, no fixed server provenance; the value is in the plan.
        assert "text" not in claim and "provenance" not in claim
        value = shared["plan"]
        for part in claim["plan_value_ref"].split("."):
            value = value[int(part)] if isinstance(value, list) else value[part]
        assert claim["claim_path"] == claim["plan_value_ref"] and value


@pytest.mark.asyncio
async def test_a_localization_verdict_is_bound_to_its_own_source_by_the_server():
    _, rows = await _verify(JOB_B)
    _, statements, _ = JOB_B
    own = {
        s["claim_path"]: s["disclosure_source"]["disclosure_id"]
        for s in statements
        if s.get("disclosure_source")
    }
    bound = {row["claim_path"]: row for row in rows if row["claim_path"] in own}
    assert len(bound) == 4
    for path, source in own.items():
        assert bound[path]["verdict"] == "SUPPORTED"
        assert bound[path]["source_ids"] == [source]
