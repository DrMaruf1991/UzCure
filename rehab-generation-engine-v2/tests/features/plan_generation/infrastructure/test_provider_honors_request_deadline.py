"""Every provider must honour `LLMRequest.deadline_s`. Only one of four did.

`LLMRequest.deadline_s` documents itself as "Per-request wall-clock deadline
(seconds) for THIS provider call ... Enforced by the provider via
asyncio.wait_for". The use case computes it deliberately — a short grace on the
thinking/auto-tool call so a stalled generation cuts over early, and the full
budget on the forced-tool recovery (`_forced_recovery_deadline_s`).

Only `anthropic_provider` ever read it. `openai_provider`
and `gemini_provider` pass their own static client timeout and ignore the
request entirely — so the whole timeout budget in `settings.timeout_profile_for`
(720/660/660 for the configured claude-opus-4-8) is INERT for three of four
providers, including whichever one is currently primary.

LIVE-CONFIRMED, 2026-07-26: a uz-cyrl plan failed at 301.8s and 303.0s on two
independent runs — exactly `LLM_TIMEOUT_OPENAI` (300), while en/ru/uz finished in
206-235s on identical case text. Uzbek Cyrillic needs the most output tokens of
the four languages, so it is the one that does not fit under a cap the pipeline
believed it had already raised to 660s. The doctor was told "The AI service is
temporarily unavailable" — blaming upstream for a local cap.

This is the second time this exact cap has bitten: `LLM_TIMEOUT_OPENAI`'s own
docstring records being raised 90 -> 300 because "a complex Uzbek plan needs
>90s". Raising the constant again without wiring the per-request deadline would
just move the wall.
"""

from __future__ import annotations

import inspect

import pytest

from app.features.plan_generation.application.ports import LLMRequest

# The Anthropic and Gemini adapters were deleted (LM-23): the router runs only
# the OpenAI adapter, so it is the one provider whose deadline contract binds.
PROVIDER_MODULES = [
    "openai_provider",
]


def _module(name):
    import importlib

    return importlib.import_module(f"app.features.plan_generation.infrastructure.{name}")


@pytest.mark.parametrize("mod_name", PROVIDER_MODULES)
def test_provider_reads_the_request_deadline(mod_name):
    """A provider that never mentions deadline_s cannot be honouring it."""
    src = inspect.getsource(_module(mod_name))
    assert "deadline_s" in src, (
        f"{mod_name} never reads req.deadline_s — the per-request budget the use "
        "case computes is silently discarded and the call runs to this provider's "
        "own static timeout instead"
    )


@pytest.mark.parametrize("mod_name", ["openai_provider"])
def test_provider_exposes_effective_deadline_helper(mod_name):
    """The bound must be min(request, configured ceiling) — same rule Anthropic
    uses — so a request can tighten the deadline but never exceed the ceiling."""
    mod = _module(mod_name)
    assert hasattr(mod, "_effective_deadline_s") or "_effective_deadline_s" in inspect.getsource(
        mod
    ), f"{mod_name} has no shared effective-deadline computation"


def test_effective_deadline_is_the_min_of_request_and_ceiling():
    from app.features.plan_generation.infrastructure.openai_provider import (
        _effective_deadline_s,
    )

    # A request may TIGHTEN the deadline (early cutover).
    assert _effective_deadline_s(30.0, 300.0) == 30.0
    # A request may NOT exceed the provider's configured ceiling.
    assert _effective_deadline_s(9000.0, 300.0) == 300.0
    # No request deadline → the ceiling.
    assert _effective_deadline_s(None, 300.0) == 300.0


def test_openai_ceiling_is_not_below_the_pipeline_budget():
    """The cap that actually failed live, under the one generation clock.

    Every request is cut to what remains of the 240 s attempt deadline
    (dispatch_budget.bind_to_generation_deadline), so the routed leaf's ceiling
    must never be below the longest deadline a bound request can carry: a
    ceiling below that silently overrides the budget, which is how a 300 s wall
    produced "the AI service is temporarily unavailable" on a plan that simply
    needed longer. It must not exceed the deadline either (V2-C85): beyond it,
    it only lengthened how long an unrecorded call held the patient.
    """
    from app.core.config import Settings
    from app.features.plan_generation.application.dispatch_budget import (
        GENERATION_DEADLINE_SECONDS,
        GENERATION_FINALIZATION_RESERVE_SECONDS,
        routed_leaf_ceiling_seconds,
    )

    # Unset by default: the ceiling is DERIVED from the attempt deadline
    # (decision D-1), not a second number.
    assert Settings.model_fields["LLM_TIMEOUT_OPENAI"].default is None
    ceiling = routed_leaf_ceiling_seconds()
    longest_bound_call = GENERATION_DEADLINE_SECONDS - GENERATION_FINALIZATION_RESERVE_SECONDS
    assert longest_bound_call <= ceiling <= GENERATION_DEADLINE_SECONDS, (
        f"LLM_TIMEOUT_OPENAI={ceiling}s must cover a bound call ({longest_bound_call}s) "
        f"and stay within the {GENERATION_DEADLINE_SECONDS}s generation deadline"
    )


def test_request_carries_the_deadline_contract():
    """Guard the field itself: if deadline_s is dropped, the tests above go green
    for the wrong reason."""
    assert "deadline_s" in LLMRequest.__dataclass_fields__


# ──────────────────────────────────────────────────────────────────────────
# The deadline must be SIGNALLED in the one type the recovery listens for.
#
# use_case catches `except (ToolCallMissingError, TimeoutError)` to cut over to
# a forced-tool call (thinking off, fast) — the recovery built for a stalled
# thinking generation. A provider that raises anything else falls through to the
# generic handler and becomes LLM_UPSTREAM_ERROR immediately, so the recovery is
# unreachable. Only anthropic_provider raised TimeoutError, which is why the
# cutover only ever worked there.
# ──────────────────────────────────────────────────────────────────────────


_PROVIDER_CLASSES = {
    "openai_provider": "OpenAILLMProvider",
}


@pytest.mark.parametrize("mod_name", PROVIDER_MODULES)
@pytest.mark.asyncio
async def test_deadline_breach_is_raised_as_timeout_error(mod_name):
    """Resolved on the CLASS, not the module text: a provider may inherit
    call_with_tool from another module, and grepping the file would miss the real
    handler."""
    cls = getattr(_module(mod_name), _PROVIDER_CLASSES[mod_name])
    if mod_name == "openai_provider":
        from types import SimpleNamespace
        from tests.unit.test_candidate_durable_recovery import request

        async def timed_out(**kwargs):
            raise TimeoutError("controlled transport timeout")

        # Built through the real constructor, so every setting the adapter
        # reads exists; only the network client is a double.
        provider = cls(
            client=SimpleNamespace(responses=SimpleNamespace(create=timed_out)),
            model="gpt-5.6-luna",
            api_key="test-key",
            timeout_seconds=10,
            author_fast_enabled=False,
            rehab_fast_enabled=False,
            rehab_author_model="",
        )
        with pytest.raises(TimeoutError) as caught:
            await provider.call_with_tool(request())
        assert caught.value.effective_deadline_s == 10
        assert caught.value.deadline_ceiling_reached is True
        return
    src = inspect.getsource(cls.call_with_tool)
    assert "raise TimeoutError(" in src, (
        f"{mod_name}.call_with_tool does not raise TimeoutError when its deadline "
        "expires, so use_case cannot cut over to the forced-tool recovery — the "
        "job fails outright instead of falling back"
    )
    assert "raise RuntimeError(" not in src, (
        f"{mod_name} still raises RuntimeError on a deadline breach"
    )
