"""Actual recording/native-adapter boundaries; all providers are offline doubles."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.infrastructure import engineering_spend_budget as budget
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.embedding_provider import RecordingEmbeddingProvider, EmbeddingBatch
from tests.unit.test_generation_wire_spend_budget import WireStub
from tests.unit.test_g0_call_ledger import _schema, _req


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    path = str(tmp_path / "dispatch.sqlite")
    monkeypatch.setenv("ENGINEERING_SPEND_LEDGER", path)
    monkeypatch.setenv("ENGINEERING_SPEND_SCOPE", "preview-engineering")
    monkeypatch.setenv("PLAN_GENERATION_MAX_COST_USD", "5")
    budget.initialize(path, "preview-engineering", cap_usd=".025", opening_cost_usd="0",
                      proof_reference="synthetic proof")
    from app.db.database import engine
    from app.models.retrieval_embedding_call import RetrievalEmbeddingCall
    from tests.fixture_schema import create_tables
    create_tables(engine, [RetrievalEmbeddingCall.__table__])
    return path


def request():
    return replace(_req(), generation_stage="assess_patient_context")


def test_different_evaluation_cases_share_one_dollar_authorization(ledger):
    provider = RecordingLLMProvider(WireStub())
    call_ledger.begin_evaluation("budget-case-a", cap=1)
    asyncio.run(provider.call_with_tool(request()))
    call_ledger.begin_evaluation("budget-case-b", cap=1)
    with pytest.raises(budget.EngineeringSpendRefused):
        asyncio.run(provider.call_with_tool(request()))
    assert provider._inner.calls == 1


def test_normal_preview_job_path_uses_same_cap_without_evaluation_context(ledger):
    provider = RecordingLLMProvider(WireStub())
    call_ledger.begin("preview-api-job-a", 1)
    asyncio.run(provider.call_with_tool(request()))
    call_ledger.begin("preview-api-job-b", 1)
    with pytest.raises(budget.EngineeringSpendRefused):
        asyncio.run(provider.call_with_tool(request()))
    assert provider._inner.calls == 1


class PaidEmbeddingDouble:
    model = "text-embedding-3-small"
    calls = 0
    async def embed_batch(self, texts):
        self.calls += 1
        return EmbeddingBatch([[1., 0.] for _ in texts], self.model, 1000, "synthetic-request")


@pytest.mark.parametrize("evaluation", [False, True])
def test_embeddings_and_llm_share_authorization(ledger, evaluation):
    if evaluation:
        call_ledger.begin_evaluation("embedding-and-llm", cap=1)
    else:
        call_ledger.begin("ordinary-preview-embedding-and-llm", 1)
    inner = PaidEmbeddingDouble()
    embedding = RecordingEmbeddingProvider(inner, provider_name="synthetic", usd_per_mtok=20)
    asyncio.run(embedding.embed(["x"*1000], purpose="query_embedding"))
    provider = RecordingLLMProvider(WireStub())
    with pytest.raises(budget.EngineeringSpendRefused):
        asyncio.run(provider.call_with_tool(request()))
    assert inner.calls == 1 and provider._inner.calls == 0


def test_successful_embedding_without_usage_retains_unknown_charge(ledger):
    class MissingUsage(PaidEmbeddingDouble):
        async def embed_batch(self, texts):
            self.calls += 1
            return EmbeddingBatch([[1., 0.] for _ in texts], self.model, None, "synthetic-no-usage")
    call_ledger.begin("preview-embedding-usage-missing", 1)
    inner = MissingUsage()
    embedding = RecordingEmbeddingProvider(inner, provider_name="synthetic", usd_per_mtok=20)
    assert asyncio.run(embedding.embed(["x"*1000], purpose="query_embedding")) == [[1., 0.]]
    state = budget.status(ledger, "preview-engineering")
    assert state["reserved_unknown_usd"] == pytest.approx(.02002)
    assert state["settled_estimate_usd"] == 0
    provider = RecordingLLMProvider(WireStub())
    with pytest.raises(budget.EngineeringSpendRefused):
        asyncio.run(provider.call_with_tool(request()))
    assert inner.calls == 1 and provider._inner.calls == 0


def test_a_request_the_vendor_rejected_before_generating_refunds_its_reservation(ledger):
    """Staging 2026-10-17 11:38: two verify calls answered 400 "Schema is too complex." (unbilled) and
    their $0.34 reservations stayed charged. A 400/422 is proven-unsent work for the ledger."""
    class BadRequestError(Exception):
        pass

    class Rejecting(WireStub):
        async def call_with_tool(self, request):
            from app.features.plan_generation.infrastructure.wire_spend_budget import reserve_wire_budget
            await reserve_wire_budget(input_tokens=1000, output_tokens=2000, cost_usd='0.02', model='fixture')
            self.calls += 1
            raise BadRequestError("Error code: 400 - Schema is too complex.")

    call_ledger.begin("preview-rejected-request", 1)
    provider = RecordingLLMProvider(Rejecting())
    with pytest.raises(BadRequestError):
        asyncio.run(provider.call_with_tool(request()))
    state = budget.status(ledger, "preview-engineering")
    assert state["reserved_unknown_usd"] == 0 and state["settled_estimate_usd"] == 0, state
    assert budget.reserve("llm:next", ".02", now=None) is not None, "the refunded authorization is free again"


def test_a_timed_out_call_is_charged_in_full_but_not_forever(ledger):
    """A timeout after the wire reservation is billed work of unknown size: its whole reservation is
    charged (reserved_unknown), and it ages out like every charge instead of holding the cap."""
    class Timeout(WireStub):
        async def call_with_tool(self, request):
            from app.features.plan_generation.infrastructure.wire_spend_budget import reserve_wire_budget
            await reserve_wire_budget(input_tokens=1000, output_tokens=2000, cost_usd='0.02', model='fixture')
            self.calls += 1
            raise TimeoutError("synthetic deadline")

    call_ledger.begin("preview-timeout-request", 1)
    provider = RecordingLLMProvider(Timeout())
    with pytest.raises(TimeoutError):
        asyncio.run(provider.call_with_tool(request()))
    import sqlite3
    rows = sqlite3.connect(ledger).execute("select state, charge, settled from reservations where identity like 'llm:%'").fetchall()
    assert rows and all(state == "unknown" and charge == 20_000 and settled is not None for state, charge, settled in rows), rows


def test_unknown_embedding_failure_retains_reservation(ledger):
    class Timeout(PaidEmbeddingDouble):
        async def embed_batch(self, texts):
            self.calls += 1
            raise TimeoutError("synthetic unknown usage")
    call_ledger.begin_evaluation("embedding-timeout", cap=1)
    embedding = RecordingEmbeddingProvider(Timeout(), provider_name="synthetic", usd_per_mtok=20)
    with pytest.raises(TimeoutError):
        asyncio.run(embedding.embed(["x"*1000], purpose="query_embedding"))
    assert budget.status(ledger, "preview-engineering")["reserved_unknown_usd"] > .02


def test_native_llm_refuses_unknown_opening_before_client_dispatch(tmp_path, monkeypatch):
    from tests.features.plan_generation.infrastructure.test_openai_responses_structured import _Client, _response, _request
    from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
    path = str(tmp_path / "unknown.sqlite")
    monkeypatch.setenv("ENGINEERING_SPEND_LEDGER", path)
    monkeypatch.setenv("ENGINEERING_SPEND_SCOPE", "unknown")
    budget.initialize(path, "unknown")
    call_ledger.begin("ordinary-preview-api-job", 1)
    client = _Client(_response({"required_value": "ok", "defaulted_list": []}))
    provider = RecordingLLMProvider(OpenAILLMProvider(client=client, model="gpt-5.5", api_key="synthetic-no-network"))
    with pytest.raises(budget.EngineeringSpendRefused):
        asyncio.run(provider.call_with_tool(replace(_request(), generation_stage="assess_patient_context")))
    assert len(client.responses.calls) == 0


def test_native_embedding_cannot_bypass_recording_guard(ledger):
    from app.features.plan_generation.infrastructure.embedding_provider import OpenAIEmbeddingProvider
    class Endpoint:
        calls = 0
        async def create(self, **kwargs):
            self.calls += 1
    endpoint = Endpoint()
    adapter = OpenAIEmbeddingProvider(model="text-embedding-3-small", client=SimpleNamespace(embeddings=endpoint))
    with pytest.raises(budget.EngineeringSpendRefused):
        asyncio.run(adapter.embed_batch(["synthetic"]))
    assert endpoint.calls == 0


def test_real_evaluation_gate_requires_guard_even_on_staging(monkeypatch):
    from app.features.plan_generation.infrastructure import real_api_gate
    monkeypatch.delenv("ENGINEERING_SPEND_LEDGER", raising=False)
    monkeypatch.delenv("ENGINEERING_SPEND_SCOPE", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "staging")
    call_ledger.begin_evaluation("unguarded-engineering", cap=1)
    with pytest.raises(budget.EngineeringSpendRefused):
        real_api_gate.check("openai", "embedding")
