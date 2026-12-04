"""A02-F4: a provider exception's free text never reaches the engine's logs.

Provider error messages can echo request content (an invalid-value or schema error quotes the value it
rejected). The rate-limit wrapper logged `f"{type(exc).__name__}: {exc}"` on all three of its paths
(quota exhausted, retrying, retries exhausted); the host's PHI masking filter recognises phone numbers,
card numbers and "patient name" phrases, so clinical prose quoted by the provider passed it. The logs now
carry the exception type, HTTP status and the provider envelope's type/code only.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import pytest

from app.features.plan_generation.infrastructure import rate_limit_retry_provider as M

SENTINEL = "case says left knee effusion after fall ZZSENTINEL91"


class _Provider429(Exception):
    status_code = 429

    def __init__(self, message: str, error_type: str, code: str):
        super().__init__(message)
        self.body = {"error": {"type": error_type, "code": code, "message": message}}


@dataclass
class _Req:
    generation_stage: str = "author"


class _Inner:
    def __init__(self, exc):
        self.exc = exc

    async def call_with_tool(self, request):
        raise self.exc


@pytest.fixture(autouse=True)
def _instant(monkeypatch):
    monkeypatch.setattr(M, "_BACKOFF_SECONDS", (0.0, 0.0, 0.0))
    monkeypatch.setattr(M, "_jittered", lambda floor: 0.0)
    import app.features.plan_generation.application.dispatch_budget as budget

    monkeypatch.setattr(budget, "bind_to_generation_deadline", lambda request, **_: request)
    monkeypatch.setattr(budget, "assert_dispatch_budget", lambda *a, **k: None)


async def _no_sleep(_seconds):
    return None


def _run(exc, caplog):
    provider = M.RateLimitRetryLLMProvider(_Inner(exc), sleep=_no_sleep)
    with caplog.at_level(logging.DEBUG, logger=M.__name__):
        with pytest.raises(type(exc)):
            asyncio.run(provider.call_with_tool(_Req()))
    return "\n".join(record.getMessage() for record in caplog.records if record.name == M.__name__)


def test_a_rate_limit_that_ends_the_call_logs_no_provider_text(caplog):
    """Was: ... retried then exhausted. Under the three-call contract the 429 is
    never re-sent: the one log line is the exhausted one (attempts=0), and it
    still carries no provider text."""
    logged = _run(
        _Provider429(f"Rate limit reached. Rejected value: '{SENTINEL}'", "requests", "rate_limit_exceeded"),
        caplog,
    )
    assert "llm_rate_limit_retries_exhausted" in logged and "attempts=0" in logged
    assert "llm_rate_limited_retrying" not in logged
    assert "ZZSENTINEL91" not in logged and "effusion" not in logged
    assert "_Provider429" in logged and "status=429" in logged and "code=rate_limit_exceeded" in logged


def test_quota_exhaustion_logs_no_provider_text(caplog):
    logged = _run(
        _Provider429(
            f"You exceeded your current quota, please check your plan and billing details. {SENTINEL}",
            "insufficient_quota",
            "insufficient_quota",
        ),
        caplog,
    )
    assert "llm_provider_quota_exhausted_not_retrying" in logged
    assert "ZZSENTINEL91" not in logged and "effusion" not in logged
    assert "code=insufficient_quota" in logged


def test_the_label_never_quotes_the_message_even_without_an_envelope():
    from app.services.llm_error_classifier import provider_exception_label

    label = provider_exception_label(RuntimeError(SENTINEL))
    assert "ZZSENTINEL91" not in label and label.startswith("RuntimeError")
