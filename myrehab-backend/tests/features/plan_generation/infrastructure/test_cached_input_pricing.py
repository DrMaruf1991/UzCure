"""Cached input has its own price, and the ledger has to charge it.

THE DEFECT THIS PINS
--------------------
`openai_provider._estimate_cost` billed `usage.input_tokens` at the full input
rate. OpenAI counts cache reads inside that number (`cached_prompt_tokens`), so
every cached token was charged as if it had been processed fresh. The Anthropic
adapter in the same repo already priced its cache reads at their own column, so
the two adapters answered differently for the same physical billing event and
nothing said which answer was the vendor's.

Measured on the eight recorded generations of 2026-09-03 (154 provider calls,
2,495,143 input tokens of which 1,214,852 — 48.7% — were cache reads): every one
of the 154 recorded `estimated_cost_usd` values reproduces the no-cached-term
formula exactly. The reported USD 1.3569/job is therefore an upper bound, and
USD 1.0545/job is the floor at a free cached rate.

`RECORDED_JOB_24DCD759` below is one of those eight, copied from its replay
record: (stage, model, input_tokens, cached_tokens, output_tokens,
estimated_cost_usd) exactly as the ledger stored them.
"""

from __future__ import annotations

import inspect
import logging

import pytest

from app.features.plan_generation.infrastructure import (
    anthropic_provider,
    gemini_provider,
    llm_pricing,
    openai_provider,
)
from app.features.plan_generation.infrastructure.llm_pricing import (
    INPUT_EXCLUDES_CACHED,
    INPUT_INCLUDES_CACHED,
    TokenRates,
    estimate_cost,
)

_PRICING_LOGGER = "app.features.plan_generation.infrastructure.llm_pricing"

# job 24dcd7599e8e46b89ec1104605733ee4 — 21 provider calls, all OpenAI.
RECORDED_JOB_24DCD759 = [
    ("complexity_profile", "gpt-5.6-luna", 2990, 2987, 623, 0.001346),
    ("clinical_interpretation", "gpt-5.6-terra", 3508, 1203, 4132, 0.056600),
    ("registry_targeting", "gpt-5.6-luna", 5919, 0, 282, 0.001522),
    ("exercise_suitability", "gpt-5.6-terra", 35154, 0, 600, 0.077508),
    ("evidence_query_translation", "gpt-5.5-2026-04-23", 2353, 1792, 123, 0.014225),
    ("claim_grounding", "gpt-5.6-terra", 17734, 5289, 12918, 0.190484),
    ("claim_verification", "gpt-5.6-terra", 14971, 13409, 4075, 0.078842),
    ("claim_verification", "gpt-5.6-terra", 14765, 0, 3710, 0.074050),
    ("claim_verification", "gpt-5.6-terra", 14462, 13409, 2346, 0.057076),
    ("claim_verification", "gpt-5.6-terra", 14536, 13409, 3047, 0.065636),
    ("claim_verification", "gpt-5.6-terra", 14711, 13409, 3040, 0.065902),
    ("claim_verification", "gpt-5.6-terra", 14915, 13409, 2249, 0.056818),
    ("claim_verification", "gpt-5.6-terra", 14777, 13409, 2956, 0.065026),
    ("claim_verification", "gpt-5.6-terra", 14902, 13409, 2745, 0.062744),
    ("claim_verification", "gpt-5.6-terra", 14880, 13409, 2650, 0.061560),
    ("claim_verification", "gpt-5.6-terra", 15161, 13409, 3428, 0.071458),
    ("claim_verification", "gpt-5.6-terra", 15018, 13409, 2954, 0.065484),
    ("claim_verification", "gpt-5.6-terra", 15007, 13409, 2620, 0.061454),
    ("claim_verification", "gpt-5.6-terra", 13799, 13409, 604, 0.034846),
    ("claim_evidence_query", "gpt-5.6-terra", 12407, 0, 1862, 0.047158),
    ("claim_grounding_correction", "gpt-5.6-terra", 52876, 0, 5640, 0.173432),
]
RECORDED_JOB_TOTAL_USD = 1.383171


