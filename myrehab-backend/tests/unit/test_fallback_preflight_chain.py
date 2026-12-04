"""Chain-aware startup preflight for the LLM fallback chain.

WHAT BROKE. On 2026-07-22 production crash-looped for hours. The boot log said,
three lines apart, on every cycle:

    INFO   llm_fallback_chain_active order=['anthropic', 'openai']
    ERROR  [CRITICAL] LLM preflight FAILED  model=claude-opus-4-8
           error=bad_request  'Your credit balance is too low...'
    RuntimeError: Deployment blocked

A working anthropic->openai chain was built, with OpenAI keyed and healthy, and
the app then refused to boot because the PRIMARY's billing balance was empty.
Authentication and patient records went down with it — for a condition the
runtime is explicitly designed to survive.

THE PROPERTY UNDER TEST. The boot gate exists to stop a deploy that CANNOT
SERVE. A chain with at least one healthy leg can serve, so it boots (degraded).
Only a chain where every leg fails blocks boot.
"""

import asyncio

import pytest

from app.features.plan_generation.infrastructure.fallback_provider import (
    FallbackLLMProvider,
)


class _Leg:
    """Minimal provider stand-in exposing just what preflight() touches."""

    def __init__(self, result=None, *, model="m", raises=None):
        self._model = model
        self._result = result
        self._raises = raises

    async def preflight(self):
        if self._raises is not None:
            raise self._raises
        return self._result


class _LegWithoutPreflight:
    """A provider that never implemented preflight() — the D-03 shape."""

    def __init__(self, model="m"):
        self._model = model


def _ok(model="primary-model"):
    return {
        "ok": True,
        "provider": "P",
        "model": model,
        "error_type": None,
        "message": "ok",
        "latency_ms": 5,
    }


def _fail(error_type="bad_request", transient=False, msg="boom"):
    return {
        "ok": False,
        "transient": transient,
        "provider": "P",
        "model": "m",
        "error_type": error_type,
        "message": msg,
        "latency_ms": 1,
    }


def chain(primary, fallback, pname="anthropic", fname="openai"):
    return FallbackLLMProvider(
        primary=primary, fallback=fallback, primary_name=pname, fallback_name=fname
    )


def run(c):
    return asyncio.run(c.preflight())


# ── the 2026-07-22 regression ───────────────────────────────────────────────

CREDIT_ERROR = _fail(
    "bad_request",
    transient=False,
    msg="Your credit balance is too low to access the Anthropic API.",
)


def test_dead_primary_with_healthy_backup_boots():
    """THE regression. Before the fix this returned ok=False and main.py raised
    RuntimeError, taking the whole platform down."""
    pf = run(chain(_Leg(CREDIT_ERROR), _Leg(_ok("gpt-4o"))))
    assert pf["ok"] is True, "a chain with a healthy backup must boot"
    assert pf["degraded"] is True


def test_degraded_boot_names_the_failed_leg():
    """An operator must be able to see WHICH provider died without reading logs
    line by line — the original incident was diagnosed only from a stack trace."""
    pf = run(chain(_Leg(CREDIT_ERROR), _Leg(_ok())))
    failed = pf["degraded_from"]
    assert failed[0]["provider"] == "anthropic"
    assert failed[0]["error_type"] == "bad_request"
    assert "credit balance" in failed[0]["message"]
    assert "DEGRADED" in pf["message"]


def test_degraded_message_names_the_leg_that_actually_serves():
    """THE 2026-07-25 REGRESSION. /health reported

        "primary 'openai' failed preflight (transient_upstream);
         serving via 'deepseek'. Plan generation is DEGRADED."

    while model=claude-opus-4-8 — i.e. it named a DEAD provider as the one
    serving. Live cause: openai was out of quota (429 insufficient_quota) AND
    deepseek was pinned to a model the vendor had retired (400), so anthropic
    was carrying every plan. An operator reading that message chases the wrong
    vendor mid-incident, which is exactly what the DeepSeek preflight override
    was written to prevent.

    Shape: openai -> (deepseek -> anthropic), with only anthropic healthy.
    """
    inner = chain(
        _Leg(_fail("bad_request", msg="retired model")),
        _Leg({**_ok("claude-opus-4-8"), "provider": "anthropic"}),
        pname="deepseek",
        fname="anthropic",
    )
    pf = run(chain(_Leg(_fail("transient_upstream", transient=True)), inner,
                   pname="openai", fname="deepseek"))

    assert pf["ok"] is True
    assert pf["degraded"] is True
    # The serving leg is anthropic, NOT the nested chain's head (deepseek).
    assert "serving via 'anthropic'" in pf["message"]
    assert "serving via 'deepseek'" not in pf["message"]
    # The message must stay consistent with the model actually reported.
    assert pf["model"] == "claude-opus-4-8"
    # Both dead legs are still named, innermost-last, so nothing is hidden.
    assert [d["provider"] for d in pf["degraded_from"]] == ["openai", "deepseek"]


