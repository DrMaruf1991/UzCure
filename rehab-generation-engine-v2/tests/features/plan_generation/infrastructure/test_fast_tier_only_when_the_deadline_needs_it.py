"""The Fast tier (2x price) is bought only when the generation deadline needs it.

Measured on staging (plan_generation_calls, 2026-09-15 .. 10-01): Fast roughly
doubles throughput and is billed at twice the Standard price; it was sent for
every candidate stage. The bounded repair and recheck answer one to a few items
and start with most of their time unspent (live job 6a63b1c0: repair at +105.0 s,
recheck at +108.3 s, $0.156 at the doubled price), so a Standard call fits. A
large verification does not (2403fc0e: 76 claims, projected ~133 s at Standard
against ~112 s left), and the author's answer size is unknown in advance; both
keep Fast. Nothing the projection cannot see is risked.
"""

from dataclasses import replace
import time

import pytest

from app.features.plan_generation.application.service_tier_policy import (
    FAST,
    STANDARD,
    choose_tier,
    projected_standard_seconds,
)
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _Client,
    _request,
    _response,
)

REPAIR = "repair_rejected_artifact_paths"
RECHECK = "recheck_repaired_artifact_paths"
VERIFY = "verify_complete_artifact"
AUTHOR = "author_grounded_rehabilitation_plan"
ASSESS = "assess_patient_context"
FINALIZATION_RESERVE_S = 5.0  # dispatch_budget.GENERATION_FINALIZATION_RESERVE_SECONDS
from app.features.plan_generation.application.dispatch_budget import GENERATION_DEADLINE_SECONDS, GENERATION_SLO_SECONDS
_HEADROOM = GENERATION_DEADLINE_SECONDS - GENERATION_SLO_SECONDS


async def _wire(stage, *, items, seconds_left):
    client = _Client(_response({"required_value": "ok"}))
    request = replace(
        _request(),
        generation_stage=stage,
        answer_items=items,
        # `seconds_left` is time left before the 240 s SLO (the clock the tier
        # decision reads, Fable W3-10); the persisted deadline is the guardrail,
        # which lies the guardrail headroom later.
        generation_deadline_monotonic=None
        if seconds_left is None
        else time.monotonic() + seconds_left + FINALIZATION_RESERVE_S + _HEADROOM,
    )
    result = await OpenAILLMProvider(client=client, api_key="test", rehab_fast_enabled=True).call_with_tool(request)
    return dict(client.responses.kwargs), result.provider_observation


@pytest.mark.asyncio
async def test_a_bounded_repair_with_time_left_is_sent_at_standard():
    wire, observation = await _wire(REPAIR, items=1, seconds_left=75)
    assert "service_tier" not in wire, "a repair that fits the deadline was bought at the doubled price"
    assert observation["service_tier_decision"]["tier"] == STANDARD


@pytest.mark.asyncio
async def test_a_bounded_recheck_with_time_left_is_sent_at_standard():
    wire, observation = await _wire(RECHECK, items=1, seconds_left=72)
    assert "service_tier" not in wire
    assert observation["service_tier_decision"]["tier"] == STANDARD


@pytest.mark.asyncio
async def test_a_large_verification_keeps_fast():
    wire, observation = await _wire(VERIFY, items=76, seconds_left=112)
    assert wire.get("service_tier") == "fast"
    decision = observation["service_tier_decision"]
    assert decision["tier"] == FAST and decision["projected_standard_s"] > 112


@pytest.mark.asyncio
async def test_a_small_verification_with_time_left_is_sent_at_standard():
    wire, _ = await _wire(VERIFY, items=20, seconds_left=112)
    assert "service_tier" not in wire


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", [AUTHOR, ASSESS])
async def test_stages_whose_answer_size_is_unknown_keep_fast(stage):
    wire, observation = await _wire(stage, items=None, seconds_left=170)
    assert wire.get("service_tier") == "fast"
    assert observation["service_tier_decision"]["tier"] == FAST


@pytest.mark.asyncio
async def test_no_deadline_keeps_fast():
    wire, _ = await _wire(REPAIR, items=1, seconds_left=None)
    assert wire.get("service_tier") == "fast"


def test_the_projection_and_its_boundaries():
    # Repair: max(20 s floor, 456.8 tokens x 16.4 ms) = 20 s; the deadline
    # keeps half of what remains for the recheck (dispatch_budget, LM-5); margin 10 s.
    assert projected_standard_seconds(REPAIR, 1) == pytest.approx(20.0)
    assert choose_tier(REPAIR, 1, 60.0).tier == STANDARD
    assert choose_tier(REPAIR, 1, 59.9).tier == FAST
    # Recheck, nothing after it: 20 s floor + 10 s margin.
    assert choose_tier(RECHECK, 1, 30.0).tier == STANDARD
    assert choose_tier(RECHECK, 1, 29.9).tier == FAST
    # Verify: 76 claims x 130.6 tokens x 13.4 ms = 133.0 s; the deadline owes
    # the optional repair nothing (dispatch_budget.STAGE_RESERVE_SECONDS, LM-5).
    assert projected_standard_seconds(VERIFY, 76) == pytest.approx(76 * 130.6 * 13.4 / 1000)
    # 133.003 s + 10 s margin.
    assert choose_tier(VERIFY, 76, 143.01).tier == STANDARD
    assert choose_tier(VERIFY, 76, 143.0).tier == FAST
    assert choose_tier(VERIFY, 0, 180.0).tier == FAST
