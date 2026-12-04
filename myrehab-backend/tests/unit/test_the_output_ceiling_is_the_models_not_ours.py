"""The 32768 that "exhausted" was our own constant, not the model's limit.

Production, 2026-09-02, verbatim from the provider:

    OpenAI Responses API exhausted its reasoning-inclusive 32768-token ceiling
    for 'verify_clinical_claims'

That number is `_MAX_RESPONSES_OUTPUT_TOKENS`. `_responses_total_output_budget`
returns min(visible*2, that), so it is the hard ceiling for every OpenAI call the
pipeline makes -- and it clamped every per-stage budget increase straight back
down. Five successive builds raised budgets that could never take effect.

Measured against the LIVE API with the production key, both models the router
uses:

    gpt-5.5      max_output_tokens=32768 -> ACCEPTED status=completed
    gpt-5.5      max_output_tokens=65536 -> ACCEPTED status=completed
    gpt-5.6-sol  max_output_tokens=32768 -> ACCEPTED status=completed
    gpt-5.6-sol  max_output_tokens=65536 -> ACCEPTED status=completed

So the cap was half the measured capability.

G1 (2026-09-03, audit A-F7): what the API ACCEPTS is not what the pipeline
should ASK for. The 41-55k wire windows that the doubled language-scaled
budgets produced were the reasoning-ceiling deaths in the ledger, so the wire
budget is now min(max(visible, 1024) * 2, _WIRE_OUTPUT_CAP=24576). Two tests
were DELETED because they pinned the retired 65536 wire ceiling:
  * test_a_language_scaled_budget_is_no_longer_clamped_away (wire > 32768)
  * test_the_two_ceilings_agree (16384 * 2 == 65536)
The measured API capability is still recorded as the constant below; it is a
backstop, not a request size.
"""

from __future__ import annotations

from app.features.plan_generation.infrastructure.openai_provider import (
    _MAX_RESPONSES_OUTPUT_TOKENS,
)


def test_the_ceiling_matches_what_the_api_actually_accepts():
    assert _MAX_RESPONSES_OUTPUT_TOKENS == 65536, (
        "measured live: both gpt-5.5 and gpt-5.6-sol accept 65536"
    )
