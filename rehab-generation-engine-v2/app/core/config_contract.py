"""Configuration contract: the running process states its own configuration
condition so a deploy can assert on it (audit G, 2026-09-03).

Three things live here and nowhere else:

* the list of SECRET-typed settings (used by the boot guard in config.py and by
  the attestation, so the two can never disagree about what a secret is);
* the config fingerprint: a hash over every non-secret setting's value plus,
  for each secret, only its NAME and whether it is present. Two processes with
  the same fingerprint run the same configuration; a changed app setting or a
  re-resolved Key Vault secret changes the number the deploy gate compares.
  No secret value or secret-derived digest ever enters the hash input;
* the attestation block /health publishes under the probe secret.
"""

from __future__ import annotations

import hashlib
import logging
import os
from typing import Any

SECRET_FIELDS: tuple[str, ...] = (
    "SECRET_KEY",
    "CSRF_SECRET",
    "CRON_SECRET",
    "ENCRYPTION_KEY_V1",
    "ENCRYPTION_KEY_V2",
    "BLIND_INDEX_KEY_V1",
    "MYREHAB_SIGNING_KEY_V1",
    "MYREHAB_SIGNING_KEY_V2",
    "DATABASE_URL",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_GEMINI_API_KEY",
    "NCBI_API_KEY",
    "ESKIZ_PASSWORD",
    "TEXTUP_PASSWORD",
    "REDIS_PASSWORD",
    "ZOOM_VIDEO_SDK_SECRET",
    "SEED_GP_WORKSPACE_DEMO_PASSWORD",
    "SEED_TEST_USER_PASSWORD",
)

# App Service leaves this literal in the variable when a Key Vault reference
# cannot be resolved (missing access policy, wrong URI, rotated secret). Nothing
# in the process guarded for it, so a JWT could be signed with the reference
# string and the cron routes gated by it (audit G, D8).
KEYVAULT_REFERENCE_PREFIX = "@Microsoft.KeyVault"

# Suppress transport-internal request chatter; application events remain active.
EXPORTER_LOGGERS: tuple[str, ...] = (
    "httpx",
    "urllib3.connectionpool",
)


def unresolved_keyvault_references(values: dict[str, Any]) -> list[str]:
    """Names of secret-typed settings whose value is an unresolved reference."""
    out = []
    for name in SECRET_FIELDS:
        v = values.get(name)
        if isinstance(v, str) and v.strip().startswith(KEYVAULT_REFERENCE_PREFIX):
            out.append(name)
    return out


def config_fingerprint(values: dict[str, Any]) -> str:
    """sha256 over sorted ``name=value`` for non-secrets and ``name=present|absent``
    for secrets. Deterministic, value-free for secrets."""
    parts = []
    secret = set(SECRET_FIELDS)
    for name in sorted(values):
        v = values[name]
        if name in secret:
            parts.append(f"{name}={'present' if v else 'absent'}")
        else:
            parts.append(f"{name}={v!r}")
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def slot_name() -> str:
    """Explicit deployment class, never inferred from a cloud platform."""
    from app.core.deployment_class import deployment_class
    return deployment_class() or "undeclared"


def service_name_for_slot(base: str = "myrehab-api") -> str:
    """Telemetry role name: the slot is part of the identity, so staging
    evidence can never interleave with production evidence (audit G, D9)."""
    slot = slot_name()
    return base if slot == "production" else f"{base}-{slot}"


def mute_exporter_loggers() -> None:
    for name in EXPORTER_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def exporter_loggers_muted() -> bool:
    return all(
        logging.getLogger(n).getEffectiveLevel() >= logging.WARNING for n in EXPORTER_LOGGERS
    )


def attestation(settings: Any, *, alembic_head: str | None) -> dict[str, Any]:
    """The probed /health block. Best-effort everywhere: a missing subsystem is
    reported as such, never raised."""
    values = {k: getattr(settings, k, None) for k in type(settings).model_fields}
    block: dict[str, Any] = {
        "schema_version": 1,
        "fingerprint": config_fingerprint(values),
        "environment": getattr(settings, "ENVIRONMENT", None),
        "deployment_class": getattr(settings, "DEPLOYMENT_CLASS", None) or None,
        "slot": slot_name(),
        "instance_id": (os.environ.get("UZCURE_INSTANCE_ID") or "")[:12] or None,
        "alembic_head": alembic_head,
        "unresolved_keyvault_references": unresolved_keyvault_references(values),
        "secrets": [
            {"name": n, "present": bool(values.get(n))} for n in SECRET_FIELDS if n in values
        ],
        "exporter_loggers_muted": exporter_loggers_muted(),
        "telemetry_service_name": service_name_for_slot(),
    }
    try:
        from app.features.plan_generation.infrastructure.llm_factory import (
            active_primary_model,
            active_provider_contract,
            get_provider_rows_status,
            selected_generation_provider,
        )
        from app.features.plan_generation.settings import get_plan_v2_settings

        rows = get_provider_rows_status()
        try:
            primary = active_primary_model()
        except Exception as e:  # noqa: BLE001
            primary = f"unavailable: {str(e)[:80]}"
        # The routes and prices of the adapter that SERVES (PLAN_LLM_PROVIDER
        # selects it), never a fixed vendor's table.
        try:
            contract = active_provider_contract()
        except Exception as e:  # noqa: BLE001
            contract = {"error": str(e)[:120], "routing_models": {}, "pricing_covers": {}}
        block["providers"] = {
            "rows": rows,
            "selected_provider": selected_generation_provider(),
            "serving_provider": contract.get("provider"),
            "active_primary_model": primary,
            "plan_v2_model_setting": get_plan_v2_settings().PLAN_V2_MODEL,
            "routing_models": contract.get("routing_models", {}),
            "stage_models": contract.get("stage_models", {}),
            "pricing_covers": contract.get("pricing_covers", {}),
        }
    except Exception as e:  # noqa: BLE001 — health must never raise
        block["providers"] = {"error": str(e)[:160]}
    try:
        # SILENT-1: whether registry meaning search runs over current vectors,
        # as this process last observed it (registry_embedding_maintenance).
        from app.features.plan_generation.infrastructure.registry_embedding_maintenance import (
            registry_retrieval_condition,
        )

        block["registry_retrieval"] = registry_retrieval_condition()
    except Exception as e:  # noqa: BLE001 — health must never raise
        block["registry_retrieval"] = {"state": "unknown", "error": type(e).__name__}
    return block
