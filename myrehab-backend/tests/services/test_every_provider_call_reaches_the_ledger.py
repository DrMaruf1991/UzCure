"""Money spent with a vendor that no ledger records.

`llm_usage_logs` is the product's cost-governance table: `get_cost_summary`
reads it, and a provider call absent from it is invisible to every spend query
the product has.

`app/services/vector_evidence_search.py` calls OpenAI directly through
`AsyncOpenAI`, outside the plan-generation pipeline and therefore outside
`llm_factory`, which is where every other provider call gets accounted. It wrote
nothing. Three admin routes are mounted on top of it --
`/api/admin/vector-search/embed`, `/search` and `/stats` -- so a real, billable
call could be made from a running deployment and no row anywhere would record
that it happened.

The batch path is the expensive one: `embed_guideline_chunks` embeds the whole
guideline corpus, and it was the least recorded of the two.

These tests do not call OpenAI. They substitute a stub client that returns the
shape the real SDK returns, then assert a row landed. What is under test is the
bookkeeping, not the vendor.

Requires Postgres.
"""
import os
from types import SimpleNamespace

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="asserts rows land in llm_usage_logs",
    ),
]

from app.db.database import SessionLocal
from app.models.llm_usage_log import LLMUsageLog


def _usage_rows_for_vector_search():
    db = SessionLocal()
    try:
        return (
            db.query(LLMUsageLog)
            .filter(LLMUsageLog.endpoint == "vector-evidence-search")
            .all()
        )
    finally:
        db.close()


class _StubEmbeddings:
    """Returns the shape openai's SDK returns, including `usage`."""

    def __init__(self, n_vectors=1, prompt_tokens=137):
        self._n = n_vectors
        self._tokens = prompt_tokens

    async def create(self, **kwargs):
        dims = kwargs.get("dimensions") or 1536
        return SimpleNamespace(
            data=[SimpleNamespace(embedding=[0.0] * dims) for _ in range(self._n)],
            usage=SimpleNamespace(prompt_tokens=self._tokens, total_tokens=self._tokens),
        )


class _StubClient:
    def __init__(self, *_, **__):
        self.embeddings = _StubEmbeddings()


@pytest.fixture
def no_real_openai(monkeypatch):
    """Substitute the SDK client and guarantee a key is present."""
    import openai

    from app.core.config import settings

    monkeypatch.setattr(openai, "AsyncOpenAI", _StubClient, raising=False)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test-not-a-real-key", raising=False)
    return True


@pytest.mark.asyncio
async def test_a_single_embedding_call_is_recorded(no_real_openai):
    """The search path. One call in, one ledger row out."""
    import app.services.vector_evidence_search as ves

    before = len(_usage_rows_for_vector_search())
    vector = await ves._get_embedding(f"a query about gait training {os.urandom(4).hex()}")
    assert vector is not None, "precondition: the stubbed embedding call succeeded"

    rows = _usage_rows_for_vector_search()
    assert len(rows) == before + 1, (
        f"an OpenAI embedding call was made and llm_usage_logs gained "
        f"{len(rows) - before} rows; spend the ledger cannot see is spend nobody "
        f"can attribute"
    )
    row = max(rows, key=lambda r: r.id)
    assert row.provider == "openai"
    assert row.model == ves.EMBEDDING_MODEL
    assert row.input_tokens == 137, "the token count came from the provider response"
    assert row.estimated_cost_usd is not None and float(row.estimated_cost_usd) > 0, (
        "a recorded call with no cost is not accounting, it is a row"
    )


def test_the_cost_is_computed_from_the_published_rate():
    """Pure arithmetic, so a wrong rate is caught without a provider call."""
    import app.services.vector_evidence_search as ves

    # text-embedding-3-small, $0.02 per 1M tokens
    assert ves._embedding_cost(1_000_000) == pytest.approx(0.02)
    assert ves._embedding_cost(0) == 0
    assert ves._embedding_cost(500_000) == pytest.approx(0.01)


@pytest.mark.asyncio
async def test_no_ledger_row_means_no_request_and_the_search_still_returns(no_real_openai, monkeypatch):
    """D4 (changed priority, reported to the owner): a request whose ledger row
    cannot be written is NOT sent -- no row, no request, as for every engine
    call. The clinical lookup still never raises: the embedding comes back as
    absent and the health surface names the cause, as for a provider failure."""
    import app.services.vector_evidence_search as ves
    from app.services import llm_usage_ledger

    sent = []

    class _CountingEmbeddings(_StubEmbeddings):
        async def create(self, **kwargs):
            sent.append(1)
            return await super().create(**kwargs)

    def _explode(*_, **__):
        raise RuntimeError("ledger is down")

    monkeypatch.setattr(llm_usage_ledger, "_insert_pending", _explode)
    monkeypatch.setattr(ves, "_openai_client", lambda: SimpleNamespace(embeddings=_CountingEmbeddings()))
    vector = await ves._get_embedding(f"a query while the ledger is down {os.urandom(4).hex()}")
    assert vector is None and sent == [], "an unledgered embedding request was sent"
