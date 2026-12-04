"""A deadline the configuration accepts can always fund the stages it promises.

Silent root (2026-10-13): the accepted range was [60, max] while ASSESS needs
its minimum call plus every later stage's reserve. A deadline inside the range
but below that sum booted cleanly and then refused EVERY generation at ASSESS
(GENERATION_DEADLINE_REACHED). The minimum is derived from the reserves.
"""
import pytest

from app.features.plan_generation.application import dispatch_budget as b


def _needed() -> float:
    return (b.STAGE_RESERVE_SECONDS["assess_patient_context"] + b.MIN_PROVIDER_CALL_SECONDS
            + b.GENERATION_FINALIZATION_RESERVE_SECONDS)


def test_the_minimum_accepted_deadline_funds_assess_and_every_later_reserve():
    assert b.GENERATION_DEADLINE_MIN_SECONDS >= _needed()


@pytest.mark.parametrize("seconds", ["60", "200", "240"])
def test_a_deadline_that_cannot_fund_the_stages_is_refused_at_configuration(monkeypatch, seconds):
    monkeypatch.setenv(b.GENERATION_DEADLINE_ENV, seconds)
    if float(seconds) < _needed():
        with pytest.raises(ValueError):
            b.generation_deadline_seconds()


def test_at_the_minimum_assess_still_gets_a_real_call():
    remaining = b.GENERATION_DEADLINE_MIN_SECONDS - b.GENERATION_FINALIZATION_RESERVE_SECONDS
    assert b.stage_seconds_available("assess_patient_context", remaining) >= b.MIN_PROVIDER_CALL_SECONDS


def test_the_boot_bound_is_the_derived_minimum(monkeypatch):
    from pydantic import ValidationError

    from app.features.plan_generation.settings import PlanV2Settings

    field = PlanV2Settings.model_fields["PLAN_V2_GENERATION_DEADLINE_SECONDS"]
    bound = next(m.ge for m in field.metadata if getattr(m, "ge", None) is not None)
    assert bound == b.GENERATION_DEADLINE_MIN_SECONDS
    monkeypatch.setenv("PLAN_V2_GENERATION_DEADLINE_SECONDS", "240")
    with pytest.raises(ValidationError):
        PlanV2Settings(_env_file=None)
