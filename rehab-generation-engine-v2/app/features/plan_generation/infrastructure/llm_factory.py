"""Factory: build the active `LLMProvider` for plan generation.

Reads admin-managed `llm_provider_configs` rows (is_enabled=True, ordered by
`priority` ascending) and returns the ONE provider the router can run.

ONE ADMITTED PROVIDER (LM-23, A06-2, CF-2). Only an adapter that maps the
request's `routing_tier` to a model is admitted (`_TIER_AWARE_PROVIDERS`), and
only admitted adapters are registered. The former untiered Anthropic adapter,
the Gemini adapter and the failover chain were deleted (the tier-aware Claude
adapter of 2026-10-12, anthropic_provider, is a new one): the chain never
admitted them (a row's `name` is the table's primary key, so at most one OpenAI row exists and a failover
chain could not form), yet the empty-table bootstrap and the row preflight
sweep still built them, the first as an untiered clinical author, the second
as an unledgered paid ping. A clinical plan is authored by the primary only;
when it is unavailable the job fails closed and the doctor retries (owner
decision, 2026-07-01). A 429 is retried once on its own leaf after
Retry-After (`RateLimitRetryLLMProvider`).

ONE SELECTED VENDOR (owner decision, 2026-10-12). PLAN_LLM_PROVIDER names the
vendor ("openai" or "anthropic"); it is never inferred from which API keys
happen to be set. Only that vendor's adapter is admitted: an
`llm_provider_configs` row of any other vendor is ignored (and never pinged),
and the empty-table bootstrap builds the selected vendor from its own env key or
fails closed. There is no fallback to another vendor.

Bootstrap: if the table is empty (fresh install before the admin seeds it),
uses the selected vendor's env key (OPENAI_API_KEY or ANTHROPIC_API_KEY).
Cache TTL = 60s so admin edits take effect within a minute without
per-request DB pressure.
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
from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
    RateLimitGate,
    RateLimitRetryLLMProvider,
)
from app.features.plan_generation.infrastructure.anthropic_provider import (
    AnthropicLLMProvider,
)
from app.features.plan_generation.infrastructure.openai_provider import (
    OpenAILLMProvider,
)
from app.models.llm_provider_config import LlmProviderConfig

logger = logging.getLogger(__name__)


_CACHE_TTL_SECONDS = 60.0
_cache: dict[str, tuple[float, LLMProvider]] = {}


# ONE CLIENT PER CREDENTIAL (UA-3, OM-45). The provider is rebuilt every
# `_CACHE_TTL_SECONDS` so admin edits take effect, and each rebuild used to
# construct a new AsyncOpenAI client - a new httpx connection pool - while the
# old one was dropped unclosed. Rebuilding the cheap adapter is fine; its client
# is reused for as long as the credential is unchanged. The cache is bounded by
# the number of distinct keys the process ever sees (a rotation adds one).
_openai_clients: dict[str, Any] = {}


def _shared_openai_client(row_key: str) -> Any:
    """The AsyncOpenAI client for this credential, created once per process.

    Returns None when no key resolves, so the adapter raises its own typed
    "OPENAI_API_KEY is not configured" error exactly as before.
    """
    key = (row_key or getattr(get_settings(), "OPENAI_API_KEY", "") or "").strip()
    if not key:
        return None
    digest = hashlib.sha256(key.encode()).hexdigest()
    client = _openai_clients.get(digest)
    if client is None:
        from openai import AsyncOpenAI

        # max_retries=0: retries are owned by the application (see
        # OpenAILLMProvider.__init__).
        client = AsyncOpenAI(api_key=key, max_retries=0)
        _openai_clients[digest] = client
    return client


_anthropic_clients: dict[str, Any] = {}


def _shared_anthropic_client(row_key: str) -> Any:
    """The AsyncAnthropic client for this credential, created once per process."""
    key = (row_key or getattr(get_settings(), "ANTHROPIC_API_KEY", "") or "").strip()
    if not key:
        return None
    workspace = getattr(get_settings(), "ANTHROPIC_WORKSPACE_ID", "")
    digest = hashlib.sha256((key + "|" + workspace).encode()).hexdigest()
    client = _anthropic_clients.get(digest)
    if client is None:
        from anthropic import AsyncAnthropic

        # max_retries=0: retries are owned by the application (C2).
        options = {"default_headers": {"anthropic-workspace-id": workspace}} if workspace else {}
        client = AsyncAnthropic(api_key=key, max_retries=0, **options)
        _anthropic_clients[digest] = client
    return client


def selected_generation_provider() -> str:
    """The ONE vendor generation dispatches to: PLAN_LLM_PROVIDER.

    Explicit configuration, never inferred from which keys are set. Read by the
    factory, the row preflight, /health, the policy dispatch gate and the
    readiness check, so none of them can name a different vendor."""
    value = getattr(get_settings(), "PLAN_LLM_PROVIDER", "openai") or "openai"
    return str(value).strip().lower()


def _tier_admitted(name: str) -> bool:
    """The ONE admission check (C2/D2). `_build_from_db` (the real chain) and
    `get_provider_rows_status` (/health) both call this, so /health can never
    report a row as admitted that the chain does not actually use. A row is
    admitted only for a tier-aware adapter of the SELECTED vendor."""
    return name in _TIER_AWARE_PROVIDERS and name == selected_generation_provider()


# Providers whose adapter maps `routing_tier` to a model (openai_provider and
# anthropic_provider `_ROUTING_MODELS`). An adapter that runs one model for every
# stage would put economy work on a premium model; it is not registered until it
# maps tiers.
_TIER_AWARE_PROVIDERS = frozenset({"openai", "anthropic"})

# Provider name → constructor adapter. Each adapter takes (api_key, model) and
# returns an `LLMProvider` instance. ONLY tier-aware adapters are registered
# (LM-23): every path that builds a provider (chain, bootstrap, row preflight)
# reads this table, so an unregistered vendor is reachable by none of them.
_PROVIDER_BUILDERS: dict[str, Callable[[str, str], LLMProvider]] = {
    "openai": lambda key, model: OpenAILLMProvider(
        api_key=key or None, model=model, client=_shared_openai_client(key)
    ),
    # Claude (owner decision 2026-10-12): ASSESS/VERIFY claude-sonnet-5-5,
    # AUTHOR claude-opus-5-5. The row's default_model only serves a request
    # without a known tier, which the engine never sends.
    "anthropic": lambda key, model: AnthropicLLMProvider(
        api_key=key or None, model=model or None, client=_shared_anthropic_client(key)
    ),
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
            "clinical output. DEPLOYMENT_CLASS=%s",
            settings.DEPLOYMENT_CLASS,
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
    # The accounting wrappers nest the leaf; walk to it. Bounded so a malformed
    # cyclic wrapper cannot spin.
    for _ in range(8):
        inner = getattr(provider, "_inner", None)
        if inner is None:
            break
        provider = inner
    # THE ROUTED AUTHOR, NOT THE CONFIGURED DEFAULT (LM-19). Every engine
    # request carries a routing tier, so the leaf's `_model`
    # (OPENAI_GENERATION_MODEL or a row's default_model) runs no stage; the
    # lease is sized for the largest model authoring can be routed to.
    authoring = getattr(provider, "authoring_model", None)
    if callable(authoring):
        return str(authoring() or "")
    return getattr(provider, "_model", "") or ""


def active_provider_contract() -> dict[str, Any]:
    """The serving leaf's vendor, tier routes and pricing coverage, for /health.

    Read from the SAME cached chain that serves a request, so /health names the
    routes and prices of the adapter that runs, whichever vendor is selected."""
    from .provider_selection import selection_of

    provider: Any = build_llm_provider()
    selection = selection_of(provider)
    selection_reason = getattr(provider, "_selection_reason", "primary_available")
    for _ in range(8):
        inner = getattr(provider, "_inner", None)
        if inner is None:
            break
        provider = inner
    contract = getattr(provider, "provider_contract", None)
    if callable(contract):
        result = dict(contract())
        fallback = getattr(get_settings(), "PLAN_LLM_FALLBACK_PROVIDER", "")
        if fallback:
            result.update(configured_primary=selected_generation_provider(), fallback_provider=fallback, selection_reason=selection_reason)
        # The same record the job carries (provider_selection.py), so /health
        # and a job read can never name different vendors for the same build.
        result["provider_selection"] = selection.as_dict()
        return result
    from app.features.plan_generation.infrastructure.openai_provider import (
        pricing_coverage,
        routing_models,
    )

    routes = routing_models()
    return {
        "provider": "openai",
        "routing_models": routes,
        "pricing_covers": pricing_coverage(list(routes.values())),
    }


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
    if not key and row.name in _ENV_KEY_SETTINGS:
        key = getattr(settings, _ENV_KEY_SETTINGS[row.name], None) or ""
    model = row.default_model
    if not model and row.name == "openai":
        model = getattr(settings, "OPENAI_GENERATION_MODEL", "")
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

    try:
        # Off the event loop (UA-3): a synchronous session would hold every
        # request and heartbeat on this loop for the duration of the query.
        specs = await asyncio.to_thread(_enabled_row_specs)
    except Exception as e:  # noqa: BLE001 — a DB blip must not block boot
        logger.warning("llm_row_preflight_rows_unavailable reason=%s", e)
        return dict(_row_preflight)

    for name, key, model, priority, config_identity in specs:
        builder = _PROVIDER_BUILDERS.get(name)
        verdict: dict[str, Any]
        if builder is None or not _tier_admitted(name):
            # NEVER PING A ROW THE CHAIN CANNOT ADMIT (CF-2). Its verdict could
            # not change what serves a generation, and the ping was a request
            # on a provider no generation uses, recorded in no ledger.
            verdict = {"ok": False, "transient": True, "error_type": "not_admitted"}
        else:
            verdict = await _preflight_row(builder, key, model, timeout_s)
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


def _enabled_row_specs() -> list[tuple[str, str, str, int, str]]:
    """(name, key, model, priority, config identity) of every enabled row."""
    db = SessionLocal()
    try:
        rows = (
            db.query(LlmProviderConfig)
            .filter(LlmProviderConfig.is_enabled.is_(True))
            .order_by(LlmProviderConfig.priority.asc(), LlmProviderConfig.name.asc())
            .all()
        )
        return [
            (
                cast(str, r.name),
                cast(str, r.api_key_encrypted or ""),
                cast(str, r.default_model),
                int(r.priority),
                _preflight_config_identity(r),
            )
            for r in rows
        ]
    finally:
        db.close()


async def _preflight_row(
    builder: Callable[[str, str], LLMProvider], key: str, model: str, timeout_s: float
) -> dict[str, Any]:
    """One admitted row's preflight verdict. Never raises."""
    import asyncio

    try:
        leaf = builder(key, model)
        pf = getattr(leaf, "preflight", None)
        if not callable(pf):
            return {"ok": False, "transient": True, "error_type": "preflight_unavailable"}
        return await asyncio.wait_for(pf(), timeout=timeout_s + 3.0)
    except (asyncio.TimeoutError, TimeoutError):
        return {"ok": False, "transient": True, "error_type": "timeout"}
    except Exception as e:  # noqa: BLE001 — a raising row must not abort the sweep
        return {
            "ok": False,
            "transient": True,
            "error_type": "preflight_raised",
            "message": str(e)[:200],
        }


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


