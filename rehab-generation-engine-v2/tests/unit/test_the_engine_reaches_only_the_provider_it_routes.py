"""The engine builds, preflights and names only the provider its router runs.

One root behind LM-23, A06-2, CF-2 (dead-row preflight) and LM-19:
`llm_factory` registered adapters (Anthropic, Gemini, the failover chain) that
the chain itself never admits (`_TIER_AWARE_PROVIDERS = {"openai"}`), yet two
side doors still reached them:

* the empty-table bootstrap built whichever vendor had a key, with no tier
  admission (A06-2): an Anthropic key alone produced an Anthropic author whose
  economy stages would run on a premium model;
* the row preflight sweep built and pinged every enabled row, including rows the
  chain can never admit (CF-2): a paid request on a provider no generation uses,
  outside every ledger.

And the OpenAI preflight itself probed `self._model` (OPENAI_GENERATION_MODEL,
gpt-5.4), a model the router never runs, with a paid chat completion (LM-19,
CF-2). The lease and the evidence ledger named configured models that never ran.
"""

from __future__ import annotations

import importlib.util
from types import SimpleNamespace

import pytest

from app.features.plan_generation.domain.errors import LLMUpstreamError
from app.features.plan_generation.infrastructure import llm_factory as factory
from app.features.plan_generation.infrastructure import openai_provider
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *args):
        return _Query([row for row in self.rows if row.is_enabled])

    def order_by(self, *args):
        return self

    def all(self):
        return list(self.rows)


class _Session:
    def __init__(self, rows):
        self.rows = rows

    def query(self, *args):
        return _Query(self.rows)

    def close(self):
        pass


def _row(name, model, priority=1):
    return SimpleNamespace(
        name=name,
        default_model=model,
        priority=priority,
        is_enabled=True,
        api_key_encrypted="fixture-key",
        base_url=None,
        extra_config=None,
    )


def test_every_registered_adapter_is_one_the_chain_admits():
    assert set(factory._PROVIDER_BUILDERS) <= set(factory._TIER_AWARE_PROVIDERS)


@pytest.mark.parametrize(
    "module",
    [
        # anthropic_provider ships again as the TIER-AWARE Claude adapter (owner
        # decision 2026-10-12), registered and selected only by PLAN_LLM_PROVIDER;
        # test_claude_provider_selection.py holds its admission.
        "app.features.plan_generation.infrastructure.gemini_provider",
        "app.features.plan_generation.infrastructure.fallback_provider",
    ],
)
def test_the_unreachable_adapters_are_not_shipped(module):
    assert importlib.util.find_spec(module) is None


@pytest.mark.parametrize("vendor", ["anthropic", "gemini"])
def test_an_empty_table_never_bootstraps_an_untiered_vendor(monkeypatch, vendor):
    """A06-2: only a key for a vendor the router cannot route is a typed
    configuration failure, never that vendor as the clinical author."""
    monkeypatch.setattr(
        factory,
        "_bootstrap_keys",
        lambda: {"openai": "", "anthropic": "", "gemini": "", vendor: "fixture-key"},
    )
    with pytest.raises(LLMUpstreamError):
        factory._bootstrap_from_env()


@pytest.mark.asyncio
async def test_the_row_sweep_never_pings_a_row_the_chain_cannot_admit(monkeypatch):
    pinged: list[str] = []

    def builder(name):
        async def preflight():
            pinged.append(name)
            return {"ok": True, "transient": False, "error_type": None}

        return lambda key, model: SimpleNamespace(preflight=preflight)

    rows = [_row("openai", "gpt-5.6-terra", 1), _row("anthropic", "claude-opus-4-7", 2)]
    monkeypatch.setattr(factory, "SessionLocal", lambda: _Session(rows))
    monkeypatch.setattr(factory, "_row_preflight", {})
    monkeypatch.setattr(factory, "_cache", {})
    monkeypatch.setitem(factory._PROVIDER_BUILDERS, "openai", builder("openai"))
    monkeypatch.setitem(factory._PROVIDER_BUILDERS, "anthropic", builder("anthropic"))

    status = await factory.preflight_enabled_rows(1)

    assert pinged == ["openai"]
    assert status["anthropic"]["error_type"] == "not_admitted"
    assert status["anthropic"]["ok"] is False


