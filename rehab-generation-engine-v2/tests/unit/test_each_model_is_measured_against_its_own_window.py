"""Every request is measured against ITS model's context window (ledger HX CG C-11).

The old engine had no per-model context-limit table: one ceiling stood for every model, so a request
was either refused for a model that could take it or sent to one that could not. Its fix (a table plus
ContextOverflowError, before the v2 baseline) is present in v2 as context_estimator.MODEL_LIMITS and the
provider's preflight (openai_provider: estimate, then ContextOverflowError, nothing sent). No named
regression proved it. These run the real adapter with a local Responses stand-in (no network):

* one and the same ~240k-token request is refused before dispatch on a 272k-input model (planning
  limit 75% = 204,000 tokens) and sent whole to a 1.05M-input model;
* the refusal states the limit of the model it was measured against;
* an unknown model id is measured against the conservative unknown row, never a larger one.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import context_estimator as ce
from app.features.plan_generation.domain.errors import ContextOverflowError
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.unit.test_documented_model_capacity import ResponsesCapture, request

CASE = "Recorded source facts; " * 60_000 + "\nFINAL SOURCE: the tail is part of the request."


def _limit(model: str) -> int:
    return int(ce.MODEL_LIMITS[model].max_input * ce.INPUT_HEADROOM_FRACTION)


def test_the_table_states_different_windows_per_model():
    assert ce.limits_for("gpt-5.5").max_input == 272_000
    assert ce.limits_for("gpt-5.6-terra").max_input == 1_050_000
    assert ce.limits_for("no-such-model").max_input == 100_000


@pytest.mark.asyncio
async def test_the_same_request_is_refused_by_the_smaller_model_and_sent_by_the_larger():
    assert _limit("gpt-5.5") < ce.count_tokens(CASE) < _limit("gpt-5.6-terra")

    small = ResponsesCapture()
    with pytest.raises(ContextOverflowError) as refused:
        await OpenAILLMProvider(
            client=SimpleNamespace(responses=small), api_key="local-test-only", model="gpt-5.5"
        ).call_with_tool(request(CASE, ""))  # no routing tier: the provider's own model
    assert small.calls == []  # nothing was sent
    assert refused.value.limit_tokens == _limit("gpt-5.5") == 204_000

    large = ResponsesCapture()
    await OpenAILLMProvider(
        client=SimpleNamespace(responses=large), api_key="local-test-only", model="gpt-5.6-terra"
    ).call_with_tool(request(CASE, ""))
    assert len(large.calls) == 1
    assert large.calls[0]["model"] == "gpt-5.6-terra" and large.calls[0]["input"] == CASE


def test_an_unknown_model_is_measured_against_the_conservative_row():
    est = ce.estimate(stage="assess_patient_context", model="no-such-model", system_blocks=None,
                      user_message=CASE, tool_schema=None, visible_need=2048)
    assert not est.fits and est.input_limit_with_headroom == 75_000