def test_healthy_primary_is_not_marked_degraded():
    pf = run(chain(_Leg(_ok()), _Leg(_ok())))
    assert pf["ok"] is True
    assert not pf.get("degraded")


def test_healthy_primary_does_not_probe_the_backup():
    """The primary answering is sufficient; probing every leg on every boot would
    burn quota on providers we do not need."""
    called = {"n": 0}

    class _Counting(_Leg):
        async def preflight(self):
            called["n"] += 1
            return _ok()

    run(chain(_Leg(_ok()), _Counting(_ok())))
    assert called["n"] == 0


# ── the gate still does its job ─────────────────────────────────────────────


def test_all_legs_failing_still_blocks_boot():
    """The deploy-safety intent must survive: a chain that cannot serve at all is
    exactly what this gate exists to stop."""
    pf = run(
        chain(
            _Leg(_fail("not_found_error", msg="phantom model")),
            _Leg(_fail("authentication_error", msg="revoked key")),
        )
    )
    assert pf["ok"] is False
    assert pf["transient"] is False, "two deterministic failures must block boot"
    assert "no usable provider" in pf["message"]
    # Both legs named, so the operator can fix both rather than one at a time.
    assert "anthropic" in pf["message"] and "openai" in pf["message"]


def test_one_transient_failure_does_not_harden_into_a_boot_block():
    """If either leg failed transiently the chain may recover on retry, so the
    result stays transient — main.py logs and boots instead of raising."""
    pf = run(
        chain(
            _Leg(_fail("overloaded_error", transient=True)),
            _Leg(_fail("not_found_error", transient=False)),
        )
    )
    assert pf["ok"] is False
    assert pf["transient"] is True


# ── robustness ──────────────────────────────────────────────────────────────


def test_backup_that_raises_is_treated_as_failed_not_fatal():
    """A backup blowing up inside preflight must not abort the sweep — otherwise
    one broken SDK takes down boot exactly like the incident did."""
    pf = run(chain(_Leg(CREDIT_ERROR), _Leg(None, raises=RuntimeError("sdk exploded"))))
    assert pf["ok"] is False
    assert pf["transient"] is True, "an exception is not proof of misconfiguration"


def test_backup_without_preflight_cannot_rescue_a_dead_primary():
    """A leg we could not validate is not evidence that the chain can serve."""
    pf = run(chain(_Leg(CREDIT_ERROR), _LegWithoutPreflight()))
    assert pf["ok"] is False
    assert pf["transient"] is True


def test_nested_chain_reaches_the_third_leg():
    """Fallback(A, Fallback(B, C)) with A and B dead must still boot on C."""
    inner = chain(_Leg(CREDIT_ERROR), _Leg(_ok("gemini-pro")), "openai", "gemini")
    outer = chain(_Leg(CREDIT_ERROR), inner, "anthropic", "openai-chain")
    pf = run(outer)
    assert pf["ok"] is True
    assert pf["degraded"] is True
    # Both dead legs are reported, outermost first.
    assert [d["provider"] for d in pf["degraded_from"]][:2] == ["anthropic", "openai"]


def test_nested_chain_with_every_leg_dead_blocks_boot():
    inner = chain(
        _Leg(_fail("not_found_error")), _Leg(_fail("not_found_error")), "openai", "gemini"
    )
    outer = chain(_Leg(_fail("not_found_error")), inner, "anthropic", "openai-chain")
    pf = run(outer)
    assert pf["ok"] is False
    assert pf["transient"] is False


@pytest.mark.parametrize(
    "err", ["bad_request", "authentication_error", "permission_error", "not_found_error"]
)
def test_any_primary_failure_type_can_be_rescued_by_a_healthy_backup(err):
    """The rescue is about whether the CHAIN can serve, not about which error the
    primary returned. Billing, revoked key, phantom model — all the same
    question: is there another leg that works?"""
    pf = run(chain(_Leg(_fail(err)), _Leg(_ok())))
    assert pf["ok"] is True and pf["degraded"] is True
