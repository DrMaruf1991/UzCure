"""DeepSeek must not be constructible by the clinical chain.

OWNER DECISION, 2026-07-27. DeepSeek was removed from plan generation after
being made reliable (17/17 live, ~13x cheaper than gpt-5.5). The owner judged
that a fourth author with a different clinical voice biases the platform's
output. Which model authors a plan has been an owner decision on this codebase
since 2026-07-01; this encodes that decision so it cannot drift back.

WHY A TEST AND NOT JUST A DISABLED ROW
--------------------------------------
Routing lives in the `llm_provider_configs` TABLE, not in code. Disabling the row
is one UPDATE away from being undone — by an admin screen, a restored backup, a
seed script, or a test harness that forces a provider primary and dies before its
cleanup runs. That last one is not hypothetical: it happened on 2026-07-27 and
left DeepSeek as the live PRIMARY provider.

With no builder registered, `_build_from_db` skips the row entirely
(`llm_provider_unknown_skipped`), so none of those paths can resurrect it.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.infrastructure import llm_factory


def test_deepseek_has_no_builder():
    """THE GUARD. An unregistered name cannot construct a provider."""
    assert "deepseek" not in llm_factory._PROVIDER_BUILDERS


def test_the_remaining_chain_is_exactly_the_routed_provider():
    # The untiered Anthropic and the Gemini adapters were deleted with the
    # failover chain (LM-23). The tier-aware Claude adapter is registered by
    # owner decision (2026-10-12); PLAN_LLM_PROVIDER selects ONE of the two.
    assert set(llm_factory._PROVIDER_BUILDERS) == {"openai", "anthropic"}


def test_a_stale_deepseek_row_is_skipped_rather_than_built(monkeypatch):
    """The failure mode that matters: a row that still says "deepseek" — in this
    database, a restored backup, or a half-cleaned test run — must be ignored,
    not honoured.

    Asserted on behaviour, not on the source text of `_build_from_db`: the
    previous version of this test matched the literal `_PROVIDER_BUILDERS.get(
    row.name)` and broke the day a `cast()` was wrapped around the argument,
    which changed nothing about whether the row could be built.
    """
    from types import SimpleNamespace

    from app.features.plan_generation.domain.errors import LLMUpstreamError

    row = SimpleNamespace(
        name="deepseek",
        api_key_encrypted="stale-key",
        default_model="deepseek-chat",
        is_enabled=True,
        priority=0,
    )

    class Session:
        def query(self, *a):
            return self

        def filter(self, *a):
            return self

        def order_by(self, *a):
            return self

        def all(self):
            return [row]

        def close(self):
            pass

    monkeypatch.setattr(llm_factory, "_cache", {})
    monkeypatch.setattr(llm_factory, "_row_preflight", {})
    monkeypatch.setattr(llm_factory, "SessionLocal", Session)

    # The only enabled row names a provider with no builder, so nothing is
    # constructed and the chain is empty — not "deepseek authors the plan".
    with pytest.raises(LLMUpstreamError):
        llm_factory.build_llm_provider()


def test_the_module_is_gone():
    """Deleted, not merely unreferenced — an importable provider is one import
    line away from being wired back in."""
    import importlib.util

    assert (
        importlib.util.find_spec("app.features.plan_generation.infrastructure.deepseek_provider")
        is None
    ), "deepseek_provider module must be deleted, not just unregistered"


def test_the_admin_api_cannot_re_add_it():
    """Configuring a provider the chain cannot build would appear to succeed and
    silently do nothing — the exact silent-failure shape this codebase keeps
    producing."""
    from app.api.endpoints.admin_llm import _KNOWN_PROVIDERS

    assert "deepseek" not in _KNOWN_PROVIDERS


def test_historical_cost_attribution_is_deliberately_kept():
    """`llm_usage_logs` still holds real deepseek rows. `_provider_for_model` is a
    LABEL for those rows, not a code path that can generate anything — dropping it
    would silently re-bucket historical spend under "unknown" and corrupt the cost
    dashboards. Kept on purpose; pinned so nobody "finishes the cleanup"."""
    from app.features.plan_generation.jobs.worker import _provider_for_model

    assert _provider_for_model("deepseek-chat") == "deepseek"
