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
could hit.
"""

from __future__ import annotations

from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.infrastructure.fallback_provider import (
    _failure_disposition_for_request,
)
from app.services.llm_error_classifier import (
    ProviderFailureKind,
    classify_provider_failure,
)

_REQ = LLMRequest(system=[], user_message="", tool_schema={}, tool_name="t")


def _moves(exc):
    return _failure_disposition_for_request(exc, _REQ).failover


class _Err(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status_code = status


DEEPSEEK_LIVE = (
    "Error code: 400 - {'error': {'message': 'The supported API model names are "
    "deepseek-v4-pro or deepseek-v4-flash, but you passed deepseek-chat.', "
    "'type': 'invalid_request_error'}}"
)


def test_the_exact_live_deepseek_error_is_a_capability_fault_that_stays_on_its_leg():
    exc = _Err(DEEPSEEK_LIVE, 400)
    assert classify_provider_failure(exc).kind is ProviderFailureKind.CAPABILITY_UNAVAILABLE
    assert _moves(exc) is False


def test_auth_and_not_found_stay_on_their_leg():
    for status in (401, 403, 404):
        assert _moves(_Err("nope", status)) is False


def test_a_request_level_400_is_still_terminal():
    """Unchanged: a bad schema fails identically everywhere, so failing over
    would just waste a second full generation."""
    exc = _Err("Error code: 400 - invalid tool schema: 'phases' is required", 400)
    assert classify_provider_failure(exc).kind is ProviderFailureKind.REQUEST_INVALID
    assert _moves(exc) is False


def test_422_is_still_terminal():
    assert _moves(_Err("unprocessable", 422)) is False


def test_transient_5xx_unchanged():
    assert _moves(_Err("upstream connect error", 503)) is True