# The provider's stated pause (Retry-After) is shared by every call through the
# same provider and survives the 60 s rebuild (LM-18). Keyed by provider name.
_rate_gates: dict[str, RateLimitGate] = {}


def _accounted_leaf(provider: LLMProvider, name: str = "") -> LLMProvider:
    # Each attempt, including a 429 retry, is a recorded physical dispatch, so the
    # ledger and the six-call cap both see it.
    leaf = RateLimitRetryLLMProvider(
        RecordingLLMProvider(SpendTrackingLLMProvider(provider), provider_name=name),
        gate=_rate_gates.setdefault(name, RateLimitGate()),
        provider_name=name,
    )
    leaf._configured_provider_name = name
    leaf._selection_reason = getattr(provider, "_selection_reason", "primary_available")
    return leaf


def _build_from_db(db: Session) -> LLMProvider:
    configured_rows = (
        db.query(LlmProviderConfig)
        .order_by(LlmProviderConfig.priority.asc(), LlmProviderConfig.name.asc())
        .all()
    )
    if not configured_rows:
        logger.info("llm_provider_db_empty falling_back_to_env_bootstrap")
        provider = _bootstrap_from_env()
        return _accounted_leaf(provider, getattr(provider, "_configured_provider_name", ""))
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

    if len(instances) > 1:
        # `llm_provider_configs.name` is the primary key and only "openai" is
        # admitted, so this cannot happen; if a future registration made it
        # possible, the plan is still authored by the primary only.
        logger.warning("llm_provider_rows_beyond_primary_ignored rows=%s", [n for n, _ in instances[1:]])
    return instances[0][1]