@pytest.fixture(autouse=True)
def _reset_warn_once():
    """`llm_pricing` warns once per (vendor, model, column) for the whole
    process, so a test that asserts on the warning must not depend on which
    test ran first."""
    llm_pricing._WARNED.clear()
    yield
    llm_pricing._WARNED.clear()


# ── 1. a cached token costs the cached rate, and the rate is a table column ──


def test_cached_input_is_billed_at_its_own_configured_rate():
    """One usage record, costed with and without cache reads. The difference is
    exactly the tokens that moved times the gap between the two configured
    rates — nothing else in the formula may move."""
    rates = TokenRates(input=2.0, output=12.0, cached_input=0.2)

    def cost(cached: int) -> float:
        return estimate_cost(
            rates,
            convention=INPUT_INCLUDES_CACHED,
            input_tokens=100_000,
            output_tokens=10_000,
            cached_input_tokens=cached,
        )

    uncached = cost(0)
    with_cache = cost(40_000)

    assert uncached == pytest.approx(100_000 / 1e6 * 2.0 + 10_000 / 1e6 * 12.0)
    expected_saving = 40_000 / 1e6 * (rates.input - rates.cached_input)
    assert uncached - with_cache == pytest.approx(expected_saving)
    assert expected_saving == pytest.approx(0.072)


@pytest.mark.parametrize("cached_rate", [0.0, 0.05, 0.2, 0.5, 1.0, 2.0])
def test_cached_input_rate_lives_in_the_table_not_in_the_arithmetic(cached_rate):
    """A vendor that changes its cached-input discount must be a table edit.
    Sweeping the column and reading a linear response is what proves no factor
    is inlined: at cached_rate == input rate the correction vanishes, which is
    the pre-fix behaviour reproduced from configuration alone."""
    rates = TokenRates(input=2.0, output=12.0, cached_input=cached_rate)
    cost = estimate_cost(
        rates,
        convention=INPUT_INCLUDES_CACHED,
        input_tokens=50_000,
        output_tokens=0,
        cached_input_tokens=30_000,
    )
    assert cost == pytest.approx(20_000 / 1e6 * 2.0 + 30_000 / 1e6 * cached_rate)


def test_cached_input_never_double_charges_a_token_under_either_convention():
    """OpenAI reports input INCLUSIVE of cache reads, Anthropic EXCLUSIVE. The
    same physical call — 60k fresh, 40k read from cache, 10k out — must cost the
    same under both, or one vendor's column is being counted twice."""
    rates = TokenRates(input=2.0, output=12.0, cached_input=0.2)
    openai_shape = estimate_cost(
        rates,
        convention=INPUT_INCLUDES_CACHED,
        input_tokens=100_000,
        output_tokens=10_000,
        cached_input_tokens=40_000,
    )
    anthropic_shape = estimate_cost(
        rates,
        convention=INPUT_EXCLUDES_CACHED,
        input_tokens=60_000,
        output_tokens=10_000,
        cached_input_tokens=40_000,
    )
    assert openai_shape == pytest.approx(anthropic_shape)
    assert openai_shape == pytest.approx(
        60_000 / 1e6 * 2.0 + 40_000 / 1e6 * 0.2 + 10_000 / 1e6 * 12.0
    )


# ── 2. an unsupplied rate overstates, loudly; it never silently discounts ──


def test_cached_input_unsupplied_rate_bills_full_and_says_so(caplog):
    """None in the cached column is "not supplied", not "free". It must produce
    the pre-fix number — an upper bound — and one warning naming the column, so
    the figure is knowably an estimate instead of silently wrong in either
    direction."""
    rates = TokenRates(input=2.0, output=12.0, cached_input=None)
    with caplog.at_level(logging.WARNING, logger=_PRICING_LOGGER):
        cost = estimate_cost(
            rates,
            convention=INPUT_INCLUDES_CACHED,
            input_tokens=100_000,
            output_tokens=0,
            cached_input_tokens=40_000,
            vendor="openai",
            model="gpt-5.6-terra",
        )
    assert cost == pytest.approx(100_000 / 1e6 * 2.0), "an unknown discount must overstate"
    warned = " ".join(r.getMessage() for r in caplog.records)
    assert "cached_rate_unsupplied" in warned
    assert "gpt-5.6-terra" in warned


