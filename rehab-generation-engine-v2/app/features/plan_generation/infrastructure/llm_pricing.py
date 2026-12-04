"""The one cost function every LLM adapter in this feature bills through.

Each adapter used to carry its own `_estimate_cost` body, and the bodies
disagreed about what a token costs. Anthropic's priced cache reads at their own
rate; OpenAI's and Gemini's had no cached term at all. OpenAI reports
`usage.input_tokens` INCLUSIVE of cache reads (`openai_provider.py`,
`cached_prompt_tokens`), so every cached token was billed at the full input
rate.

Measured on the eight recorded generations of 2026-09-03: 1,214,852 of
2,495,143 input tokens (48.7%) were cache reads, and all 154 recorded
`estimated_cost_usd` values reproduce the no-cached-term formula to the last
decimal. USD 1.3569/job was reported; USD 1.0545/job is the arithmetic floor if
cache reads were free. Two adapters gave two answers for the same physical
billing event and nothing in the code said which was the vendor's.

The vendors differ in exactly one place, and it is named here rather than left
implicit in two formulas: whether the reported input count already contains the
cache reads. Every rate is USD per million tokens and comes from a table
column, so a vendor that changes its cached-input discount is a table edit.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Literal

logger = logging.getLogger(__name__)


CachedInputConvention = Literal["input_includes_cached", "input_excludes_cached", "input_includes_cached_and_writes"]

# OpenAI Responses/Chat: `usage.input_tokens` counts the cache reads, so the
# freshly-processed input is the difference. Subtracting is what stops one
# token being billed twice at two different rates.
INPUT_INCLUDES_CACHED: CachedInputConvention = "input_includes_cached"
INPUT_INCLUDES_CACHED_AND_WRITES: CachedInputConvention = "input_includes_cached_and_writes"

# Anthropic Messages: `usage.input_tokens` already excludes
# `cache_read_input_tokens`, so the two columns add.
INPUT_EXCLUDES_CACHED: CachedInputConvention = "input_excludes_cached"


@dataclass(frozen=True)
class TokenRates:
    """USD per million tokens, as the vendor lists them.

    `cached_input` and `cache_write` are None when that column's rate has not
    been supplied for this model — which is not the same as the vendor not
    charging for it. `estimate_cost` bills an unsupplied column at the full
    input rate and says so, because an unknown discount must overstate.
    """

    input: float
    output: float
    cached_input: float | None = None
    cache_write: float | None = None


# Warn once per (vendor, model, column): an unpriced model would otherwise log
# on every call of every job and stop being a signal.
_WARNED: set[tuple[str, str, str]] = set()


def _warn_once(vendor: str, model: str, column: str, message: str, *args: object) -> None:
    key = (vendor, model, column)
    if key in _WARNED:
        return
    _WARNED.add(key)
    logger.warning(message, *args)


def rates_or_default(
    vendor: str,
    model: str,
    rates: TokenRates | None,
    default: TokenRates,
) -> TokenRates:
    """Resolve a model's rates, making a missing pricing row loud.

    A model with no row still runs and still spends; costing it silently at a
    default rate is how the platform's authoring model `gpt-5.5` billed for
    weeks at another model's price with no signal anywhere. The default is kept
    (a job is worth more than a cost figure) but it is announced.
    """
    if rates is not None:
        return rates
    _warn_once(
        vendor,
        model,
        "row",
        "llm_pricing_miss vendor=%s model=%s has no pricing row; billing at the "
        "default rate input=%s output=%s USD/Mtok. Every cost figure for this "
        "model is an estimate until its row is added.",
        vendor,
        model,
        default.input,
        default.output,
    )
    return default


def estimate_cost(
    rates: TokenRates,
    *,
    convention: CachedInputConvention,
    input_tokens: int,
    output_tokens: int,
    cached_input_tokens: int,
    cache_write_tokens: int = 0,
    vendor: str = "",
    model: str = "",
) -> float:
    """USD for one call. `cached_input_tokens` is required, not defaulted:
    omitting it is the defect this function exists to make unrepresentable."""
    cached = max(0, int(cached_input_tokens))
    written = max(0, int(cache_write_tokens))
    if convention == INPUT_INCLUDES_CACHED_AND_WRITES:
        fresh_input = max(0, int(input_tokens) - cached - written)
    elif convention == INPUT_INCLUDES_CACHED:
        fresh_input = max(0, int(input_tokens) - cached)
    else:
        fresh_input = max(0, int(input_tokens))

    cached_rate = rates.cached_input
    if cached and cached_rate is None:
        # Bill cache reads at the full input rate — the pre-fix behaviour —
        # rather than assume a discount. Assuming one invents a vendor price;
        # assuming they are free hides spend. Overstating is the only direction
        # that cannot mislead a spend decision downward, and the warning names
        # the column so it can be supplied instead of guessed.
        cached_rate = rates.input
        _warn_once(
            vendor,
            model,
            "cached_input",
            "llm_pricing_cached_rate_unsupplied vendor=%s model=%s: no "
            "cached-input rate is configured, so %d cache-read tokens are "
            "billed at the full input rate of %s USD/Mtok. This OVERSTATES "
            "cost. Supply the vendor's cached-input rate in the model's "
            "pricing row.",
            vendor,
            model,
            cached,
            rates.input,
        )

    write_rate = rates.cache_write
    if written and write_rate is None:
        write_rate = rates.input
        _warn_once(
            vendor,
            model,
            "cache_write",
            "llm_pricing_cache_write_rate_unsupplied vendor=%s model=%s: no "
            "cache-write rate is configured; %d tokens billed at the full "
            "input rate of %s USD/Mtok.",
            vendor,
            model,
            written,
            rates.input,
        )

    return (
        fresh_input / 1_000_000 * rates.input
        + cached / 1_000_000 * (cached_rate if cached_rate is not None else rates.input)
        + written / 1_000_000 * (write_rate if write_rate is not None else rates.input)
        + max(0, int(output_tokens)) / 1_000_000 * rates.output
    )
