"""Frozen live primary config must not fall through to unrelated token prices.

Production/staging health on 2026-09-08 identified gpt-5.5 as the configured
primary but explicitly reported no pricing coverage. The existing defaults-only
guard did not inspect the database-selected primary. Rates and threshold below
were verified at https://developers.openai.com/api/docs/models/gpt-5.5.
"""

import pytest

from app.core.config import Settings
from app.features.plan_generation.infrastructure.openai_provider import (
    _estimate_cost,
    pricing_coverage,
    routing_models,
)


def test_frozen_live_primary_and_all_shipped_routes_have_explicit_rates():
    models = {
        "gpt-5.5",
        Settings.model_fields["OPENAI_GENERATION_MODEL"].default,
        *routing_models().values(),
    }
    assert all(pricing_coverage(sorted(models)).values())


@pytest.mark.parametrize("total,cached,output", [(1000, 0, 200), (1000, 800, 200), (1000, 1000, 0)])
def test_current_primary_uses_its_own_output_and_cache_prices(total, cached, output):
    assert _estimate_cost("gpt-5.5", total, output, cached) == pytest.approx(
        ((total - cached) * 5.0 + cached * 0.50 + output * 30.0) / 1_000_000
    )


@pytest.mark.parametrize("total,multiplier", [(272_000, 1), (272_001, 2)])
def test_current_primary_long_context_prices_entire_request(total, multiplier):
    cached = 270_000
    expected = (
        (total - cached) * 5.0 * multiplier
        + cached * 0.50 * multiplier
        + 1000 * 30.0 * (1.5 if multiplier == 2 else 1)
    ) / 1_000_000
    assert _estimate_cost("gpt-5.5", total, 1000, cached) == pytest.approx(expected)


def test_unconfigured_model_is_not_misreported_as_explicitly_priced():
    assert pricing_coverage(["unconfigured-pilot-model"]) == {"unconfigured-pilot-model": False}
