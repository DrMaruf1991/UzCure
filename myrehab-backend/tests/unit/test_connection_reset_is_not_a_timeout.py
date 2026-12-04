"""Typed, redacted replay of staging case4's persisted connection-reset chain."""

import json

import anyio
import httpcore
import httpx
import openai
import pytest

from app.features.plan_generation.application.technical_failure import technical_failure_summary
from app.services.generation_episode import public_failure, class_for_code


def connection_reset_chain():
    reset = ConnectionResetError("PRIVATE REQUEST TEXT must not be copied")
    broken = anyio.BrokenResourceError()
    broken.__cause__ = reset
    core = httpcore.ReadError("PRIVATE REQUEST TEXT")
    core.__cause__ = broken
    read = httpx.ReadError("PRIVATE REQUEST TEXT")
    read.__cause__ = core
    outer = openai.APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))
    outer.__cause__ = read
    return outer


def test_captured_connection_reset_is_unavailable_not_timeout_and_remains_redacted():
    summary = technical_failure_summary(connection_reset_chain())
    assert summary["code"] == "PROVIDER_UNAVAILABLE"
    assert [cause["error_type"] for cause in summary["causes"]] == [
        "APIConnectionError",
        "ReadError",
        "ReadError",
        "BrokenResourceError",
        "ConnectionResetError",
    ]
    assert "PRIVATE REQUEST TEXT" not in json.dumps(summary)
    assert class_for_code(summary["code"]) == "transient"
    assert public_failure("failed", summary["code"]) == ("technical", True)


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("private"),
        httpx.ReadTimeout("private"),
        httpcore.ConnectTimeout("private"),
        openai.APITimeoutError(request=httpx.Request("POST", "https://example.invalid")),
    ],
)
def test_real_timeout_types_keep_timeout_code(error):
    assert technical_failure_summary(error)["code"] == "PROVIDER_TIMEOUT"


@pytest.mark.parametrize("error", [httpx.ReadError("private"), httpcore.ConnectError("private")])
def test_typed_transport_failures_without_timeout_do_not_claim_elapsed_deadline(error):
    assert technical_failure_summary(error)["code"] == "PROVIDER_UNAVAILABLE"


@pytest.mark.parametrize(
    "status,code",
    [
        (408, "PROVIDER_TIMEOUT"),
        (429, "PROVIDER_RATE_LIMIT"),
        (503, "PROVIDER_5XX"),
        (401, "PROVIDER_AUTH_FAILURE"),
    ],
)
def test_http_status_taxonomy_is_preserved(status, code):
    error = RuntimeError("private")
    error.status_code = status
    assert technical_failure_summary(error)["code"] == code
