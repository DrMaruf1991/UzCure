"""Configured default models must be priced, and must not be pinned Gemini ids.

WHAT HAPPENED. On 2026-07-22 Google retired every pinned Gemini 2.x model at
once — gemini-2.0-flash, gemini-2.0-flash-lite, gemini-2.5-flash and
gemini-2.5-pro all began returning 404 "no longer available" on the same day.
One of them, gemini-2.0-flash, was this application's configured default. Any
fresh deploy that did not override it would have failed at the first plan
generation, and the failure would have looked like a broken provider rather than
a dated constant.

Nothing in the codebase noticed, because a model id is just a string: it is
neither validated at boot nor checked against the pricing table. These tests add
the two cheap invariants that would have caught it:

  1. a default model must be PRICED — an unpriced model still runs, but silently
     bills at a fallback rate, so cost telemetry becomes fiction with no error;
  2. a Gemini default must be an ALIAS, not a pinned version — pinned Gemini ids
     have a demonstrated habit of being retired without warning.

These are static checks. They deliberately do NOT call a vendor API: CI must not
depend on a third party's availability or spend money on every run. Whether a
model actually answers is verified manually against the live account when the
default changes — which is how gemini-pro-latest was chosen.
"""

import pytest

from app.features.plan_generation.infrastructure.gemini_provider import (
    _DEFAULT_GEMINI_PRICING,
    _GEMINI_PRICING,
)
from app.features.plan_generation.infrastructure.openai_provider import _OPENAI_PRICING


def _default(name: str) -> str:
    """Read a field default without constructing Settings (which needs secrets)."""
    from app.core.config import Settings

    return Settings.model_fields[name].default


# ── the retirement guard ────────────────────────────────────────────────────


def test_gemini_default_is_an_alias_not_a_pinned_version():
    """THE regression. `gemini-2.0-flash` was the default and is now 404."""
    model = _default("GEMINI_GENERATION_MODEL")
    assert model.endswith("-latest"), (
        f"GEMINI_GENERATION_MODEL={model!r} is a pinned version. Google retired every "
        "pinned Gemini 2.x id on 2026-07-22; use a '-latest' alias."
    )


@pytest.mark.parametrize(
    "retired",
    ["gemini-2.0-flash", "gemini-2.0-flash-lite", "gemini-2.5-flash", "gemini-2.5-pro"],
)
def test_no_retired_gemini_id_is_the_default(retired):
    """Named individually so a future regression says which id came back."""
    assert _default("GEMINI_GENERATION_MODEL") != retired


# ── pricing coverage ────────────────────────────────────────────────────────


def test_gemini_default_model_is_priced():
    """An unpriced model still runs — it just bills at the fallback rate with no
    error, so cost telemetry silently stops meaning anything."""
    model = _default("GEMINI_GENERATION_MODEL")
    assert model in _GEMINI_PRICING, f"{model!r} missing from _GEMINI_PRICING"


def test_openai_default_model_is_priced():
    model = _default("OPENAI_GENERATION_MODEL")
    assert model in _OPENAI_PRICING, f"{model!r} missing from _OPENAI_PRICING"


def test_retired_gemini_ids_stay_priced():
    """Historical plan-ledger rows still carry these ids; re-costing an old plan
    must not use today's rates for a model it never ran on."""
    for old in ("gemini-2.5-pro", "gemini-2.0-flash", "gemini-1.5-pro"):
        assert old in _GEMINI_PRICING, f"removing {old!r} would re-cost historical plans wrongly"


def test_pricing_entries_are_well_formed():
    for model, rates in _GEMINI_PRICING.items():
        assert len(rates) == 2, model
        inp, out = rates
        assert inp > 0 and out > 0, f"{model} has a non-positive rate"
        assert out >= inp, f"{model}: output should not be cheaper than input"


def test_fallback_pricing_exists_and_is_not_free():
    """A model we forgot must not be costed at zero — that would hide spend."""
    inp, out = _DEFAULT_GEMINI_PRICING
    assert inp > 0 and out > 0
