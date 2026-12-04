"""A cost-saving service tier is chosen only when it cannot cost the 240 s SLO (Fable W3-10).

Owner decision 2026-10-13 separated the 240 s SLO from the 360 s execution
guardrail. The tier policy read the time left on the GUARDRAIL, so a VERIFY with
152-194 s left to 360 s chose the half-speed Standard tier although only 32 s
were left to the SLO: the separation silently doubled VERIFY and turned
on-target jobs into SLO misses.
"""
import time

from app.features.plan_generation.application import dispatch_budget as b
from app.features.plan_generation.application.service_tier_policy import FAST, choose_tier


def test_slo_remaining_is_the_guardrail_remaining_less_the_headroom(monkeypatch):
    monkeypatch.delenv(b.GENERATION_DEADLINE_ENV, raising=False)
    deadline = time.monotonic() + 152.0  # what is left of the 360 s guardrail
    headroom = b.GENERATION_DEADLINE_SECONDS - b.GENERATION_SLO_SECONDS
    assert abs(b.slo_seconds_remaining(deadline) - (b.generation_seconds_remaining(deadline) - headroom)) < 0.5


def test_verify_with_little_slo_left_stays_fast_however_much_guardrail_remains(monkeypatch):
    monkeypatch.delenv(b.GENERATION_DEADLINE_ENV, raising=False)
    deadline = time.monotonic() + 152.0
    for claims in (20, 31, 50, 80):
        decision = choose_tier("verify_complete_artifact", claims, b.slo_seconds_remaining(deadline))
        assert decision.tier == FAST, (claims, decision)


def test_the_provider_decides_the_tier_on_the_slo_clock():
    import inspect

    from app.features.plan_generation.infrastructure import openai_provider

    source = inspect.getsource(openai_provider)
    assert "slo_seconds_remaining(getattr(req, \"generation_deadline_monotonic\", None))" in source
