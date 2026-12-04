"""Unit tests for :mod:`app.services.model_capabilities`.

These tests exist specifically to prevent recurrence of the 2026-04-22 test
failure where ``temperature`` was sent to ``claude-opus-4-7`` and rejected
with HTTP 400. If any of these assertions starts failing, the fix has
regressed and plan generation will start returning WITHHELD again.
"""

from __future__ import annotations


from app.services.model_capabilities import (
    DEFAULT_CAPABILITIES,
    MODEL_CAPABILITIES,
    ModelCapabilities,
    get_capabilities,
    known_model_ids,
)


# ---------------------------------------------------------------------------
# Profile correctness
# ---------------------------------------------------------------------------

def test_opus_4_7_rejects_all_sampling_params():
    """Opus 4.7 must not accept temperature, top_p, or top_k — Anthropic API
    rejects these with HTTP 400. Regression guard for the 2026-04-22 bug."""
    caps = get_capabilities("claude-opus-4-7")
    assert caps.supports_temperature is False
    assert caps.supports_top_p is False
    assert caps.supports_top_k is False


def test_opus_4_7_uses_adaptive_thinking_only():
    """Opus 4.7 only accepts thinking.type='adaptive'. The earlier
    budget_tokens mode returns 400."""
    caps = get_capabilities("claude-opus-4-7")
    assert caps.supports_adaptive_thinking is True
    assert caps.supports_budget_tokens_thinking is False


def test_opus_4_6_accepts_sampling_and_both_thinking_modes():
    """Earlier Opus keeps full feature set for backward compat."""
    caps = get_capabilities("claude-opus-4-6")
    assert caps.supports_temperature is True
    assert caps.supports_top_p is True
    assert caps.supports_top_k is True
    assert caps.supports_budget_tokens_thinking is True


def test_haiku_no_extended_thinking_but_allows_sampling():
    """Haiku accepts sampling params but has no extended thinking."""
    caps = get_capabilities("claude-haiku-4-5-20251001")
    assert caps.supports_temperature is True
    assert caps.supports_adaptive_thinking is False
    assert caps.supports_budget_tokens_thinking is False


# ---------------------------------------------------------------------------
# Prefix matching
# ---------------------------------------------------------------------------

def test_dated_variant_matches_base_profile():
    """Dated model ids (e.g. ``claude-opus-4-7-20260101``) inherit the base
    profile. This is critical: when Anthropic stamps a dated variant, the
    capability check must continue to work without a registry update."""
    assert (
        get_capabilities("claude-opus-4-7-20260101")
        == get_capabilities("claude-opus-4-7")
    )


def test_longest_prefix_wins():
    """``claude-opus-4-7`` must not be matched by a shorter hypothetical
    ``claude-opus-4`` entry."""
    caps47 = get_capabilities("claude-opus-4-7")
    caps46 = get_capabilities("claude-opus-4-6")
    assert caps47 is not caps46
    assert caps47.supports_temperature != caps46.supports_temperature


def test_case_insensitive_match():
    assert get_capabilities("CLAUDE-OPUS-4-7") == get_capabilities("claude-opus-4-7")


# ---------------------------------------------------------------------------
# Safe defaults (forward-compatibility)
# ---------------------------------------------------------------------------

def test_unknown_model_defaults_to_restrictive():
    """An unknown model must default to the restrictive profile. Anthropic's
    direction of travel is removing sampling params; an unknown model is
    most likely a future Opus/Sonnet where sending temperature will 400."""
    caps = get_capabilities("claude-opus-5-0-future")
    assert caps.supports_temperature is False
    assert caps.supports_top_p is False
    assert caps.supports_top_k is False


def test_none_and_empty_return_defaults():
    assert get_capabilities(None) is DEFAULT_CAPABILITIES
    assert get_capabilities("") is DEFAULT_CAPABILITIES


def test_default_capabilities_are_restrictive():
    """DEFAULT_CAPABILITIES must be the restrictive profile. If someone
    swaps this to a permissive default by mistake, unknown models will
    silently 400 against Anthropic — regression guard."""
    assert DEFAULT_CAPABILITIES.supports_temperature is False
    assert DEFAULT_CAPABILITIES.supports_top_p is False
    assert DEFAULT_CAPABILITIES.supports_top_k is False


# ---------------------------------------------------------------------------
# Registry hygiene
# ---------------------------------------------------------------------------

def test_registry_is_non_empty():
    assert len(list(known_model_ids())) >= 4


def test_all_registry_values_are_ModelCapabilities():
    for key, caps in MODEL_CAPABILITIES.items():
        assert isinstance(caps, ModelCapabilities), f"{key} -> {type(caps)}"
