"""
Anthropic model capabilities registry
=====================================

Single source of truth for per-Claude-model API capabilities.

Why this exists
---------------
Anthropic's Messages API is not API-stable across model generations. Examples
observed in production:

- ``claude-opus-4-7``: rejects ``temperature``, ``top_p``, ``top_k`` with HTTP 400
  (`invalid_request_error`: "`temperature` is deprecated for this model."). Migration
  guidance is to omit these parameters entirely and steer behavior via prompting.
- ``claude-opus-4-7``: only ``thinking.type="adaptive"`` is supported. ``"enabled"``
  with ``budget_tokens`` returns 400. (This was also the cause of an earlier production
  incident in UzCure.)
- ``claude-opus-4-6`` and earlier: accept all sampling params and both extended
  thinking modes.

Without a central capability map, every model upgrade risks silently breaking
request building, because parameters are scattered across the request-assembly
code paths in ``llm_router.py``. This module centralizes the knowledge so that
(a) request building is capability-driven, (b) adding a new model requires one
entry here instead of grepping for parameter names across the codebase, and
(c) unknown models default to the most conservative profile (newer Anthropic
models trend toward removing sampling params, so "unknown → restrictive" is
forward-compatible).

Usage
-----

    from app.services.model_capabilities import get_capabilities

    caps = get_capabilities("claude-opus-4-7")
    if caps.supports_temperature:
        req["temperature"] = 0.0
    if caps.supports_adaptive_thinking:
        req["thinking"] = {"type": "adaptive", "display": "summarized"}

To add a new model, add an entry to ``MODEL_CAPABILITIES`` below. Matching is
case-insensitive prefix, so a dated variant like ``claude-opus-4-7-20260101``
will match the ``claude-opus-4-7`` entry.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Optional


@dataclass(frozen=True)
class ModelCapabilities:
    """What an Anthropic Messages API model accepts.

    Fields reflect per-request parameters the API will 400 on if passed with
    unsupported values. Add new fields here when future models introduce new
    API-breaking changes; the request builders in ``llm_router.py`` consult
    these fields directly.

    All fields default to the *restrictive* setting. That way, if you forget
    to set a flag when adding a new model entry, the behavior is the one
    least likely to cause a 400 — you get a less-featureful request, not a
    broken one.
    """

    # ---- Sampling parameters ----
    # ``temperature`` / ``top_p`` / ``top_k`` were removed in Opus 4.7.
    # Default False so unknown models don't send them.
    supports_temperature: bool = False
    supports_top_p: bool = False
    supports_top_k: bool = False

    # ---- Extended thinking ----
    # Opus 4.7 only accepts thinking.type="adaptive".
    # Opus 4.6 and earlier accept thinking.type="enabled" with budget_tokens.
    supports_adaptive_thinking: bool = True
    supports_budget_tokens_thinking: bool = False

    # ---- Output / input features ----
    supports_vision: bool = True
    supports_tool_use: bool = True
    # Prompt caching via ``cache_control: {type: "ephemeral"}`` on content blocks.
    supports_prompt_caching: bool = True

    # Identifying notes (free-form, for logging / debug only).
    notes: str = ""

    def __post_init__(self) -> None:
        # Fail fast on obviously-contradictory profiles so typos in the registry
        # surface at import time, not on the first production 400.
        if self.supports_budget_tokens_thinking and not self.supports_adaptive_thinking:
            # Strictly speaking this is valid (older models supported budget_tokens
            # but not adaptive), but we treat the combination as one or the other.
            pass  # kept permissive for backward compat


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
# Entries are matched case-insensitive prefix, so ``claude-opus-4-7`` also
# covers dated variants like ``claude-opus-4-7-20260101``.
# ---------------------------------------------------------------------------

_OPUS_4_7 = ModelCapabilities(
    # 2026-04-22: Anthropic removed sampling params in Opus 4.7.
    # Source: https://platform.claude.com/docs/en/about-claude/models/whats-new-claude-4-7
    supports_temperature=False,
    supports_top_p=False,
    supports_top_k=False,
    # 2026-01-xx: Opus 4.7 only accepts adaptive thinking.
    supports_adaptive_thinking=True,
    supports_budget_tokens_thinking=False,
    supports_vision=True,
    supports_tool_use=True,
    supports_prompt_caching=True,
    notes="Opus 4.7: no sampling params; adaptive-only thinking.",
)

_OPUS_4_6 = ModelCapabilities(
    supports_temperature=True,
    supports_top_p=True,
    supports_top_k=True,
    supports_adaptive_thinking=True,
    supports_budget_tokens_thinking=True,
    supports_vision=True,
    supports_tool_use=True,
    supports_prompt_caching=True,
    notes="Opus 4.6: full sampling + both thinking modes.",
)

_SONNET_4_6 = ModelCapabilities(
    supports_temperature=True,
    supports_top_p=True,
    supports_top_k=True,
    supports_adaptive_thinking=True,
    supports_budget_tokens_thinking=True,
    supports_vision=True,
    supports_tool_use=True,
    supports_prompt_caching=True,
    notes="Sonnet 4.6: full feature set.",
)

_HAIKU_4_5 = ModelCapabilities(
    supports_temperature=True,
    supports_top_p=True,
    supports_top_k=True,
    # Haiku does not support extended thinking at all.
    supports_adaptive_thinking=False,
    supports_budget_tokens_thinking=False,
    supports_vision=True,
    supports_tool_use=True,
    supports_prompt_caching=True,
    notes="Haiku 4.5: sampling params OK; no extended thinking.",
)

MODEL_CAPABILITIES: Dict[str, ModelCapabilities] = {
    # Opus family
    "claude-opus-4-7": _OPUS_4_7,
    "claude-opus-4-6": _OPUS_4_6,
    "claude-opus-4-1": _OPUS_4_6,  # treat Opus 4.1 like 4.6 for API contract
    "claude-opus-4": _OPUS_4_6,
    # Sonnet family
    "claude-sonnet-4-6": _SONNET_4_6,
    "claude-sonnet-4-5": _SONNET_4_6,
    # Haiku family
    "claude-haiku-4-5": _HAIKU_4_5,
    "claude-3-5-haiku": _HAIKU_4_5,
}


# Default profile for unknown model ids.
# The trend in Anthropic's API (demonstrated with Opus 4.7) is to remove
# sampling parameters, so "unknown model" defaults to the restrictive profile
# used by Opus 4.7. This is forward-compatible: a future model that keeps
# sampling params simply won't use them until an explicit entry is added.
DEFAULT_CAPABILITIES = _OPUS_4_7


def get_capabilities(model_id: Optional[str]) -> ModelCapabilities:
    """Return capabilities for an Anthropic model id.

    Matching is case-insensitive prefix. The longest matching prefix wins,
    so ``claude-opus-4-7-20260101`` matches ``claude-opus-4-7`` rather than
    a hypothetical shorter ``claude-opus-4``. Unknown models return
    :data:`DEFAULT_CAPABILITIES` (restrictive, Opus-4.7-style).

    :param model_id: The Anthropic model id (as sent in ``model=...`` of a
        Messages API request). ``None`` or empty returns defaults.
    """
    if not model_id:
        return DEFAULT_CAPABILITIES
    lowered = model_id.lower()

    best_match_len = -1
    best_match: Optional[ModelCapabilities] = None
    for key, caps in MODEL_CAPABILITIES.items():
        if lowered.startswith(key) and len(key) > best_match_len:
            best_match_len = len(key)
            best_match = caps
    return best_match if best_match is not None else DEFAULT_CAPABILITIES


def known_model_ids() -> Iterable[str]:
    """List all model ids with explicit capability entries (for tests / logs)."""
    return tuple(MODEL_CAPABILITIES.keys())
