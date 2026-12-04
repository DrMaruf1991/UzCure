"""The embedding tier must be visible in health, independently of the breakers.

Embedding calls go straight to the provider SDK in
`vector_evidence_search._get_embedding` — they never pass through the LLM router,
so no circuit breaker observes them. In production this produced a health surface
that reported `openai state=closed failures=0` through a 100% embedding outage
(provider out of quota). Evidence retrieval returned zero items on 120
consecutive generations and /health said `status: ok` the whole time.

A quota rejection is silent by construction: the provider answers cleanly, the
SDK raises an ordinary error, `_get_embedding` catches it and returns None, and
the caller treats supplementary retrieval failure as non-fatal. Nothing in that
chain trips a breaker. So the counters below are the only place the condition can
surface.
"""
from __future__ import annotations

import asyncio

import pytest

from app.services import vector_evidence_search as ves


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture(autouse=True)
def _reset_stats():
    saved = dict(ves._stats)
    ves._stats.update({"embed_calls": 0, "embed_failures": 0, "embed_last_error": None})
    ves._embedding_cache.clear()
    yield
    ves._stats.clear()
    ves._stats.update(saved)


# ── error classification is PHI-free and names the silent failure ───────────
def test_quota_error_is_classified_as_insufficient_quota():
    exc = Exception(
        "Error code: 429 - {'error': {'message': 'You exceeded your current quota, "
        "please check your plan and billing details.', 'type': 'insufficient_quota'}}"
    )
    assert ves._classify_embed_error(exc) == "insufficient_quota"


def test_auth_error_is_classified_separately_from_quota():
    assert ves._classify_embed_error(Exception("401 invalid_api_key")) == "auth_failed"


def test_classifier_never_returns_the_raw_message():
    """Provider errors can echo request content, and the embedded text derives
    from the case history (PHI). Only the class may reach the health surface."""
    secret = "patient Ivanov MRN 44412 warfarin"
    out = ves._classify_embed_error(Exception(f"boom {secret}"))
    assert secret not in out
    assert " " not in out.strip(), "classifier must return a bare token, not prose"


# ── a missing key is a failure, and must be counted as one ──────────────────
def test_missing_api_key_counts_as_a_failure(monkeypatch):
    from app.core import config

    monkeypatch.setattr(config.settings, "OPENAI_API_KEY", "", raising=False)
    out = _run(ves._get_embedding("some clinical query text"))
    assert out is None
    assert ves._stats["embed_failures"] == 1
    assert ves._stats["embed_last_error"] == "api_key_missing"


# ── the health verdict: all attempts failing == degraded ───────────────────
def _healthy(calls: int, failures: int) -> bool:
    """Mirror of the rule in main.py's health block."""
    return not (calls > 0 and failures >= calls)


def test_all_attempts_failing_is_degraded():
    assert _healthy(calls=12, failures=12) is False


def test_partial_failure_is_not_degraded():
    """A few transient failures alongside successes is not an outage."""
    assert _healthy(calls=12, failures=3) is True


def test_idle_process_is_not_degraded():
    """A warm-cache process makes no calls; absence of attempts is not failure —
    otherwise every freshly-started instance would report degraded."""
    assert _healthy(calls=0, failures=0) is True


def test_stats_accessor_exposes_the_new_counters():
    """The health endpoint reads these keys by name; renaming them silently
    would restore the blind spot."""
    stats = ves.get_vector_search_stats()
    for key in ("embed_calls", "embed_failures", "embed_last_error"):
        assert key in stats, f"health endpoint depends on {key}"
