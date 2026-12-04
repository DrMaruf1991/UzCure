"""Every job of a stage sends the same strict output schema, so the cached prefix can repeat (S8).

Staging 2026-10-10 (staging-probes/S8/before.txt): assess, whose schema is static, read 8,111
cached tokens on every hit; author and verify read 0 on 4/4 jobs. The strict output schema heads
the provider's cached prefix, before the instructions (OpenAI prompt caching: the Structured
Outputs schema is a prefix of the system message). Recorded requests of two jobs
(staging-probes/S8/prefix_diff.before.txt) differ in the schema: author at
$.properties.need_decisions.maxItems (the job's need ids and each need's candidate ids
enumerated), verify ~200 tokens in at the batch's claim_path enum (then source ids, need ids,
presentation text ids); the author's routing key was hashed from that schema as well.

Invariant: for each stage the schema (and therefore the prefix and the routing key) is a
function of the stage and contract only; the job's identities travel in the input and the server
binds them after the answer.
"""
from __future__ import annotations

import asyncio
import json

from app.features.plan_generation.application.llm_functions import (
    ARTIFACT_VERIFICATION_SCHEMA,
    GROUNDED_REHAB_PLAN_SCHEMA,
    with_presentation_fidelity,
    with_four_language_texts,
)
from app.features.plan_generation.application.pipeline.registry_orchestration import author_schema_for_needs
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.application.recommendation_coverage import wire_coverage_schema
from app.features.plan_generation.infrastructure.openai_provider import _to_openai_strict_schema

JOB_A_NEEDS = [{"need_id": "n1", "candidates": [{"exercise_id": "R1"}, {"exercise_id": "R2"}]},
               {"need_id": "n2", "candidates": []}]
JOB_B_NEEDS = [{"need_id": "q7", "candidates": [{"exercise_id": "R9"}]}]


def _wire(schema) -> str:
    return json.dumps(_to_openai_strict_schema(schema), sort_keys=False)


def test_the_author_schema_is_the_same_for_any_needs():
    a = with_four_language_texts(author_schema_for_needs(GROUNDED_REHAB_PLAN_SCHEMA, JOB_A_NEEDS))
    b = with_four_language_texts(author_schema_for_needs(GROUNDED_REHAB_PLAN_SCHEMA, JOB_B_NEEDS))
    assert _wire(a) == _wire(b)
    for identity in ("n1", "n2", "q7", "R1", "R9"):
        assert f'"{identity}"' not in _wire(a)


def test_the_verify_schema_is_the_same_for_any_claims_sources_needs_and_texts():
    a = with_presentation_fidelity(wire_coverage_schema(ARTIFACT_VERIFICATION_SCHEMA), ["p0", "p1", "p2"])
    b = with_presentation_fidelity(wire_coverage_schema(ARTIFACT_VERIFICATION_SCHEMA), ["p9"])
    assert _wire(a) == _wire(b)
    assert '"p0"' not in _wire(a)


async def _sent(request: LLMRequest) -> dict:
    from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
    from tests.features.plan_generation.infrastructure.test_openai_responses_structured import _Client, _response

    client = _Client(_response({}))
    try:
        await OpenAILLMProvider(client=client, api_key="test").call_with_tool(request)
    except Exception:  # noqa: BLE001 - only the dispatched request is under test
        pass
    return client.responses.kwargs


def test_two_author_jobs_send_one_prefix_and_one_routing_key():
    system = [{"type": "text", "text": "static author instructions " * 50}]

    def request(needs, case):
        return LLMRequest(
            system=system, user_message=json.dumps({"registry_candidates_by_need": needs, "case": case}),
            tool_schema=author_schema_for_needs(GROUNDED_REHAB_PLAN_SCHEMA, needs),
            tool_name="author_grounded_rehabilitation_plan", max_output_tokens=4000,
            generation_stage="author_grounded_rehabilitation_plan",
        )

    a = asyncio.run(_sent(request(JOB_A_NEEDS, "first case")))
    b = asyncio.run(_sent(request(JOB_B_NEEDS, "second case")))
    assert a["text"]["format"]["schema"] == b["text"]["format"]["schema"]
    assert a["instructions"] == b["instructions"]
    assert a["prompt_cache_key"] == b["prompt_cache_key"]
    assert a["input"] != b["input"]
