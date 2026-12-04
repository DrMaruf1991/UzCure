"""Protected full health uses generation authority, not a legacy vendor key."""
import pytest
from starlette.requests import Request


@pytest.mark.parametrize("configured,warning", [
    (True, None),
    (False, "No admitted generation provider credentials are configured"),
    (None, "Generation provider configuration is not verified"),
])
def test_full_health_preserves_generation_provider_tristate(monkeypatch, configured, warning):
    from app import main
    from app.api.endpoints import health
    from app.core.config import settings
    from app.features.plan_generation.infrastructure import generation_readiness

    monkeypatch.setattr(health, "_probe_authorized", lambda _: True)
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "synthetic-presence-only")
    # Configuration observation only. No provider dispatch or preflight runs.
    monkeypatch.setattr(generation_readiness, "_provider_configured", lambda: configured)
    monkeypatch.setattr(main.app.state, "llm_preflight", {"ok": True, "model": "synthetic"}, raising=False)
    monkeypatch.setattr(main, "_db_pool_budget_condition", lambda *a: {
        "configured_max_connections": 100, "fits": True, "overstates_capacity": False,
    })
    request = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1)})
    result = main.health(request=request, x_internal_probe="synthetic")
    assert isinstance(result, dict), getattr(result, "body", result)
    assert result["llm"]["any_llm_configured"] is configured
    assert result["llm"]["claude_configured"] is False
    assert result["llm"]["openai_configured"] is True
    assert result["llm"].get("warning") == warning
    assert result["llm"]["preflight"]["ok"] is True
    if configured is not True:
        assert result["status"] == "degraded"
    assert "synthetic-presence-only" not in str(result["llm"])