class _PreflightClient:
    def __init__(self, missing=()):
        self.retrieved: list[str] = []
        self.created: list[dict] = []
        self.missing = set(missing)
        outer = self

        class _Models:
            async def retrieve(self, model, **kwargs):
                outer.retrieved.append(model)
                if model in outer.missing:
                    import httpx
                    import openai

                    request = httpx.Request("GET", f"https://api.openai.com/v1/models/{model}")
                    raise openai.NotFoundError(
                        "model not found",
                        response=httpx.Response(404, request=request),
                        body=None,
                    )
                return SimpleNamespace(id=model)

        class _Completions:
            async def create(self, **kwargs):
                outer.created.append(kwargs)
                return SimpleNamespace()

        self.models = _Models()
        self.chat = SimpleNamespace(completions=_Completions())

    def with_options(self, **kwargs):
        return self


@pytest.mark.asyncio
@pytest.mark.parametrize("author_override", ["", "gpt-6-sol"])
async def test_preflight_checks_every_routed_model_and_buys_nothing(author_override):
    client = _PreflightClient()
    provider = OpenAILLMProvider(
        client=client, model="gpt-5.4", api_key="fixture", rehab_author_model=author_override
    )
    result = await provider.preflight()

    expected = set(openai_provider.routing_models().values()) | (
        {author_override} if author_override else set()
    )
    assert result["ok"] is True, result
    assert set(client.retrieved) == expected
    assert "gpt-5.4" not in client.retrieved, "preflight probed a model the router never runs"
    assert client.created == [], "a paid completion was bought outside every ledger"


@pytest.mark.asyncio
async def test_a_routed_model_missing_on_the_account_blocks_boot():
    missing = openai_provider.routing_models()["frontier"]
    provider = OpenAILLMProvider(client=_PreflightClient(missing={missing}), api_key="fixture")
    result = await provider.preflight()
    assert result["ok"] is False
    assert result["transient"] is False
    assert result["error_type"] == "model_not_found"
    assert missing in result["message"]


def test_the_lease_is_sized_for_the_model_that_authors(monkeypatch):
    """LM-19: active_primary_model() named the leaf's configured model (gpt-5.4
    or a row's default_model), which no routed stage runs."""
    leaf = OpenAILLMProvider(client=_PreflightClient(), model="gpt-5.4", api_key="fixture")
    monkeypatch.setattr(factory, "build_llm_provider", lambda: factory._accounted_leaf(leaf, "openai"))
    assert factory.active_primary_model() == openai_provider.routing_models()["frontier"]

    pinned = OpenAILLMProvider(
        client=_PreflightClient(), model="gpt-5.4", api_key="fixture", rehab_author_model="gpt-6-sol"
    )
    monkeypatch.setattr(factory, "build_llm_provider", lambda: factory._accounted_leaf(pinned, "openai"))
    assert factory.active_primary_model() == "gpt-6-sol"


def test_the_evidence_ledger_never_names_a_model_that_did_not_run(monkeypatch):
    from app.features.plan_generation.infrastructure import ledger_writer

    assert ledger_writer.recorded_model("") == "unknown"
    assert ledger_writer.recorded_model("gpt-5.6-terra") == "gpt-5.6-terra"


def test_the_approved_plan_names_the_provider_that_authored_it():
    from app.features.plan_generation.infrastructure import plan_writer

    assert plan_writer.authoring_provider({"__meta": {"provider": "openai"}}) == "openai"
    assert plan_writer.authoring_provider({"__meta": {}}) == "unknown"
    assert plan_writer.authoring_provider({}) == "unknown"
    import inspect

    assert "'claude_v2'" not in inspect.getsource(plan_writer)
