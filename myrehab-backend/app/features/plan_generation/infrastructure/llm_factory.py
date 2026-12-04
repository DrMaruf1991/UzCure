"""Factory: build the active `LLMProvider` for plan generation.

Reads admin-managed `llm_provider_configs` rows (is_enabled=True, ordered
by `priority` ascending) and returns a failover CHAIN: the highest-priority
provider is primary, each lower-priority provider is its backup.

FAILOVER POLICY (C2): clinical plans are authored by the primary. Only a
failure that means the provider is DOWN — a 5xx other than 408/425/429, or a
connection failure — advances to the next configured provider. A 429 is
retried once on its own leg after Retry-After (never replayed across the
chain); quota, account, model-name and forced-contract faults, and
request/schema defects, all stay on their leg, so no provider can hide a
defect that rejects the same payload everywhere. The downstream verdict /
requires_doctor_approval gating applies identically regardless of which
provider authored the plan. Failover is off whenever only one provider is
enabled (a single row, or the empty-table bootstrap).

Bootstrap: if the table is empty (fresh install before the admin seeds it),
uses the env-configured bootstrap provider. Cache TTL = 60s so admin edits
take effect within a minute without per-request DB pressure.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any, Callable, cast

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.database import SessionLocal
from app.features.plan_generation.application.ports import LLMProvider
from app.features.plan_generation.domain.errors import LLMUpstreamError
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.application.spend_ledger import (
    SpendTrackingLLMProvider,
)
from app.features.plan_generation.infrastructure.anthropic_provider import (
    AnthropicLLMProvider,
)
from app.features.plan_generation.infrastructure.fallback_provider import (
    FallbackLLMProvider,
)
from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
    RateLimitRetryLLMProvider,
)
from app.features.plan_generation.infrastructure.gemini_provider import (
    GeminiLLMProvider,
)
from app.features.plan_generation.infrastructure.openai_provider import (
    OpenAILLMProvider,
)
from app.models.llm_provider_config import LlmProviderConfig
from app.services.circuit_breaker import RedisCircuitBreaker, get_redis_client_for_cb

logger = logging.getLogger(__name__)


_CACHE_TTL_SECONDS = 60.0
_cache: dict[str, tuple[float, LLMProvider]] = {}

# Per-provider circuit breakers, keyed by provider name. Module-level so the
# same breaker instance (and its in-memory trip state) survives chain rebuilds
# every cache cycle. Redis-backed when available; in-memory fallback otherwise.
_breakers: dict[str, RedisCircuitBreaker] = {}


def _tier_admitted(name: str) -> bool:
    """The ONE tier-aware admission check (C2/D2). `_build_from_db` (the real
    chain) and `get_provider_rows_status` (/health) both call this, so /health
    can never report a row as admitted that the chain does not actually use."""
    return name in _TIER_AWARE_PROVIDERS


def _breaker_for(name: str) -> RedisCircuitBreaker:
    cb = _breakers.get(name)
    if cb is None:
        cb = RedisCircuitBreaker(name, redis_client=get_redis_client_for_cb())
        _breakers[name] = cb
    return cb


# Providers whose adapter maps `routing_tier` to a model (openai_provider.py:135-139).
# Anthropic and Gemini use their row's model for every stage
# (anthropic_provider.py:111, gemini_provider.py:199), so economy work would run
# on a premium model. They are admitted again when their adapter maps tiers (D2).
_TIER_AWARE_PROVIDERS = frozenset({"openai"})

# Provider name → constructor adapter. Each adapter takes (api_key, model)
# and returns an `LLMProvider` instance. Adding a new provider is a one-line
# registration here.
_PROVIDER_BUILDERS: dict[str, Callable[[str, str], LLMProvider]] = {
    "anthropic": lambda key, model: AnthropicLLMProvider(api_key=key or None, model=model),
    "openai": lambda key, model: OpenAILLMProvider(api_key=key or None, model=model),
    "gemini": lambda key, model: GeminiLLMProvider(api_key=key, model=model),
    # DEEPSEEK IS DELIBERATELY ABSENT — owner decision, 2026-07-27.
    #
    # It was removed from the clinical chain after being made reliable (17/17
    # live, ~13x cheaper than gpt-5.5): the owner judged that a fourth author
    # with a different clinical voice biases the platform's output, and which
    # model authors a plan is an owner call, not a technical one.
    #
    # An unregistered name is SKIPPED by _build_from_db, so a stale
    # `llm_provider_configs` row named "deepseek" — in this database or any
    # restored backup — can never construct a provider. That is the point of
    # removing it here rather than only disabling the row.
}


def build_llm_provider() -> LLMProvider:
    """Return the active provider chain.

    Cached for `_CACHE_TTL_SECONDS` so a stable workflow (plan-gen burst)
    doesn't hammer the DB. Cache is keyed on a single string so any update
    to the table invalidates the whole entry on the next read.
    """
    # Before anything reaches the database or a vendor. A local environment
    # running on fixtures has no `llm_provider_configs` rows worth consulting
    # and no account to fail over to, and the fixture skips the fallback wrapper
    # but keeps the spend and recording leaf (and that leaf's per-leg 429 retry,
    # which it never triggers), so a fixture job is ledgered like a funded one
    # and meets the dispatch cap (C10, P1-T2). `Settings.validate_fixture_mode`
    # has already refused this configuration outside development.
    settings = get_settings()
    if getattr(settings, "LLM_FIXTURE_MODE", False):
        cached_fixture = _cache.get("fixture")
        if cached_fixture:
            return cached_fixture[1]
        from app.features.plan_generation.infrastructure.fixture_provider import (
            build_fixture_provider,
        )

        provider: LLMProvider = _accounted_leaf(build_fixture_provider(), "local-fixture")
        logger.warning(
            "LLM_FIXTURE_MODE is on: generations are answered locally and are not "
            "clinical output. Environment=%s",
            settings.ENVIRONMENT,
        )
        _cache["fixture"] = (time.monotonic(), provider)
        return provider

    cached = _cache.get("chain")
    if cached and (time.monotonic() - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1]

    db = SessionLocal()
    try:
        # A 429 is retried on the leaf that received it (_accounted_leaf), never
        # by replaying the whole chain from the primary (C2).
        provider = _build_from_db(db)
    finally:
        db.close()

    _cache["chain"] = (time.monotonic(), provider)
    return provider


def active_primary_model() -> str:
    """The model id the NEXT generation will actually author its plan with.

    Why this exists
    ---------------
    `PLAN_V2_MODEL` is an env var; the model that actually runs is
    `llm_provider_configs.default_model` of the highest-priority enabled row.
    Those are two independent sources of truth, and they were already out of
    step in production: PLAN_V2_MODEL said "claude-opus-4-8" while every plan
    reported `__meta.model == "gpt-5.5"`.

    That mattered because settings.py derives the whole timeout budget — the job
    watchdog included — from `timeout_profile_for(PLAN_V2_MODEL)`. A budget
    sized for a model that is not running is a JOB_TIMEOUT waiting for the first
    case big enough to need the real one. It was harmless only by luck: an
    unknown model falls through to the largest (fail-safe) profile, so both
    resolved to the same numbers.

    Reads the SAME cached chain `build_llm_provider()` returns, so this costs no
    extra database round-trip and can never disagree with the provider that
    serves the request.

    Returns "" when the model cannot be determined; callers must treat that as
    "unknown" and keep their fail-safe default rather than inventing one.
    """
    provider: Any = build_llm_provider()
    # FallbackLLMProvider nests primary-first; walk to the leaf that authors the
    # plan. Bounded so a malformed cyclic chain cannot spin.
    for _ in range(8):
        inner = getattr(provider, "_inner", None)
        if inner is not None:
            provider = inner
            continue
        nxt = getattr(provider, "_primary", None)
        if nxt is None:
            break
        provider = nxt
    return getattr(provider, "_model", "") or ""


def invalidate_cache() -> None:
    """Drop the cached chain. Call after admin-side config writes so the
    next plan-generation request rebuilds with the new settings."""
    _cache.clear()


# ROW-LEVEL PREFLIGHT (config contract, 2026-09-03).
#
# The boot preflight validates the CHAIN and stops at the first healthy leg, so
# a backup row that can never serve is invisible to it. Production ran that way
# for seven days: anthropic ("credit balance is too low") and gemini (quota
# exhausted) sat enabled behind openai, every OpenAI failure paid a ~0.6 s dead
# tail through both, and all 49 chains were re-labelled "No configured
# generation provider is currently available" while the true cause was an
# OpenAI timeout or truncation (audit G, D1). A row is therefore admitted to the
# chain only while its current configuration has not failed deterministically.
# Time passing does not verify a failed configuration: a fresh preflight or a
# changed configuration resolves that observation. Transient failures stay
# eligible for the existing bounded recovery and fallback policy.
_ROW_PREFLIGHT_TTL_S = 24 * 3600.0
_row_preflight: dict[str, dict[str, Any]] = {}


def _preflight_config_identity(row: Any) -> str:
    """Private identity of the configuration observed, never exposed in health.

    Include effective credentials so a key rotation cannot inherit a previous
    account's failure. Only a digest is retained; no raw credentials are stored
    in the observation, logs or diagnostic response.
    """
    settings = get_settings()
    key = getattr(row, "api_key_encrypted", None) or ""
    if not key and row.name in {"openai", "anthropic"}:
        field = "OPENAI_API_KEY" if row.name == "openai" else "ANTHROPIC_API_KEY"
        key = getattr(settings, field, None) or ""
    model = row.default_model
    if not model and row.name == "openai":
        model = getattr(settings, "OPENAI_GENERATION_MODEL", "")
    elif not model and row.name == "anthropic":
        from app.features.plan_generation.settings import get_plan_v2_settings

        model = get_plan_v2_settings().PLAN_V2_MODEL
    material = {
        "provider": row.name,
        "model": model,
        "credential": key,
        "base_url": getattr(row, "base_url", None),
        "extra_config": getattr(row, "extra_config", None),
    }
    return hashlib.sha256(
        json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def rows_after_preflight(
    rows: list[tuple[str, str]],
    status: dict[str, dict[str, Any]],
    now: float,
    ttl_s: float = _ROW_PREFLIGHT_TTL_S,
    *,
    config_identities: dict[str, str] | None = None,
) -> tuple[list[tuple[str, str]], list[dict[str, Any]]]:
    """Keep rows without a deterministic failure of this exact configuration.

    TTL marks an old observation for diagnostics; it never turns a known
    deterministic failure into an unverified healthy provider.
    """
    kept: list[tuple[str, str]] = []
    excluded: list[dict[str, Any]] = []
    for name, model in rows:
        st = status.get(name) or {}
        same_config = bool(st) and st.get("model") == model
        if same_config and config_identities is not None:
            same_config = (
                st.get("config_identity") == config_identities.get(name)
                and name in config_identities
            )
        dead = same_config and st.get("ok") is False and st.get("transient") is False
        if dead:
            excluded.append(
                {
                    "name": name,
                    "model": model,
                    "error_type": st.get("error_type"),
                    "at": st.get("at"),
                    "observation_expired": (now - float(st.get("at", 0.0))) >= ttl_s,
                }
            )
        else:
            kept.append((name, model))
    return kept, excluded


async def preflight_enabled_rows(timeout_s: float) -> dict[str, dict[str, Any]]:
    """Preflight EVERY enabled provider row on its own leaf provider and record
    the verdict. Never raises. After it runs, the chain cache is dropped so the
    next build excludes rows that failed deterministically."""
    import asyncio

    db = SessionLocal()
    try:
        rows = (
            db.query(LlmProviderConfig)
            .filter(LlmProviderConfig.is_enabled.is_(True))
            .order_by(LlmProviderConfig.priority.asc(), LlmProviderConfig.name.asc())
            .all()
        )
        specs = [
            (
                cast(str, r.name),
                cast(str, r.api_key_encrypted or ""),
                cast(str, r.default_model),
                int(r.priority),
                _preflight_config_identity(r),
            )
            for r in rows
        ]
    except Exception as e:  # noqa: BLE001 — a DB blip must not block boot
        logger.warning("llm_row_preflight_rows_unavailable reason=%s", e)
        return dict(_row_preflight)
    finally:
        db.close()

    for name, key, model, priority, config_identity in specs:
        builder = _PROVIDER_BUILDERS.get(name)
        if builder is None:
            continue
        verdict: dict[str, Any]
        try:
            leaf = builder(key, model)
            pf = getattr(leaf, "preflight", None)
            if not callable(pf):
                verdict = {"ok": False, "transient": True, "error_type": "preflight_unavailable"}
            else:
                verdict = await asyncio.wait_for(pf(), timeout=timeout_s + 3.0)
        except (asyncio.TimeoutError, TimeoutError):
            verdict = {"ok": False, "transient": True, "error_type": "timeout"}
        except Exception as e:  # noqa: BLE001 — a raising leg must not abort the sweep
            verdict = {
                "ok": False,
                "transient": True,
                "error_type": "preflight_raised",
                "message": str(e)[:200],
            }
        _row_preflight[name] = {
            "ok": bool(verdict.get("ok")),
            "transient": bool(verdict.get("transient", True)),
            "error_type": verdict.get("error_type"),
            "model": model,
            "priority": priority,
            "config_identity": config_identity,
            "at": time.time(),
            "latency_ms": verdict.get("latency_ms"),
        }
        logger.info(
            "llm_row_preflight name=%s model=%s ok=%s transient=%s error_type=%s",
            name,
            model,
            verdict.get("ok"),
            verdict.get("transient"),
            verdict.get("error_type"),
        )
    invalidate_cache()
    return dict(_row_preflight)


def get_provider_rows_status() -> list[dict[str, Any]]:
    """Every enabled row with its last preflight verdict and whether the chain
    currently admits it. For /health; never raises."""
    try:
        db = SessionLocal()
        try:
            rows = (
                db.query(LlmProviderConfig)
                .order_by(LlmProviderConfig.priority.asc(), LlmProviderConfig.name.asc())
                .all()
            )
            specs = [
                (
                    cast(str, r.name),
                    cast(str, r.default_model),
                    bool(r.is_enabled),
                    int(r.priority),
                    bool(r.api_key_encrypted),
                    _preflight_config_identity(r),
                )
                for r in rows
            ]
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001 — health must never raise
        return [{"error": str(e)[:120]}]
    enabled = [(name, model) for name, model, enabled, _, _, _ in specs if enabled]
    identities = {name: identity for name, _, _, _, _, identity in specs}
    kept, _ = rows_after_preflight(
        enabled, _row_preflight, time.time(), config_identities=identities
    )
    admitted = {n for n, _ in kept if _tier_admitted(n)}
    out = []
    for name, model, is_enabled, priority, key_in_row, config_identity in specs:
        st = _row_preflight.get(name) or {}
        if st and (st.get("model") != model or st.get("config_identity") != config_identity):
            st = {"error_type": "configuration_changed"}
        out.append(
            {
                "name": name,
                "model": model,
                "priority": priority,
                "enabled": is_enabled,
                "key_source": "row" if key_in_row else "env",
                "preflight": {
                    "ok": st.get("ok"),
                    "transient": st.get("transient"),
                    "error_type": st.get("error_type", "not_run"),
                    "at": st.get("at"),
                },
                "admitted_to_chain": is_enabled and name in admitted,
            }
        )
    return out


def _accounted_leaf(provider: LLMProvider, name: str = "") -> LLMProvider:
    # Each attempt, including a 429 retry, is a recorded physical dispatch, so the
    # ledger and the six-call cap both see it.
    return RateLimitRetryLLMProvider(
        RecordingLLMProvider(SpendTrackingLLMProvider(provider), provider_name=name)
    )


def _build_from_db(db: Session) -> LLMProvider:
    configured_rows = (
        db.query(LlmProviderConfig)
        .order_by(LlmProviderConfig.priority.asc(), LlmProviderConfig.name.asc())
        .all()
    )
    if not configured_rows:
        logger.info("llm_provider_db_empty falling_back_to_env_bootstrap")
        return _accounted_leaf(_bootstrap_from_env())
    rows = [row for row in configured_rows if row.is_enabled]
    _, excluded = rows_after_preflight(
        [(cast(str, r.name), cast(str, r.default_model)) for r in rows],
        _row_preflight,
        time.time(),
        config_identities={cast(str, r.name): _preflight_config_identity(r) for r in rows},
    )
    if excluded:
        logger.warning("llm_provider_rows_excluded_by_preflight rows=%s", excluded)
        dead = {e["name"] for e in excluded}
        rows = [r for r in rows if r.name not in dead]

    ignoring = [cast(str, r.name) for r in rows if not _tier_admitted(r.name)]
    if ignoring:
        logger.warning("llm_provider_rows_ignore_routing_tier_skipped rows=%s", ignoring)
        rows = [r for r in rows if _tier_admitted(r.name)]

    instances: list[tuple[str, LLMProvider]] = []
    for row in rows:
        builder = _PROVIDER_BUILDERS.get(cast(str, row.name))
        if builder is None:
            logger.warning("llm_provider_unknown_skipped name=%s", row.name)
            continue
        api_key = cast(str, row.api_key_encrypted or "")
        try:
            instances.append(
                (
                    cast(str, row.name),
                    _accounted_leaf(
                        builder(api_key, cast(str, row.default_model)), cast(str, row.name)
                    ),
                )
            )
        except Exception as e:  # noqa: BLE001 — bad row shouldn't kill chain
            logger.warning(
                "llm_provider_init_failed name=%s model=%s reason=%s",
                row.name,
                row.default_model,
                e,
            )

    if not instances:
        raise LLMUpstreamError(
            "No enabled configured generation provider is available. "
            "Explicit database configuration does not fall back to environment providers."
        )

    if len(instances) == 1:
        return instances[0][1]

    # FAILOVER (owner decision 2026-07-01 reversed 2026-07-07, narrowed by C2):
    # build a nested FallbackLLMProvider chain, primary first. Only a primary
    # failure that means the provider is DOWN (a 5xx other than 408/425/429, or
    # a connection failure) advances to the next provider; a 429, quota,
    # account, model-name or forced-contract fault stays on its leg and
    # surfaces instead.
    chain = _chain_with_fallback(instances)
    logger.info("llm_fallback_chain_active order=%s", [n for n, _ in instances])
    return chain


def _chain_with_fallback(
    instances: list[tuple[str, LLMProvider]],
) -> LLMProvider:
    """Fold ordered (name, provider) pairs into a nested FallbackLLMProvider.

    instances[0] is the primary; each subsequent entry is the next backup.
    Built right-to-left so ``Fallback(A, Fallback(B, C))`` tries A→B→C. A
    per-provider circuit breaker is attached to each leg; a `fallback_breaker`
    is passed only when the fallback is a LEAF (a nested Fallback owns its own
    breakers via get_status_map — matching FallbackLLMProvider's contract).
    """
    node_name, node = instances[-1]
    node_is_leaf = True
    for name, provider in reversed(instances[:-1]):
        node = FallbackLLMProvider(
            primary=provider,
            fallback=node,
            primary_name=name,
            fallback_name=node_name,
            primary_breaker=_breaker_for(name),
            fallback_breaker=_breaker_for(node_name) if node_is_leaf else None,
        )
        node_is_leaf = False
        node_name = name
    return node


# Bootstrap preference order. WHICH vendor is primary is CONFIGURATION, never a
# constant. Hardcoding one made an unkeyed or unfunded account an unconditional
# outage even when another provider was configured and healthy: reproduced
# 2026-08-30 in a production-equivalent analogue, where job 0c85949d died on an
# Anthropic 401 while a funded OPENAI_API_KEY sat unused, because
# llm_provider_configs was empty and this path ignored it.
_BOOTSTRAP_PREFERENCE: tuple[str, ...] = ("openai", "anthropic", "gemini")


def _bootstrap_keys() -> dict[str, str]:
    """Configured provider API keys by name; empty string when unset."""
    from app.core.config import settings

    return {
        "openai": (settings.OPENAI_API_KEY or "").strip(),
        "anthropic": (settings.ANTHROPIC_API_KEY or "").strip(),
        "gemini": (settings.GOOGLE_GEMINI_API_KEY or "").strip(),
    }


def _bootstrap_from_env() -> LLMProvider:
    """Fresh-install wiring before the admin seeds `llm_provider_configs`.

    Primary-only by clinical-safety policy (owner decision, 2026-07-01): a
    clinical plan is authored by the primary model only - never a backup. If it
    is unavailable the job fails closed and the doctor retries. That policy is
    UNCHANGED here; what changed is that the primary's IDENTITY is resolved from
    configuration instead of being a hardcoded vendor.

    Fails closed with a typed error when nothing is configured, rather than
    returning a provider guaranteed to fail authentication at call time - which
    surfaced to doctors as an opaque upstream 401.
    """
    keys = _bootstrap_keys()
    for name in _BOOTSTRAP_PREFERENCE:
        if not keys.get(name):
            continue
        builder = _PROVIDER_BUILDERS.get(name)
        if builder is None:
            continue
        logger.warning(
            "llm_bootstrap_primary_selected name=%s reason=llm_provider_configs_empty",
            name,
        )
        return builder(keys[name], "")

    raise LLMUpstreamError(
        "No LLM provider is configured: llm_provider_configs has no usable row "
        "and no provider API key is set (checked "
        + ", ".join(_BOOTSTRAP_PREFERENCE)
        + "). Seed llm_provider_configs or set a provider API key."
    )


def get_plan_chain_status() -> dict:
    """Circuit-breaker status for the LIVE plan-generation provider chain,
    in the same shape as llm_router.stats['circuit_breakers'] so health/monitoring
    endpoints can report the chain plan generation actually uses. Absence of
    instrumentation is unknown health, never evidence of a closed circuit."""
    cached = _cache.get("chain")
    chain = cached[1] if cached else None
    if chain is None:
        return {"error": "plan_chain_not_built"}
    get_map = getattr(chain, "get_status_map", None)
    if callable(get_map):
        status = get_map()
        if status:
            return status
    return {"error": "plan_circuit_status_unavailable"}


async def run_llm_preflight(timeout_s: float) -> dict:
    """Validate the ACTIVE plan-generation provider (env- or DB-resolved) with a
    tiny real call. Returns a structured result:
        {ok, transient, provider, model, error_type, message, latency_ms}
    Never raises — the caller decides whether to fail the boot based on `ok`
    and `transient`. A provider without a `preflight()` method is reported as
    ok=False / transient=True (`preflight_unavailable`): visible as a real gap,
    but never boot-blocking, since "could not validate" is weaker evidence than
    "validated and wrong".
    """
    import asyncio

    try:
        provider = build_llm_provider()
    except Exception as e:  # noqa: BLE001 — provider construction itself failed
        # TRANSIENT: failing to even BUILD the provider (e.g. a DB blip reading
        # llm_provider_configs) is an infrastructure error, NOT a model/key
        # misconfiguration — it must never block boot on preflight grounds.
        return {
            "ok": False,
            "transient": True,
            "provider": "unknown",
            "model": None,
            "error_type": "provider_init",
            "message": str(e)[:300],
            "latency_ms": 0,
        }

    pf = getattr(provider, "preflight", None)
    if not callable(pf):
        # FAIL-VISIBLE, NOT FAIL-OPEN. This previously returned ok=True, so a check
        # that never ran was indistinguishable from a check that passed — and that
        # is exactly what production did (verified live 2026-07-21). ok=False makes
        # the gap visible in /health and app.state.llm_preflight; transient=True
        # keeps it non-boot-blocking, because "we could not validate" is not the
        # same evidence as "the model/key are wrong". See DEFECT_LEDGER D-03.
        return {
            "ok": False,
            "transient": True,
            "provider": type(provider).__name__,
            "model": getattr(provider, "_model", None),
            "error_type": "preflight_unavailable",
            "message": (
                f"{type(provider).__name__} exposes no preflight() — "
                "model/key NOT validated at boot"
            ),
            "latency_ms": 0,
        }

    try:
        # Hard wall-clock guard so a hung upstream can never block boot forever.
        return await asyncio.wait_for(pf(), timeout=timeout_s + 3.0)
    except (asyncio.TimeoutError, TimeoutError):
        return {
            "ok": False,
            "transient": True,
            "provider": type(provider).__name__,
            "model": getattr(provider, "_model", None),
            "error_type": "timeout",
            "message": f"preflight exceeded {timeout_s + 3.0:.0f}s",
            "latency_ms": int((timeout_s + 3.0) * 1000),
        }
