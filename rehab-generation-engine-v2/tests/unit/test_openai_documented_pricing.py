"""Published GPT5.6 rates, applied to actual per-request provider usage."""

import pytest

from app.features.plan_generation.infrastructure.openai_provider import (
    _OPENAI_PRICING,
    _estimate_cost,
)


@pytest.mark.parametrize(
    "model,input_rate,cached_rate,output_rate",
    [
        ("gpt-6-sol", 2.00, 0.20, 10.00),
        ("gpt-5.6-luna", 0.20, 0.02, 1.20),
        ("gpt-5.6-terra", 2.00, 0.20, 12.00),
        ("gpt-5.6-sol", 4.00, 0.40, 20.00),
        ("gpt-5.6", 4.00, 0.40, 20.00),
    ],
)
def test_documented_cache_rate_does_not_bill_reads_as_uncached(
    model, input_rate, cached_rate, output_rate
):
    assert _estimate_cost(model, 1000, 200, 800) == pytest.approx(
        (200 * input_rate + 800 * cached_rate + 200 * output_rate) / 1_000_000
    )
    assert _OPENAI_PRICING[model].cache_write == pytest.approx(input_rate * 1.25)


@pytest.mark.parametrize("model", ["gpt-5.6-luna", "gpt-5.6-terra", "gpt-5.6-sol", "gpt-5.6"])
@pytest.mark.parametrize("tokens,multiplier", [(272_000, 1), (272_001, 2)])
def test_long_context_uses_actual_total_input_and_full_request_rates(model, tokens, multiplier):
    rates = _OPENAI_PRICING[model]
    cached = 270_000
    expected = (
        (tokens - cached) * rates.input * multiplier
        + cached * (rates.input / 10) * multiplier
        + 1000 * rates.output * (1.5 if multiplier == 2 else 1)
    ) / 1_000_000
    assert _estimate_cost(model, tokens, 1000, cached) == pytest.approx(expected)


def test_no_cache_write_count_is_invented_from_uncached_input():
    assert _estimate_cost("gpt-5.6-luna", 1000, 0, 0) == pytest.approx(0.0002)


def test_unknown_model_keeps_explicit_fallback_instead_of_claiming_documented_rates():
    assert _estimate_cost("unknown-openai-model", 300_000, 1000, 0) == pytest.approx(1.52)
