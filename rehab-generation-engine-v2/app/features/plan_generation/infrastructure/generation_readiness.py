"""Non-paid configuration readiness; never a certificate of clinical capability.

The host supplies its measured DB/queue and local dispatcher observations. Unknown
observations remain unknown; constructing a provider or paying for a test prompt is
not part of this check. Host liveness must remain independent of this result.
"""

from __future__ import annotations

REQUIRED = ("database", "provider_credentials", "clinical_policy", "dispatcher", "queue")
UNVERIFIED = (
    "provider_reachability",
    "external_evidence_reachability",
    "clinical_output",
    "four_language_equivalence",
)


def readiness_from_checks(checks):
    required = {
        name: checks.get(name) if type(checks.get(name)) is bool else None for name in REQUIRED
    }
    blocked = any(value is False for value in required.values())
    configured = all(value is True for value in required.values())
    return {
        "status": "BLOCKED" if blocked else "CONFIGURATION_READY" if configured else "UNKNOWN",
        "generation_admission_ready": configured,
        "end_to_end_generation_verified": False,
        "scope": "this_process_configuration",
        "checks": required,
        "unverified": list(UNVERIFIED),
    }


def _provider_configured():
    from app.core.config import get_settings
    from .llm_factory import get_provider_rows_status

    settings = get_settings()
    if getattr(settings, "LLM_FIXTURE_MODE", False):
        return False  # A fixture does not establish clinical provider readiness.
    from .llm_factory import _bootstrap_keys, selected_generation_provider

    # The SELECTED vendor's env key (PLAN_LLM_PROVIDER), as the factory's
    # empty-table bootstrap reads it; another vendor's key configures nothing.
    env_key_present = bool(_bootstrap_keys().get(selected_generation_provider()))
    rows = (
        get_provider_rows_status()
    )  # Reads configuration/preflight receipts, never runs preflight.
    if any("error" in row for row in rows):
        return None
    if not rows:
        return env_key_present  # Same empty-table environment bootstrap as the factory.
    return any(
        row.get("admitted_to_chain") and (row.get("key_source") == "row" or env_key_present)
        for row in rows
    )


def _policy_conditions():
    from .configured_policy import generation_provider, require_generation_policy
    from app.features.plan_generation.application.pipeline.assessment import DISPATCHED_FIELDS
    from app.features.plan_generation.policy.engine import provider_dispatch_permitted

    bundle = require_generation_policy()

    def permitted(fields):
        return provider_dispatch_permitted(
            bundle,
            provider=generation_provider(),
            classifications=[
                {"field": name, "classification": bundle.classification_of(name)} for name in fields
            ],
        )[0]

    return permitted(DISPATCHED_FIELDS), permitted(("master_revision", "source", "translations"))


def generation_configuration_readiness(*, db_available, worker_running=None, queue_responding=None):
    try:
        clinical_policy, refresh_policy = _policy_conditions()
    except (ValueError, RuntimeError, TypeError, KeyError):
        clinical_policy, refresh_policy = False, False
    try:
        configured = _provider_configured() if db_available else None
    except Exception:
        configured = None  # No exception text, key, endpoint or payload in health data.
    result = readiness_from_checks(
        dict(
            database=db_available,
            provider_credentials=configured,
            clinical_policy=clinical_policy,
            dispatcher=worker_running,
            queue=queue_responding,
        )
    )
    result["edited_master_refresh_policy_permitted"] = refresh_policy
    # ROOT V1: reviewed library videos that no plan can bind are an operator
    # readiness state, measured here, never a silent per-plan refusal. It does
    # not change `status`: an unavailable internal video never blocks generation.
    result["library_media"] = _library_media() if db_available else None
    return result


def _library_media():
    try:
        from sqlalchemy import text

        from app.db.database import SessionLocal
        from .library_media import library_media_readiness

        with SessionLocal() as db:
            try:
                if db.get_bind().dialect.name == "postgresql":
                    db.execute(text("SET TRANSACTION READ ONLY"))
                    db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
                # Objects are measured by the operator command under a bound catalogue
                # principal (ROOT V5); this payload never binds a tenant, so it reports the
                # identity-free half and UNMEASURED objects, never a false count.
                return library_media_readiness(db, principal=None)
            finally:
                db.rollback()
    except Exception:  # noqa: BLE001 - health data never carries exception text
        return {"state": "UNKNOWN"}
