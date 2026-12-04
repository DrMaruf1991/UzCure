"""Public, read-only client configuration — the PWA kill switch.

WHY THIS IS SERVER-SIDE AND NOT A STATIC FILE
---------------------------------------------
A kill switch shipped as a static asset can only be changed by deploying the
frontend. On 2026-07-21 the Static Web Apps deployment failed three times over
~55 minutes with an Azure-side content-server fault, while the backend deployed
normally. A control that can be unavailable exactly when it is needed is not a
control. This endpoint lives on the backend so PWA behaviour can change WITHOUT a
frontend deployment.

WHAT THIS ENDPOINT MAY CONTAIN
------------------------------
Non-sensitive client configuration ONLY: booleans, a schema integer, a timestamp,
and opaque version strings. Never secrets, infrastructure detail, environment
names, deployment credentials, database details, model keys, user information,
clinical data, or administrative configuration. A contract test asserts the
serialised payload contains none of those markers.

Deliberately INDEPENDENT of /health — the health contract is unchanged, and L-01
(no build/commit disclosure to anonymous callers) is not reopened: the version
strings here describe the PWA worker/cache generation, not the application build.

FAIL-SAFE CONTRACT WITH THE CLIENT
----------------------------------
The client treats ANY untrusted answer — unreachable, timeout, malformed,
unsupported schema — as "do not newly enable". It never enables a PWA capability
from a response it could not validate, and never tears down an active worker over
a transient failure. Destructive teardown happens ONLY on a schema-valid response
carrying `emergency_kill_switch: true`.

NOTE (2026-08-26): the consumer this described, `frontend/src/js/app/pwa-control.js`,
belonged to the legacy HTML application, which has been deleted. There is currently
NO native client for this endpoint: the React app registers no service worker, and
all four PWA_* settings read `false` in production. The contract below is therefore
unconsumed, not merely undocumented — verify a real caller exists before treating
its behaviour as load-bearing. The native PWA assets that survived the deletion are
the manifest route and icon set in apps/web.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import settings
from app.core.rate_limit import limiter
from app.services.chat_attachments import MAX_BYTES, TYPES

router = APIRouter()

# Bumped ONLY on a breaking shape change, so an older client can refuse a payload
# it does not understand rather than misinterpret it.
SCHEMA_VERSION = 1

# How long a client may reuse this document, including as a last-known-valid
# fallback. Short so an emergency shutdown propagates quickly.
CACHE_TTL_SECONDS = 60

_TRUE = {"1", "true", "yes", "on", "enabled"}
_FALSE = {"0", "false", "no", "off", "disabled"}


def _flag(name: str, *, default: bool) -> bool:
    """Parse a boolean setting. ANY unrecognised value falls back to `default`.

    Deliberate: a typo ("flase", "", "  ") must not silently change how a
    clinical client behaves. Only an explicit, recognised value counts.
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    v = raw.strip().lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    return default


def _opt_str(name: str) -> Optional[str]:
    raw = os.environ.get(name)
    if raw is None:
        return None
    return raw.strip() or None


def _percent(name: str, *, default: int = 0) -> int:
    """Parse a 0-100 rollout percentage. ANY unusable value falls back to 0.

    Fails CLOSED, unlike the boolean flags which fall back to their documented
    default. A typo in a rollout percentage must never widen exposure: "8O"
    (letter O) becoming 80% of devices is a far worse outcome than it becoming
    nobody, and the operator will notice 0% immediately.
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        v = int(raw.strip())
    except (TypeError, ValueError):
        return 0
    return max(0, min(100, v))


def _ver(name: str, fallback: str) -> str:
    return (os.environ.get(name) or "").strip() or fallback


class PwaConfig(BaseModel):
    """Validated PWA section. Every field is non-sensitive by construction."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    service_worker_registration_enabled: bool
    offline_cache_enabled: bool
    install_prompt_enabled: bool
    emergency_kill_switch: bool
    # Fraction of devices allowed to register, 0-100. The SERVER does not choose
    # WHICH devices: this endpoint is unauthenticated and cached for 60s, so
    # per-user targeting would both break caching and disclose cohort membership
    # to anyone who asks. The client buckets itself on a locally generated,
    # non-identifying install id, so a device's answer is stable and nothing
    # about the user leaves the browser.
    #
    # Defaults to 0 - nobody - so shipping this changes no behaviour. A rollout
    # is an explicit operator act.
    rollout_percent: int = Field(default=0, ge=0, le=100)
    # Clients older than this should stop registering. None = no minimum.
    minimum_client_version: Optional[str] = None
    # Opaque generation markers for the worker and its cache namespace. NOT the
    # application build/commit — see the L-01 note above.
    service_worker_version: str
    cache_schema_version: str


class ChatAttachmentsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    max_bytes: dict[str, int]
    allowed_extensions: list[str]


class ClientConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(..., ge=1)
    generated_at: str
    cache_ttl_seconds: int = Field(..., ge=1)
    pwa: PwaConfig
    chat_attachments: ChatAttachmentsConfig
    workspace_system_admin_access_enabled: bool = False


def build_client_config() -> ClientConfig:
    """Assemble the document from validated backend configuration.

    Values come from application settings (environment); no production values are
    hardcoded in the handler. Pure — no I/O — so it is unit-testable.
    """
    kill = _flag("PWA_KILL_SWITCH", default=False)
    common = {
        "rollout_percent": _percent("PWA_ROLLOUT_PERCENT", default=0),
        "minimum_client_version": _opt_str("PWA_MINIMUM_CLIENT_VERSION"),
        "service_worker_version": _ver("PWA_SERVICE_WORKER_VERSION", "v1"),
        "cache_schema_version": _ver("PWA_CACHE_SCHEMA_VERSION", "1"),
    }

    if kill:
        # One lever: an operator triggering an emergency shutdown should not have
        # to reason about which sub-flag matters.
        pwa = PwaConfig(
            enabled=False,
            service_worker_registration_enabled=False,
            offline_cache_enabled=False,
            install_prompt_enabled=False,
            emergency_kill_switch=True,
            **{**common, "rollout_percent": 0},
        )
    else:
        pwa = PwaConfig(
            enabled=_flag("PWA_ENABLED", default=True),
            service_worker_registration_enabled=_flag(
                "PWA_SERVICE_WORKER_REGISTRATION_ENABLED", default=True
            ),
            offline_cache_enabled=_flag("PWA_OFFLINE_CACHE_ENABLED", default=True),
            install_prompt_enabled=_flag("PWA_INSTALL_PROMPT_ENABLED", default=True),
            emergency_kill_switch=False,
            **common,
        )

    return ClientConfig(
        schema_version=SCHEMA_VERSION,
        generated_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        cache_ttl_seconds=CACHE_TTL_SECONDS,
        pwa=pwa,
        chat_attachments=ChatAttachmentsConfig(
            enabled=bool(settings.CHAT_ATTACHMENTS_ENABLED),
            max_bytes=dict(MAX_BYTES),
            allowed_extensions=sorted(TYPES),
        ),
    )


@router.get("/client-config", response_model=ClientConfig)
@limiter.limit("60/minute")
def get_client_config(request: Request, response: Response) -> ClientConfig:
    # `request` is required by the rate limiter's key function.
    #
    # PRIVATE, not public. The response is origin-dependent: CORS adds
    # `Access-Control-Allow-Origin` only for an allowed Origin, and Starlette adds
    # `Vary: Origin` in that same branch — so a request from a disallowed origin,
    # or one with no Origin header at all, comes back WITHOUT `Vary`. Marked
    # `public`, a shared cache (corporate proxy, ISP cache) could store that
    # no-ACAO variant keyed by URL alone and later serve it to a browser on
    # uzcure.com. That fetch fails CORS, the client resolves UNTRUSTED, and under
    # the fail-safe contract it then registers no service worker and suppresses
    # the install prompt — silently, with no error surfaced to anyone.
    #
    # `private` keeps the per-browser caching that actually prevents tab/reload
    # stampede, while excluding shared caches. The TTL is unchanged, so an
    # emergency shutdown still propagates within a minute.
    response.headers["Cache-Control"] = f"private, max-age={CACHE_TTL_SECONDS}"
    from app.core.workspace_access import staging_system_admin_access_enabled

    config = build_client_config()
    config.workspace_system_admin_access_enabled = staging_system_admin_access_enabled(request.url.hostname)
    return config
