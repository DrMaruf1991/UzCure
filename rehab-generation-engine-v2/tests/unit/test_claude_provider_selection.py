"""PLAN_LLM_PROVIDER selects the ONE vendor; the Claude adapter serves only when selected.

Owner decision 2026-10-12: a registered, tier-aware Claude adapter becomes primary when
ANTHROPIC_API_KEY is set AND the configuration selects it. Selection is explicit, never inferred
from which keys exist (staging carries both keys). Primary only: no silent fallback to the other
vendor. The vendor the case is sent to is also the vendor the privacy gate grades.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.config import get_settings
from app.features.plan_generation.domain.errors import LLMUpstreamError
from app.features.plan_generation.infrastructure import llm_factory as factory
from app.features.plan_generation.infrastructure.anthropic_provider import AnthropicLLMProvider
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider

OPENAI_FIXTURE = "sk-openai-test-placeholder"
ANTHROPIC_FIXTURE = "sk-ant-test-placeholder"


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    monkeypatch.setattr(factory, "_cache", {})
    monkeypatch.setattr(factory, "_row_preflight", {})
    yield


def _select(monkeypatch, vendor: str | None, *, openai_key: str = "", anthropic_key: str = ""):
    settings = get_settings()
    if vendor is not None:
        monkeypatch.setattr(settings, "PLAN_LLM_PROVIDER", vendor)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", openai_key)
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", anthropic_key)


def _leaf(provider):
    for _ in range(8):
        inner = getattr(provider, "_inner", None)
        if inner is None:
            break
        provider = inner
    return provider


def test_the_default_selection_is_openai_and_its_bootstrap_is_unchanged(monkeypatch):
    """Both keys set, nothing selected: OpenAI, exactly as before this adapter."""
    from app.core.config import Settings

    assert Settings.model_fields["PLAN_LLM_PROVIDER"].default == "openai"
    _select(monkeypatch, None, openai_key=OPENAI_FIXTURE, anthropic_key=ANTHROPIC_FIXTURE)
    assert factory.selected_generation_provider() == "openai"
    provider = factory._bootstrap_from_env()
    assert type(provider) is OpenAILLMProvider
    assert provider._configured_provider_name == "openai"


def test_anthropic_serves_only_when_selected(monkeypatch):
    _select(monkeypatch, "anthropic", openai_key=OPENAI_FIXTURE, anthropic_key=ANTHROPIC_FIXTURE)
    provider = factory._bootstrap_from_env()
    assert type(provider) is AnthropicLLMProvider
    assert provider._configured_provider_name == "anthropic"


def test_a_selected_vendor_without_its_key_fails_closed_never_on_the_other_vendor(monkeypatch):
    _select(monkeypatch, "anthropic", openai_key=OPENAI_FIXTURE, anthropic_key="")
    with pytest.raises(LLMUpstreamError, match="ANTHROPIC_API_KEY"):
        factory._bootstrap_from_env()


def test_a_key_alone_never_selects_its_vendor(monkeypatch):
    _select(monkeypatch, "openai", openai_key="", anthropic_key=ANTHROPIC_FIXTURE)
    with pytest.raises(LLMUpstreamError, match="OPENAI_API_KEY"):
        factory._bootstrap_from_env()


def test_an_unknown_vendor_is_refused_by_the_settings_contract():
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(PLAN_LLM_PROVIDER="gemini")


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


def _row(name, model, priority):
    return SimpleNamespace(
        name=name, default_model=model, priority=priority, is_enabled=True,
        api_key_encrypted="fixture-key", base_url=None, extra_config=None,
    )


@pytest.mark.asyncio
async def test_rows_of_the_unselected_vendor_are_ignored_and_never_pinged(monkeypatch):
    _select(monkeypatch, "anthropic", openai_key=OPENAI_FIXTURE, anthropic_key=ANTHROPIC_FIXTURE)
    pinged: list[str] = []

    def builder(name, cls):
        def build(key, model):
            leaf = SimpleNamespace(label=name)

            async def preflight():
                pinged.append(name)
                return {"ok": True, "transient": False, "error_type": None}

            leaf.preflight = preflight
            return leaf

        return build

    rows = [_row("openai", "gpt-5.6-terra", 1), _row("anthropic", "", 2)]
    monkeypatch.setattr(factory, "SessionLocal", lambda: _Session(rows))
    monkeypatch.setitem(factory._PROVIDER_BUILDERS, "openai", builder("openai", OpenAILLMProvider))
    monkeypatch.setitem(factory._PROVIDER_BUILDERS, "anthropic", builder("anthropic", AnthropicLLMProvider))

    assert _leaf(factory.build_llm_provider()).label == "anthropic"
    status = await factory.preflight_enabled_rows(1)
    assert pinged == ["anthropic"]
    assert status["openai"]["error_type"] == "not_admitted"
    rows_status = {row["name"]: row for row in factory.get_provider_rows_status()}
    assert rows_status["anthropic"]["admitted_to_chain"] is True
    assert rows_status["openai"]["admitted_to_chain"] is False


def test_the_serving_contract_and_lease_name_claude_when_selected(monkeypatch):
    _select(monkeypatch, "anthropic", anthropic_key=ANTHROPIC_FIXTURE)
    monkeypatch.setattr(factory, "SessionLocal", lambda: _Session([]))
    assert factory.active_primary_model() == "claude-opus-5-5"
    contract = factory.active_provider_contract()
    assert contract["provider"] == "anthropic"
    assert contract["routing_models"]["economy"] == "claude-sonnet-5-5"
    assert contract["stage_models"] == {"author_grounded_rehabilitation_plan": "claude-opus-5-5"}
    assert contract["pricing_covers"] == {"claude-sonnet-5-5": True, "claude-opus-5-5": True}


def test_the_privacy_gate_grades_the_selected_vendor(monkeypatch):
    """The suite's policy bundle has a privacy row for "openai" only. Selecting Claude must be
    refused by the dispatch gate (fail closed) until a signed bundle names "anthropic"; before this
    change the gate graded the constant "openai" whatever vendor received the case."""
    from app.features.plan_generation.infrastructure import configured_policy

    _select(monkeypatch, "openai", openai_key=OPENAI_FIXTURE)
    assert configured_policy.generation_provider() == "openai"
    configured_policy.require_generation_policy()

    _select(monkeypatch, "anthropic", anthropic_key=ANTHROPIC_FIXTURE)
    assert configured_policy.generation_provider() == "anthropic"
    monkeypatch.setattr(configured_policy, "_ALERTED", set())
    monkeypatch.setattr(
        "app.features.plan_generation.application.operator_alert.operator_alert",
        lambda *args, **kwargs: None,
    )
    with pytest.raises(configured_policy.ProviderDispatchNotPermitted):
        configured_policy.require_generation_policy()


def test_readiness_reads_the_selected_vendors_key(monkeypatch):
    from app.features.plan_generation.infrastructure import generation_readiness

    monkeypatch.setattr(factory, "get_provider_rows_status", lambda: [])
    _select(monkeypatch, "anthropic", openai_key=OPENAI_FIXTURE, anthropic_key="")
    assert generation_readiness._provider_configured() is False
    _select(monkeypatch, "anthropic", openai_key="", anthropic_key=ANTHROPIC_FIXTURE)
    assert generation_readiness._provider_configured() is True


def test_claude_authoring_is_a_fixed_author_model_for_the_budget():
    """AUTHOR is pinned to Opus, so a complex case steps effort, not a tier that buys nothing (LM-4)."""
    from app.features.plan_generation.application.candidate_pipeline import build_candidate_pipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD

    pipeline = build_candidate_pipeline(
        llm=object(), evidence_retriever=object(), exercise_repo=object(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="anthropic",
        settings=SimpleNamespace(),
    )
    assert pipeline._author_model_fixed is True
