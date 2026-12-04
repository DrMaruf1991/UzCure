"""Refuse a destructive maintenance script against production by default.

`app/core/guards.py` holds AUTH guards (`require_verified_phone`,
`enforce_patient_profile_complete`) — nothing that asks "which deployment am I
about to delete from". Audited 2026-08-31: purge_patients,
cleanup_duplicate_current_plans, cleanup_incomplete_journal_feed and
cleanup_legacy_notification_spam contain ZERO references to ENVIRONMENT.

They are not unguarded — each defaults to a dry run inside one transaction and
only commits on `--apply`. What is missing is a TARGET check: nothing stops
`--apply` from committing against the production clinical database, and the
same workstation IPs that hold standing firewall rules can reach it directly.

A dry run is always permitted anywhere. Only the committing path is gated, and
only in production, so day-to-day maintenance on other deployments is unchanged.
"""

from __future__ import annotations

import os

PRODUCTION_OVERRIDE_FLAG = "--yes-i-am-purging-production"


class ProductionDestructiveOperationRefused(RuntimeError):
    """Raised when a committing run targets production without explicit intent."""


def current_environment() -> str:
    """The deployment class this process declares (S1), lowercased.

    Read from DEPLOYMENT_CLASS, never the ENVIRONMENT label. A process that declares
    no class is answered as "production": a destructive script that cannot say what
    it is aimed at is refused, the strictest reading (fail closed)."""
    from app.core.deployment_class import deployment_class

    return deployment_class() or "production"


def guard_destructive_apply(
    *,
    apply: bool,
    script_name: str,
    override: bool = False,
) -> None:
    """Refuse a committing destructive run against production.

    ``apply=False`` (a dry run) is always allowed: it rolls back, and its row
    counts are exactly what a later ``--apply`` would remove.
    """

    if not apply:
        return
    if override:
        return
    environment = current_environment()
    resolved_url = _effective_database_url()
    if not resolved_url and environment != "production":
        # Fail CLOSED on an unresolvable target (adversarial review):
        # "which deployment am I about to delete from" is a question about
        # the database; with no answer, refusing is the only safe reply.
        raise ProductionDestructiveOperationRefused(
            f"{script_name}: cannot determine the target database "
            "(DATABASE_URL unset and settings unavailable) — refusing to "
            "COMMIT a destructive change against an unknown target."
        )
    target_is_production = environment == "production" or targets_production_database()
    if not target_is_production:
        return
    raise ProductionDestructiveOperationRefused(
        f"{script_name}: refusing to COMMIT a destructive change against "
        f"a production target (DEPLOYMENT_CLASS={environment!r}, "
        f"db_host_production={targets_production_database()}). Re-run without "
        f"--apply to see exactly which rows would be removed, or pass "
        f"{PRODUCTION_OVERRIDE_FLAG} if this deletion of production clinical "
        f"data is genuinely intended."
    )


# The host that holds production clinical data. The guard keys on the TARGET,
# not only on ENVIRONMENT, because the staging deployment slot runs with
# ENVIRONMENT=staging while sharing the production DATABASE_URL — proven live
# on 2026-09-01: a "safe on staging" destructive script was
# production-destructive. Which deployment am I about to delete from is a
# question about the database, not about the process's self-image.
PRODUCTION_DB_HOST_MARKERS = ("myrehab-pg.postgres.database.azure.com",)


def _effective_database_url() -> str:
    """The target DSN: explicit env var first (scripts pass it), settings as
    the in-process fallback, empty when neither resolves."""
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        try:
            from app.core.config import get_settings

            url = str(getattr(get_settings(), "DATABASE_URL", "") or "")
        except Exception:
            url = ""
    return url


def targets_production_database() -> bool:
    """Does the effective DATABASE_URL point at the production database host?"""
    return any(marker in _effective_database_url() for marker in PRODUCTION_DB_HOST_MARKERS)