def test_cached_input_missing_pricing_row_is_loud_and_not_free(caplog):
    """A model with no row still runs and still spends. Costing it at zero would
    hide the spend; costing it silently at a default is how `gpt-5.5` billed at
    another model's price with no signal. It is billed at the default AND
    announced — and never at zero."""
    with caplog.at_level(logging.WARNING, logger=_PRICING_LOGGER):
        openai_cost = openai_provider._estimate_cost("gpt-5.5-2026-04-23", 1_000_000, 0, 0)
        gemini_cost = gemini_provider._estimate_cost("gemini-not-a-model", 1_000_000, 0)
        anthropic_cost = anthropic_provider._estimate_cost(
            "claude-not-a-model", 1_000_000, 0, 0, 0
        )

    assert openai_cost > 0 and gemini_cost > 0 and anthropic_cost > 0
    warned = " ".join(r.getMessage() for r in caplog.records)
    for model in ("gpt-5.5-2026-04-23", "gemini-not-a-model", "claude-not-a-model"):
        assert model in warned, f"{model} spent without a pricing-row warning"
    assert warned.count("llm_pricing_miss") == 3


def test_cached_input_no_openai_model_ships_an_invented_rate():
    """Only explicitly documented active-model cache rates replace unknowns."""
    unsupplied = [
        m for m, r in openai_provider._OPENAI_PRICING.items() if r.cached_input is None
    ]
    # gpt-5.5 official model page verified on 2026-09-08 with the pilot runtime.
    # GPT-6 Sol official pricing/model pages verified 2026-09-24.
    evidenced = {"gpt-6-sol", "gpt-5.6-luna", "gpt-5.6-terra", "gpt-5.6-sol", "gpt-5.6", "gpt-5.5"}
    assert set(unsupplied) == set(openai_provider._OPENAI_PRICING) - evidenced
    assert openai_provider._DEFAULT_OPENAI_PRICING.cached_input is None


# ── 3. the adapters agree, and none of them can drop the term ──


def test_cached_input_openai_and_anthropic_agree_on_the_same_billing_event():
    """Given identical rates, the two adapters must return the same USD for the
    same call. They differ only in how each vendor reports its input count, and
    that difference is declared in `llm_pricing`, not encoded twice."""
    assert anthropic_provider._COST_TABLE["claude-sonnet-4-6"] == (3.0, 15.0, 3.75, 0.3)
    same_rates = TokenRates(input=3.0, output=15.0, cached_input=0.3)

    anthropic_cost = anthropic_provider._estimate_cost(
        "claude-sonnet-4-6", 60_000, 10_000, 0, 40_000
    )
    openai_shaped_cost = estimate_cost(
        same_rates,
        convention=INPUT_INCLUDES_CACHED,
        input_tokens=100_000,
        output_tokens=10_000,
        cached_input_tokens=40_000,
    )
    assert anthropic_cost == pytest.approx(openai_shaped_cost)


@pytest.mark.parametrize(
    "fn,cached_param",
    [
        (openai_provider._estimate_cost, "cached_tokens"),
        (anthropic_provider._estimate_cost, "cache_read"),
    ],
)
def test_cached_input_term_is_required_by_every_billing_adapter(fn, cached_param):
    """A cached term with a default is a term a caller can forget, which is the
    original defect. Both signatures require it."""
    params = inspect.signature(fn).parameters
    assert cached_param in params, f"{fn.__module__} lost its cached-input parameter"
    assert params[cached_param].default is inspect.Parameter.empty


