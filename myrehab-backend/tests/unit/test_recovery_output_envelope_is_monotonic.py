"""Actual retained calls308/309: technical recovery must not shrink capacity."""
from dataclasses import asdict
import json

import pytest

from app.features.plan_generation.application.candidate_budget import MAX_CALL_DEADLINE_S
from app.features.plan_generation.application.candidate_recovery import (
    CandidateRecoveryProvider,
    recovery_request,
)
from app.features.plan_generation.application.context_estimator import limits_for, output_ceiling_for
from app.features.plan_generation.application.ports import LLMRequest


def request(tokens=37847, deadline=360):
    return LLMRequest(
        system=[{"text": "unchanged system", "static": True}],
        user_message=json.dumps({"case": "exact source text", "tail": [0, False, ""]}, indent=2),
        tool_schema={"type": "object", "properties": {"facts": {"type": "array", "items": {"type": "string"}}}},
        tool_name="author_grounded_rehabilitation_plan",
        max_output_tokens=tokens,
        thinking_effort="medium",
        routing_tier="frontier",
        generation_stage="author_grounded_rehabilitation_plan",
        deadline_s=deadline,
        complexity_class="complex",
        technical_attempt_limit=2,
    )


@pytest.mark.parametrize("tokens", [32769, 37847, 65536, 128000])
def test_existing_larger_valid_allowance_is_never_reduced(tokens):
    original = request(tokens)
    assert recovery_request(original, 1).max_output_tokens == tokens


@pytest.mark.parametrize("tokens", [512, 4096, 16384, 30000, 32768])
def test_smaller_allowances_retain_existing_bounded_growth(tokens):
    assert recovery_request(request(tokens), 1).max_output_tokens == min(
        32768, max(tokens + 1024, int(tokens * 1.35))
    )


def test_actual_authoring_shape_retains_effective_model_ceiling_and_content():
    original = request()
    recovered = recovery_request(original, 1)
    cap = limits_for("gpt-5.6-sol").max_output
    # What openai_provider sends for a candidate stage: the estimator's
    # reasoning-inclusive ceiling alone (`output_budget = est.output_ceiling`).
    # Live proof: job 40bb1b8b's author call stopped at exactly 62,726 = its
    # ceiling. Sol authoring now reserves its measured 40% reasoning, not the
    # legacy 65% (was 37,847 / 0.35 = 108,135).
    def wire(req):
        return output_ceiling_for(req.max_output_tokens, req.generation_stage, "gpt-5.6-sol", wire_cap=cap)
    assert wire(original) == 63079
    assert wire(recovered) == wire(original)
    assert wire(recovered) <= cap
    assert recovered.deadline_s == 450
    assert recovered.force_tool is True
    assert json.loads(recovered.user_message) == json.loads(original.user_message)
    allowed = {"user_message", "force_tool", "deadline_s"}
    assert {k: v for k, v in asdict(recovered).items() if k not in allowed} == {
        k: v for k, v in asdict(original).items() if k not in allowed
    }
    assert original.max_output_tokens == 37847
    assert original.deadline_s == 360


def test_provider_output_cap_and_existing_deadline_retry_limits_stay_bounded():
    original = request(128000, MAX_CALL_DEADLINE_S)
    recovered = recovery_request(original, 1)
    cap = limits_for("gpt-5.6-sol").max_output
    assert output_ceiling_for(recovered.max_output_tokens, recovered.generation_stage,
                              "gpt-5.6-sol", wire_cap=cap) <= cap
    assert recovered.deadline_s == MAX_CALL_DEADLINE_S
    assert recovered.technical_attempt_limit == original.technical_attempt_limit == 2
    assert CandidateRecoveryProvider.MAX_ATTEMPTS == 2
