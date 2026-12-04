"""Background sub-task LLM spend is recorded to llm_usage_logs (audit VI/VIII, D4).

The non-plan workload (patient-education, board-prep, support, news, synthetic
cases, translation backfills) is recorded per PHYSICAL request by the
write-ahead leaf (app.services.llm_usage_ledger): the row is written `pending`
before the request is sent, on its OWN short-lived session, then finalised.

Verified BOTH directions: a row is written with the right figures; AND the
isolated session does not commit a caller's uncommitted work.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.db.database import SessionLocal, engine
from app.models.llm_usage_log import LLMUsageLog
from app.services.llm_usage_ledger import attribution, ledger_call
from tests.fixture_schema import create_tables

_MARKER_MODEL = "claude-sonnet-4-6-subtask-test"


@pytest.fixture
def db():
    create_tables(engine, [LLMUsageLog.__table__])
    s = SessionLocal()
    s.query(LLMUsageLog).filter(LLMUsageLog.model == _MARKER_MODEL).delete()
    s.commit()
    try:
        yield s
    finally:
        s.query(LLMUsageLog).filter(LLMUsageLog.model == _MARKER_MODEL).delete()
        s.commit()
        s.close()


def _one_request():
    async def send():
        return SimpleNamespace(usage=SimpleNamespace(input_tokens=800, output_tokens=1200))

    async def run():
        with attribution(endpoint="subtask"):
            return await ledger_call(
                "anthropic", _MARKER_MODEL, send,
                usage=lambda r: (r.usage.input_tokens, r.usage.output_tokens),
                price=lambda i, o: 0.012,
            )

    return asyncio.run(run())


def test_a_ledgered_request_writes_its_row(db):
    _one_request()
    row = db.query(LLMUsageLog).filter(LLMUsageLog.model == _MARKER_MODEL).one()
    assert row.provider == "anthropic"
    assert row.input_tokens == 800
    assert row.output_tokens == 1200
    assert row.total_tokens == 2000
    assert float(row.estimated_cost_usd) == pytest.approx(0.012)
    assert row.endpoint == "subtask"
    assert row.success is True and row.outcome == "completed"
    assert row.usage_basis == "provider_reported"


def test_usage_write_does_not_commit_callers_uncommitted_work(db):
    """The isolated-session guarantee: the caller's uncommitted row must not be
    committed by the ledger's own write (it can still be rolled back)."""
    caller_row = LLMUsageLog(
        provider="caller",
        model=_MARKER_MODEL,
        endpoint="caller-uncommitted",
        input_tokens=1,
        output_tokens=1,
        total_tokens=2,
    )
    db.add(caller_row)  # NOT committed

    _one_request()

    db.rollback()
    rows = db.query(LLMUsageLog).filter(LLMUsageLog.model == _MARKER_MODEL).all()
    endpoints = {r.endpoint for r in rows}
    assert "subtask" in endpoints
    assert "caller-uncommitted" not in endpoints


# ---------------------------------------------------------------------------
# Restored end-to-end assertion (auditor condition on D4 d91f9ef8): the router
# path itself -- LLMRouter.generate_subtask -> ClaudeProvider.generate -> the
# write-ahead leaf -- leaves EXACTLY one row per physical request. The D4 edit
# had replaced the old `generate_subtask ... count() == 1` with a leaf-only call,
# so nothing proved the router reaches the ledger exactly once.
# ---------------------------------------------------------------------------


def _router_with_stub_claude(monkeypatch, outcomes):
    """A real LLMRouter and ClaudeProvider whose only stub is the SDK stream."""
    from app.services import llm_router

    class _Stream:
        def __init__(self, outcome):
            self._outcome = outcome

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get_final_message(self):
            if isinstance(self._outcome, BaseException):
                raise self._outcome
            return self._outcome

    sent = []

    class _Messages:
        def stream(self, **req):
            sent.append(req["model"])
            return _Stream(outcomes[len(sent) - 1])

    provider = llm_router.ClaudeProvider.__new__(llm_router.ClaudeProvider)
    provider.client = SimpleNamespace(messages=_Messages())
    router = llm_router.LLMRouter.__new__(llm_router.LLMRouter)
    router._providers = [provider]
    router._breakers = {}
    router._total_calls = 0
    router._total_cost = 0.0
    monkeypatch.setattr(llm_router, "should_retry", lambda exc: True)

    async def _no_wait(attempt):
        return None

    monkeypatch.setattr(llm_router, "_backoff_delay", _no_wait)
    return router, sent


def _final(text="{}"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=800, output_tokens=1200),
    )


def test_generate_subtask_records_exactly_one_row_per_request(db, monkeypatch):
    router, sent = _router_with_stub_claude(monkeypatch, [_final()])
    asyncio.run(router.generate_subtask(
        prompt="hi", max_tokens=100, model_override=_MARKER_MODEL,
        system_instruction="Fixture purpose: one sub-task request.",
    ))
    rows = db.query(LLMUsageLog).filter(LLMUsageLog.model == _MARKER_MODEL).all()
    assert sent == [_MARKER_MODEL]
    assert len(rows) == 1, "one physical request, exactly one ledger row"
    assert rows[0].endpoint == "subtask" and rows[0].outcome == "completed"


def test_a_retried_subtask_is_two_rows_never_one(db, monkeypatch):
    """The D4 root: a failed attempt and its successful retry are two physical
    requests; the old post-hoc write recorded one row, after success only."""
    router, sent = _router_with_stub_claude(
        monkeypatch, [ConnectionError("fixture transient failure"), _final()]
    )
    asyncio.run(router.generate_subtask(
        prompt="hi", max_tokens=100, model_override=_MARKER_MODEL,
        system_instruction="Fixture purpose: one retried sub-task request.",
    ))
    rows = db.query(LLMUsageLog).filter(LLMUsageLog.model == _MARKER_MODEL).all()
    assert len(sent) == 2
    assert len(rows) == 2, "every physical request keeps its own row"
    assert sorted(r.outcome for r in rows) == ["completed", "provider_error"]
    assert all(r.endpoint == "subtask" for r in rows)