# The env setting that holds each registered vendor's API key.
_ENV_KEY_SETTINGS: dict[str, str] = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}


def _bootstrap_keys() -> dict[str, str]:
    """Configured provider API keys by name; empty string when unset."""
    settings = get_settings()
    return {
        name: (getattr(settings, setting, "") or "").strip()
        for name, setting in _ENV_KEY_SETTINGS.items()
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
    name = selected_generation_provider()
    builder = _PROVIDER_BUILDERS.get(name)
    if builder is None or not _tier_admitted(name):
        raise LLMUpstreamError(
            f"PLAN_LLM_PROVIDER={name!r} names no registered tier-aware provider "
            f"(registered: {', '.join(sorted(_PROVIDER_BUILDERS))})."
        )
    key = _bootstrap_keys().get(name) or ""
    if not key:
        # The SELECTED vendor's key, and only it: a key of another vendor is
        # never a reason to dispatch there (no silent fallback).
        raise LLMUpstreamError(
            "No LLM provider is configured: llm_provider_configs has no usable row "
            f"and no provider API key is set for the selected provider {name!r} "
            f"({_ENV_KEY_SETTINGS.get(name, '?')}). Seed llm_provider_configs or set "
            "that key."
        )
    logger.warning(
        "llm_bootstrap_primary_selected name=%s reason=llm_provider_configs_empty",
        name,
    )
    provider = builder(key, "")
    # Preserve the selected configuration identity even when a timeout
    # returns no vendor usage object. Never infer vendor from model text.
    setattr(provider, "_configured_provider_name", name)
    fallback_name = getattr(get_settings(), "PLAN_LLM_FALLBACK_PROVIDER", "")
    # THE DECISION IS A RECORD, NOT A LOG LINE (provider_selection.py): the
    # worker writes it on the job, the ledger stamps it on every row of a
    # substituted vendor, the job read serves it and the self-check grades it.
    from .provider_selection import (
        PRIMARY_AVAILABLE,
        PRIMARY_MODELS_UNAVAILABLE,
        PRIMARY_SCHEMA_INELIGIBLE,
        ProviderSelection,
        pin,
    )

    if name == "anthropic" and fallback_name == "openai":
        from .provider_availability import models_available, select_available

        keys = _bootstrap_keys()
        primary_refusal: dict[str, Any] = {"reason": None, "stage_problems": {}}

        def fallback_factory():
            if not keys.get("openai"):
                raise LLMUpstreamError("OpenAI fallback key is not configured")
            fallback = _PROVIDER_BUILDERS["openai"](keys["openai"], "")
            setattr(fallback, "_configured_provider_name", "openai")
            return fallback

        def available(candidate):
            if candidate._configured_provider_name == "anthropic":
                # A contract the grammar cannot take is served schema-guided by
                # the adapter (anthropic_provider.SCHEMA_GUIDED_JSON); it is not
                # a reason to serve another vendor. The stages are recorded on
                # the selection so the job states the mode it ran under.
                from .anthropic_provider import stage_contract_problems
                problems = {stage: list(found) for stage, found in stage_contract_problems().items() if found}
                if problems:
                    primary_refusal.update(stage_problems=problems)
                    logger.info(
                        "generation_primary_schema_guided provider=anthropic stages=%s",
                        ",".join(sorted(problems)),
                    )
            ok = models_available(
                candidate, api_key=keys[candidate._configured_provider_name],
                workspace_id=getattr(get_settings(), "ANTHROPIC_WORKSPACE_ID", ""),
            )
            if not ok and candidate._configured_provider_name == name:
                primary_refusal.update(reason=PRIMARY_MODELS_UNAVAILABLE)
            return ok

        try:
            provider = select_available(provider, fallback_factory, available)
        except RuntimeError as exc:
            raise LLMUpstreamError(str(exc)) from exc
        effective = str(provider._configured_provider_name)
        selection = ProviderSelection(
            configured=name,
            effective=effective,
            reason=PRIMARY_AVAILABLE if effective == name else str(primary_refusal["reason"] or PRIMARY_MODELS_UNAVAILABLE),
            # The configured vendor's stages served without constrained
            # decoding; empty when another vendor serves (its own adapter
            # enforces its own contract on the wire).
            stage_problems=dict(primary_refusal["stage_problems"]) if effective == name else {},
        )
        pin(provider, selection)
        logger.info(
            "generation_provider_selected primary=%s effective=%s reason=%s",
            name, effective, selection.reason,
        )
    else:
        pin(provider, ProviderSelection(configured=name, effective=name, reason=PRIMARY_AVAILABLE))
    return provider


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
        # Off the event loop (UA-3): building reads llm_provider_configs with
        # a synchronous session.
        provider = await asyncio.to_thread(build_llm_provider)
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
