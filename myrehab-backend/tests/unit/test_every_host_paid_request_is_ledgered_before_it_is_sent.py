"""T / D4: every host (non-plan) paid provider request is ledgered before it is sent.

Executed probe (assembled host 173c60b8 + engine 354fb5a, 2026-10-08): through
LLMRouter.generate_subtask a timed-out first attempt and a successful retry were
TWO physical requests and wrote ONE llm_usage_logs row (written after success
only); the OpenAI clients of llm_router and vector_evidence_search kept the
SDK default max_retries=2, so up to three more requests per call were invisible.
With SCHEDULER_ENABLED=true (owner decision for the production-equivalent
preview) these scheduled education/board/case/news paths run unattended.

Invariant: one row per physical request, written `pending` BEFORE dispatch (no
row, no request), finalised with its outcome, tokens and cost, failed attempts
included; no SDK-hidden retries; no second, post-hoc copy.
"""

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.llm_usage_log import LLMUsageLog
from tests.fixture_schema import create_tables


@pytest.fixture
def ledger(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_tables(engine, [LLMUsageLog.__table__])
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    from app.services import llm_usage_ledger

    monkeypatch.setattr(llm_usage_ledger, "_session_factory", lambda: factory())
    yield factory
    engine.dispose()


def _rows(factory):
    with factory() as s:
        return s.query(LLMUsageLog).order_by(LLMUsageLog.id).all()


class _Completions:
    def __init__(self, factory, outcomes):
        self.factory, self.outcomes, self.pending_seen = factory, list(outcomes), []

    async def create(self, **kwargs):
        # Write-ahead: the row exists, pending, while the request is on the wire.
        with self.factory() as s:
            self.pending_seen.append(s.query(LLMUsageLog).filter_by(outcome="pending").count())
        value = self.outcomes.pop(0)
        if isinstance(value, BaseException):
            raise value
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
                               usage=SimpleNamespace(prompt_tokens=11, completion_tokens=7))


def test_the_router_and_embedding_clients_hide_no_retries(monkeypatch):
    from app.services import llm_router

    monkeypatch.setattr(llm_router.settings, "OPENAI_API_KEY", "sk-test-not-real", raising=False)
    assert llm_router.OpenAIProvider().client.max_retries == 0
    from app.services import vector_evidence_search

    assert vector_evidence_search._openai_client().max_retries == 0


def test_a_failed_attempt_and_its_retry_are_two_ledgered_requests(ledger, monkeypatch):
    from app.services import llm_router

    monkeypatch.setattr(llm_router.settings, "OPENAI_API_KEY", "sk-test-not-real", raising=False)
    monkeypatch.setattr(llm_router.settings, "LLM_TEMPERATURE", 0.0, raising=False)
    monkeypatch.setattr(llm_router.settings, "LLM_TIMEOUT_OPENAI", 30, raising=False)
    provider = llm_router.OpenAIProvider()
    completions = _Completions(ledger, [asyncio.TimeoutError("read timed out"), "ok"])
    provider.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    router = llm_router.LLMRouter.__new__(llm_router.LLMRouter)
    router._providers, router._breakers, router._total_calls, router._total_cost = [provider], {}, 0, 0.0

    async def no_sleep(*a, **k):
        return None

    monkeypatch.setattr(llm_router, "_backoff_delay", no_sleep)
    response = asyncio.run(router.generate_subtask("hi", clinic_id=None, patient_id=None,
                                                   system_instruction="Answer briefly."))
    assert response.text == "ok"
    rows = _rows(ledger)
    assert [r.outcome for r in rows] == ["timeout", "completed"], "every physical request has its own row"
    assert completions.pending_seen == [1, 1], "each request was reserved before it was sent"
    assert rows[0].success is False and rows[1].success is True
    assert (rows[1].input_tokens, rows[1].output_tokens) == (11, 7)
    assert rows[1].estimated_cost_usd is not None
    assert all(r.endpoint == "subtask" and r.physical_call_id is None for r in rows)


def test_no_row_means_no_request(ledger, monkeypatch):
    from app.services import llm_usage_ledger

    def broken():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(llm_usage_ledger, "_session_factory", broken)
    sent = []

    async def send():
        sent.append(1)
        return None

    with pytest.raises(llm_usage_ledger.UnledgeredDispatchError):
        asyncio.run(llm_usage_ledger.ledger_call("openai", "m", send, usage=lambda r: (None, None)))
    assert sent == []


def test_an_embedding_request_is_one_ledgered_row(ledger, monkeypatch):
    from app.services import vector_evidence_search as v

    class _Embeddings:
        async def create(self, **kwargs):
            return SimpleNamespace(data=[SimpleNamespace(embedding=[0.1, 0.2])],
                                   usage=SimpleNamespace(prompt_tokens=5))

    from app.core.config import settings

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test-not-real", raising=False)
    monkeypatch.setattr(v, "_openai_client", lambda: SimpleNamespace(embeddings=_Embeddings()))
    v._embedding_cache.clear()
    vector = asyncio.run(v._get_embedding("knee pain after surgery"))
    assert vector is not None
    rows = _rows(ledger)
    assert len(rows) == 1, "one physical embedding request, one row, no post-hoc copy"
    assert rows[0].outcome == "completed" and rows[0].input_tokens == 5 and rows[0].endpoint == "vector-evidence-search"
