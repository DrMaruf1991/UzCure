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

from app.features.plan_generation.infrastructure.openai_provider import (
    _OPENAI_PRICING,
    routing_models,
)


def _default(name: str) -> str:
    """Read a field default without constructing Settings (which needs secrets)."""
    from app.core.config import Settings

    return Settings.model_fields[name].default


# The Gemini adapter was deleted with the other unadmitted adapters (LM-23);
# its retirement guard went with it. The engine's models are the routed ones.


def test_openai_default_model_is_priced():
    model = _default("OPENAI_GENERATION_MODEL")
    assert model in _OPENAI_PRICING, f"{model!r} missing from _OPENAI_PRICING"


def test_every_routed_model_is_priced():
    for tier, model in routing_models().items():
        assert model in _OPENAI_PRICING, f"routed {tier} model {model!r} is unpriced"
