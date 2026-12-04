"""Unit tests for :mod:`app.services.llm_error_classifier`.

These tests guard two properties that together prevent the 2026-04-22
circuit-breaker-poisoning incident from recurring:

1. A request-side 4xx (like the ``temperature is deprecated`` 400) must
   classify as NON_TRANSIENT — the breaker must not be poisoned.
2. A genuine provider-health signal (5xx, 429, timeout) must classify as
   TRANSIENT — the breaker *should* count these so it can open.
"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import anthropic
import pytest

from app.services.llm_error_classifier import (
    ErrorClass,
    classify_error,
    is_transient,
    should_count_for_breaker,
    should_retry,
)


# ---------------------------------------------------------------------------
# Helpers — build typed Anthropic SDK exceptions with a status_code
# ---------------------------------------------------------------------------

def _mock_response(status_code: int) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    return resp


def _make_typed(cls: type, status_code: int, message: str = "test") -> Exception:
    """Instantiate an anthropic SDK exception of the given type with a
    status_code attribute. SDK signatures accept ``message, response, body``.
    """
    try:
        inst = cls(message=message, response=_mock_response(status_code), body=None)
    except TypeError:
        # Some versions of the SDK have different constructors — fall back to a
        # plain Exception with the same status_code attr, preserving the type.
        inst = cls.__new__(cls)
        Exception.__init__(inst, message)
    inst.status_code = status_code
    return inst


# ---------------------------------------------------------------------------
# Typed classification
# ---------------------------------------------------------------------------

def test_bad_request_error_is_non_transient():
    """The exact bug class from the 2026-04-22 failure."""
    exc = _make_typed(anthropic.BadRequestError, 400,
                      "`temperature` is deprecated for this model.")
    assert classify_error(exc) is ErrorClass.NON_TRANSIENT
    assert should_retry(exc) is False
    assert should_count_for_breaker(exc) is False


def test_authentication_error_is_non_transient():
    exc = _make_typed(anthropic.AuthenticationError, 401, "bad key")
    assert classify_error(exc) is ErrorClass.NON_TRANSIENT


def test_permission_denied_is_non_transient():
    exc = _make_typed(anthropic.PermissionDeniedError, 403)
    assert classify_error(exc) is ErrorClass.NON_TRANSIENT


def test_not_found_is_non_transient():
    exc = _make_typed(anthropic.NotFoundError, 404)
    assert classify_error(exc) is ErrorClass.NON_TRANSIENT


def test_rate_limit_error_is_transient():
    """429 is a canonical transient error — the server is asking us to retry."""
    exc = _make_typed(anthropic.RateLimitError, 429)
    assert classify_error(exc) is ErrorClass.TRANSIENT
    assert should_retry(exc) is True
    assert should_count_for_breaker(exc) is True


def test_internal_server_error_is_transient():
    exc = _make_typed(anthropic.InternalServerError, 500)
    assert classify_error(exc) is ErrorClass.TRANSIENT


def test_api_timeout_is_transient():
    """SDK timeout subclass."""
    exc = anthropic.APITimeoutError(request=MagicMock())
    assert classify_error(exc) is ErrorClass.TRANSIENT


def test_plain_asyncio_timeout_is_transient():
    exc = asyncio.TimeoutError()
    assert classify_error(exc) is ErrorClass.TRANSIENT


# ---------------------------------------------------------------------------
# Generic APIStatusError bucket routing
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("code", [500, 502, 503, 504, 529])
def test_5xx_via_api_status_error_is_transient(code):
    exc = _make_typed(anthropic.APIStatusError, code)
    assert classify_error(exc) is ErrorClass.TRANSIENT


@pytest.mark.parametrize("code", [400, 401, 403, 404, 409, 422])
def test_4xx_via_api_status_error_is_non_transient(code):
    exc = _make_typed(anthropic.APIStatusError, code)
    assert classify_error(exc) is ErrorClass.NON_TRANSIENT


# ---------------------------------------------------------------------------
# Keyword fallback for wrapped exceptions
# ---------------------------------------------------------------------------

def test_keyword_fallback_transient_for_rate_limit_in_message():
    """A transport exception's text is still read (DPB-5 keeps the fallback for
    exceptions from the provider or its network stack)."""
    import httpx

    assert classify_error(httpx.HTTPError("rate limit hit")) is ErrorClass.TRANSIENT


def test_keyword_fallback_non_transient_for_400_in_message():
    import httpx

    assert classify_error(httpx.HTTPError("HTTP 400 Bad Request")) is ErrorClass.NON_TRANSIENT


def test_a_plain_exception_text_is_not_a_provider_reply():
    """DPB-5: a plain/local exception's message is never read as a status. It
    is UNKNOWN, which is never retried and never fails over."""
    for message in ("rate limit hit", "HTTP 400 Bad Request", "schema has 1500 properties"):
        assert classify_error(Exception(message)) is ErrorClass.UNKNOWN
        assert should_retry(Exception(message)) is False


def test_exact_production_error_message_is_non_transient():
    """Exact string observed in the 2026-04-22 server log, as the SDK raised it."""
    import httpx
    import openai

    message = (
        "Error code: 400 - {'type': 'error', 'error': "
        "{'type': 'invalid_request_error', "
        "'message': '`temperature` is deprecated for this model.'}, "
        "'request_id': 'req_011CaJc8vNps33LeQ6Sh3qCe'}"
    )
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    exc = openai.BadRequestError(message, response=httpx.Response(400, request=request), body=None)
    assert classify_error(exc) is ErrorClass.NON_TRANSIENT
    # Re-raised as transport text it is still read as the stated status.
    assert classify_error(httpx.HTTPError(message)) is ErrorClass.NON_TRANSIENT


def test_completely_unknown_error_is_unknown_and_safe():
    """An unexpected exception shape must not get retried or trip the breaker.
    UNKNOWN is the safe default: we prefer to fail-loud than retry-storm."""
    exc = Exception("some very weird error shape")
    assert classify_error(exc) is ErrorClass.UNKNOWN
    assert should_retry(exc) is False
    assert should_count_for_breaker(exc) is False


def test_is_transient_helper():
    assert is_transient(asyncio.TimeoutError()) is True
    assert is_transient(Exception("400 bad")) is False
