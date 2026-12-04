"""DPB-5 / OM-18: digits in a local error message are not an HTTP status.

`classify_error`'s last resort searched the message of ANY exception for the
substrings "429", "500", "503"... and for words like "timeout". A local
ValueError naming "1500 properties", a KeyError for exercise "NEURO_5029_X", a
JSONDecodeError at "column 5009" all classified TRANSIENT, so
`classify_provider_failure` advanced them as provider outages and
`candidate_recovery._recoverable` bought a second paid call for a defect in our
own code (live audit DB_classify: 4/6 local errors recoverable).

A message is read only for an exception that came from the provider or its
transport, and a status is read only where it is stated as one.
"""

from __future__ import annotations

import json

import httpx
import openai
import pytest

from app.features.plan_generation.application.candidate_recovery import _recoverable
from app.services.llm_error_classifier import (
    ErrorClass,
    ProviderFailureKind,
    classify_error,
    classify_provider_failure,
)


def _json_error():
    try:
        json.loads('{"a": 1' + " " * 5000 + ",}")
    except json.JSONDecodeError as exc:
        return exc
    raise AssertionError("unreachable")


LOCAL = [
    ValueError("schema has 1500 properties"),
    ValueError("claim c_4291 missing from verifier answer"),
    KeyError("exercise NEURO_5029_X"),
    RuntimeError("could not serialize row 12345"),
    ValueError("local timeout budget computed as 0"),
    _json_error(),
]


@pytest.mark.parametrize("exc", LOCAL, ids=lambda e: type(e).__name__ + ":" + str(e)[:24])
def test_a_local_exception_is_not_a_provider_outage(exc):
    assert classify_error(exc) is ErrorClass.UNKNOWN
    disposition = classify_provider_failure(exc)
    assert disposition.kind is ProviderFailureKind.UNKNOWN
    assert disposition.failover is False and disposition.count_for_breaker is False


@pytest.mark.parametrize("exc", LOCAL, ids=lambda e: type(e).__name__ + ":" + str(e)[:24])
def test_no_paid_retry_is_bought_for_a_local_exception(exc):
    assert _recoverable(exc) is False


def _sdk(cls, status, message):
    req = httpx.Request("POST", "https://api.openai.com/v1/responses")
    return cls(message, response=httpx.Response(status, request=req), body=None)


def test_provider_failures_still_classify_by_their_status():
    assert classify_error(_sdk(openai.InternalServerError, 503, "upstream")) is ErrorClass.TRANSIENT
    assert classify_error(_sdk(openai.BadRequestError, 400, "bad schema 503")) is ErrorClass.NON_TRANSIENT


def test_a_transport_exception_with_a_stated_status_is_still_read():
    """A transport-layer exception whose status is only in its text keeps the
    last resort, read as a stated status, never as any digits."""
    stated = httpx.HTTPError("Error code: 503 - upstream connect error")
    assert classify_error(stated) is ErrorClass.TRANSIENT
    digits_only = httpx.HTTPError("payload of 5030 bytes rejected")
    assert classify_error(digits_only) is not ErrorClass.TRANSIENT


def test_a_transport_timeout_word_is_still_transient():
    assert classify_error(httpx.ReadTimeout("The read operation timed out")) is ErrorClass.TRANSIENT
