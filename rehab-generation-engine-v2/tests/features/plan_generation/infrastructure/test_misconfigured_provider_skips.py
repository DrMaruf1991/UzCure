"""A misconfigured MODEL NAME is a capability fault, not a request defect.

LIVE-CONFIRMED 2026-07-26 — recorded cause chain of a failed uz-cyrl plan:

    openai 503 (upstream connect error)  -> genuine blip, fail over
 -> deepseek 400 "The supported API model names are deepseek-v4-pro or
    deepseek-v4-flash, but you passed deepseek-chat"
 -> chain aborted; Anthropic and Gemini never tried.

At the time, treating a model-name 400 like a request-level 400 turned one
stale config row into a total generation outage. Under C2 (P1-T6) a model-name
400 classifies as CAPABILITY_UNAVAILABLE and now stays on its own leg rather
than failing over — the same policy that keeps a 429 or a forced-tool miss off
the next provider (a backup would fail identically on the same bad model
name). DeepSeek itself is separately removed from `_PROVIDER_BUILDERS` (owner
decision, 2026-07-27; see `test_deepseek_is_removed.py`), so a stale
"deepseek" row is skipped before it can ever reach this classification — these
tests pin the classification generically, for any provider a bad model name
could hit. The failover chain itself was deleted with the unadmitted adapters
(LM-23); what remains is the classification every failure path reads.
"""

from __future__ import annotations

from app.services.llm_error_classifier import (
    ProviderFailureKind,
    classify_provider_failure,
)


class _Err(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status_code = status


DEEPSEEK_LIVE = (
    "Error code: 400 - {'error': {'message': 'The supported API model names are "
    "deepseek-v4-pro or deepseek-v4-flash, but you passed deepseek-chat.', "
    "'type': 'invalid_request_error'}}"
)


def test_the_exact_live_deepseek_error_is_a_capability_fault():
    exc = _Err(DEEPSEEK_LIVE, 400)
    assert classify_provider_failure(exc).kind is ProviderFailureKind.CAPABILITY_UNAVAILABLE


def test_a_request_level_400_is_still_terminal():
    """A bad schema fails identically everywhere."""
    exc = _Err("Error code: 400 - invalid tool schema: 'phases' is required", 400)
    assert classify_provider_failure(exc).kind is ProviderFailureKind.REQUEST_INVALID