def test_cached_input_no_adapter_reimplements_the_per_million_arithmetic():
    """Three adapters once held three cost formulas, and they disagreed about
    whether a cached token is billed. `llm_pricing` is now the only place a
    token is divided by a million; an adapter that grows its own copy is how the
    disagreement comes back, so it fails here instead."""
    import pathlib

    infra = pathlib.Path(llm_pricing.__file__).parent
    for module in ("openai_provider.py", "anthropic_provider.py", "gemini_provider.py"):
        src = (infra / module).read_text(encoding="utf-8")
        for magnitude in ("1_000_000", "1000000", "1e6"):
            assert magnitude not in src, (
                f"{module} prices tokens itself; bill through llm_pricing.estimate_cost"
            )


def test_cached_input_reaches_the_cost_function_from_the_provider_call_path():
    """`_cost_for` is the only thing between `usage` and the ledger row. It used
    to take three arguments and drop the fourth on the floor."""
    params = inspect.signature(openai_provider.OpenAILLMProvider._cost_for).parameters
    assert "cached_tokens" in params
    assert params["cached_tokens"].default is inspect.Parameter.empty


# ── 4. the real job: what was reported, and what the correction is worth ──


def _job_cost(k: float | None) -> float:
    """Re-cost the recorded job with each model's cached-input rate set to `k`
    times its own input rate. `k=None` is the shipped column (unsupplied), which
    must reproduce what the ledger recorded; `k=1.0` is the same number arrived
    at through the cached term, and `k=0.0` is the floor."""
    total = 0.0
    for _stage, model, in_tok, cached, out_tok, _recorded in RECORDED_JOB_24DCD759:
        row = openai_provider._OPENAI_PRICING.get(
            model, openai_provider._DEFAULT_OPENAI_PRICING
        )
        total += estimate_cost(
            TokenRates(row.input, row.output, None if k is None else row.input * k),
            convention=INPUT_INCLUDES_CACHED,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_input_tokens=cached,
            vendor="openai",
            model=model,
        )
    return total


def test_cached_input_recorded_job_reproduces_the_reported_ledger_figure():
    """Every recorded `estimated_cost_usd` on this job is the full-rate formula
    over `input_tokens` — the proof that the ledger charged the cache reads at
    the full rate. If this fails, the correction below is void."""
    for stage, model, in_tok, _cached, out_tok, recorded in RECORDED_JOB_24DCD759:
        row = openai_provider._OPENAI_PRICING.get(
            model, openai_provider._DEFAULT_OPENAI_PRICING
        )
        full_rate = in_tok / 1e6 * row.input + out_tok / 1e6 * row.output
        assert full_rate == pytest.approx(recorded, abs=5e-6), f"{stage} {model}"
    assert sum(r[-1] for r in RECORDED_JOB_24DCD759) == pytest.approx(
        RECORDED_JOB_TOTAL_USD, abs=1e-5
    )
    assert _job_cost(None) == pytest.approx(RECORDED_JOB_TOTAL_USD, abs=1e-5)


def test_cached_input_recorded_job_correction_is_bounded_without_knowing_the_rate():
    """The vendor's cached-input rate is unknown, so the corrected figure is a
    range — but a bounded one, because a discount cannot exceed the full input
    rate or fall below zero. This job's true cost lies in [1.0388, 1.3832]: the
    reported figure overstates by at most USD 0.3444, 24.9%. 172,179 of its
    324,845 input tokens (53.0%) were cache reads."""
    reported = _job_cost(None)
    assert reported == pytest.approx(1.383171, abs=1e-5)

    ceiling = _job_cost(1.0)  # a "discount" of 1.0 is no discount: the old answer
    floor = _job_cost(0.0)  # free cache reads
    assert ceiling == pytest.approx(reported, abs=1e-5)
    assert floor == pytest.approx(1.0388134, abs=1e-6)
    assert reported - floor == pytest.approx(0.3443576, abs=1e-6)

    # Monotone in the supplied rate and bracketed by the two ends. A cost
    # function that ignored the column would return `reported` for every one.
    costs = [_job_cost(k) for k in (0.0, 0.05, 0.1, 0.2, 0.5, 1.0)]
    assert costs == sorted(costs)
    assert len({round(c, 7) for c in costs}) == len(costs)
    assert costs[0] == pytest.approx(floor)
    assert costs[2] == pytest.approx(1.0732491, abs=1e-6)  # k=0.1
