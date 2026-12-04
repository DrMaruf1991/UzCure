"""Real factory/cache functions with inert provider and repository fixtures."""

from types import SimpleNamespace
import pytest
from app.features.plan_generation.infrastructure import llm_factory as factory
from app.features.plan_generation.domain.errors import LLMUpstreamError


class Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *args):
        return Query([row for row in self.rows if row.is_enabled])

    def order_by(self, *args):
        return self

    def all(self):
        return list(self.rows)


class Session:
    def __init__(self, rows):
        self.rows = rows

    def query(self, *args):
        return Query(self.rows)

    def close(self):
        pass


@pytest.fixture
def configured(monkeypatch):
    row = SimpleNamespace(
        name="openai",
        default_model="old-model",
        priority=1,
        is_enabled=True,
        api_key_encrypted="fixture-old-key",
        base_url=None,
        extra_config=None,
    )
    rows = [row]
    calls = []

    async def preflight():
        return {"ok": False, "transient": False, "error_type": "auth"}

    def build(key, model):
        calls.append((key, model))
        return SimpleNamespace(preflight=preflight, model=model)

    monkeypatch.setattr(factory, "SessionLocal", lambda: Session(rows))
    monkeypatch.setattr(factory, "_row_preflight", {})
    monkeypatch.setattr(factory, "_cache", {})
    monkeypatch.setitem(factory._PROVIDER_BUILDERS, "openai", build)
    monkeypatch.setattr(factory, "_accounted_leaf", lambda provider, name="": provider)
    monkeypatch.setattr(factory, "RateLimitRetryLLMProvider", lambda provider: provider)
    monkeypatch.setattr(
        factory, "_bootstrap_from_env", lambda: SimpleNamespace(model="env-bootstrap")
    )
    settings = SimpleNamespace(
        LLM_FIXTURE_MODE=False,
        OPENAI_API_KEY="fixture-env-old",
        ANTHROPIC_API_KEY="",
        GOOGLE_GEMINI_API_KEY="",
    )
    monkeypatch.setattr(factory, "get_settings", lambda: settings)
    return row, rows, calls, settings


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["model", "row_key", "environment_key"])
async def test_old_failure_cannot_exclude_changed_effective_configuration(configured, change):
    row, rows, calls, settings = configured
    if change == "environment_key":
        row.api_key_encrypted = ""
    await factory.preflight_enabled_rows(1)
    calls.clear()
    if change == "model":
        row.default_model = "new-model"
    elif change == "row_key":
        row.api_key_encrypted = "fixture-new-key"
    else:
        settings.OPENAI_API_KEY = "fixture-env-new"
    factory.invalidate_cache()  # same path the admin config write invokes
    provider = factory.build_llm_provider()
    assert provider.model == row.default_model
    assert len(calls) == 1


def test_explicit_all_disabled_never_bootstraps_environment(configured):
    row, rows, calls, settings = configured
    row.is_enabled = False
    with pytest.raises(LLMUpstreamError):
        factory.build_llm_provider()
    assert not calls


@pytest.mark.asyncio
async def test_all_configured_deterministic_failures_never_bootstrap_environment(configured):
    await factory.preflight_enabled_rows(1)
    with pytest.raises(LLMUpstreamError):
        factory.build_llm_provider()


def test_truly_empty_table_preserves_fresh_install_bootstrap(configured):
    configured[1].clear()
    assert factory.build_llm_provider().model == "env-bootstrap"


@pytest.mark.asyncio
async def test_transient_configuration_remains_available_to_bounded_chain(configured):
    await factory.preflight_enabled_rows(1)
    factory._row_preflight["openai"].update(transient=True)
    assert factory.build_llm_provider().model == "old-model"


@pytest.mark.asyncio
async def test_health_does_not_report_previous_key_failure_as_current(configured):
    row, rows, calls, settings = configured
    await factory.preflight_enabled_rows(1)
    assert factory.get_provider_rows_status()[0]["admitted_to_chain"] is False
    row.api_key_encrypted = "fixture-new-key"
    status = factory.get_provider_rows_status()[0]
    assert status["preflight"]["ok"] is None
    assert status["preflight"]["error_type"] == "configuration_changed"
    assert status["admitted_to_chain"] is True
    assert "fixture-" not in str(status)
    assert "config_identity" not in str(status)


@pytest.mark.asyncio
async def test_observation_contains_no_plain_credentials_and_rechecked_failure_excludes(configured):
    row, rows, calls, settings = configured
    await factory.preflight_enabled_rows(1)
    first = factory._row_preflight["openai"]["config_identity"]
    assert "fixture-" not in str(factory._row_preflight)
    row.default_model = "new-model"
    await factory.preflight_enabled_rows(1)
    assert factory._row_preflight["openai"]["config_identity"] != first
    with pytest.raises(LLMUpstreamError):
        factory.build_llm_provider()


@pytest.mark.asyncio
async def test_deterministic_failure_does_not_expire_into_unverified_admission(configured):
    await factory.preflight_enabled_rows(1)
    factory._row_preflight["openai"]["at"] -= factory._ROW_PREFLIGHT_TTL_S + 1
    with pytest.raises(LLMUpstreamError):
        factory.build_llm_provider()


@pytest.mark.asyncio
async def test_health_reports_a_funded_but_tier_ignored_row_as_not_admitted(monkeypatch):
    """A row for a provider outside `_TIER_AWARE_PROVIDERS` (C2/P1-T6) that
    passes preflight must not show as admitted — /health must agree with the
    real chain `_build_from_db` builds, through the same tier gate."""
    row = SimpleNamespace(
        name="anthropic",
        default_model="claude-opus-4-7",
        priority=1,
        is_enabled=True,
        api_key_encrypted="fixture-key",
        base_url=None,
        extra_config=None,
    )

    async def preflight():
        return {"ok": True, "transient": False, "error_type": None}

    def build(key, model):
        return SimpleNamespace(preflight=preflight, model=model)

    monkeypatch.setattr(factory, "SessionLocal", lambda: Session([row]))
    monkeypatch.setattr(factory, "_row_preflight", {})
    monkeypatch.setattr(factory, "_cache", {})
    monkeypatch.setitem(factory._PROVIDER_BUILDERS, "anthropic", build)

    await factory.preflight_enabled_rows(1)
    status = factory.get_provider_rows_status()[0]
    # Never pinged (CF-2): its verdict could not change what serves a plan.
    assert status["preflight"]["error_type"] == "not_admitted"
    assert status["preflight"]["ok"] is False
    assert status["admitted_to_chain"] is False


@pytest.mark.asyncio
async def test_fresh_preflight_success_recovers_same_config_after_external_resolution(
    configured, monkeypatch
):
    await factory.preflight_enabled_rows(1)
    with pytest.raises(LLMUpstreamError):
        factory.build_llm_provider()

    async def recovered():
        return {"ok": True, "transient": False, "error_type": None}

    monkeypatch.setitem(
        factory._PROVIDER_BUILDERS,
        "openai",
        lambda key, model: SimpleNamespace(preflight=recovered, model=model),
    )
    await factory.preflight_enabled_rows(1)
    assert factory.build_llm_provider().model == "old-model"
