"""W3-10 reproduction with the pre-existing API: the tier the provider computes today."""
import time

from app.features.plan_generation.application import dispatch_budget as b
from app.features.plan_generation.application.service_tier_policy import FAST, choose_tier


def test_verify_tier_as_the_provider_computes_it_is_fast_when_the_slo_is_near(monkeypatch):
    monkeypatch.delenv(b.GENERATION_DEADLINE_ENV, raising=False)
    # 47e0 at VERIFY start on a 360 s guardrail: 152 s left to the guardrail, 32 s left to the SLO.
    deadline = time.monotonic() + 152.0 + b.GENERATION_FINALIZATION_RESERVE_SECONDS
    remaining_seen_by_provider = b.slo_seconds_remaining(deadline)  # what openai_provider.py now passes
    elapsed = b.GENERATION_DEADLINE_SECONDS - 152.0
    assert b.GENERATION_SLO_SECONDS - elapsed < 40  # the SLO is nearly spent
    tiers = {n: choose_tier("verify_complete_artifact", n, remaining_seen_by_provider).tier for n in (20, 31, 50, 80)}
    assert all(t == FAST for t in tiers.values()), tiers
