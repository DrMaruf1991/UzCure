"""
Feature Flags Service — Check if features are enabled.
"""

import json
import os
import random
import logging
from dataclasses import dataclass
from typing import Optional
from sqlalchemy.orm import Session

from app.models.feature_flag import FeatureFlag

logger = logging.getLogger(__name__)

# In-memory cache (refreshed every 60s by background scheduler)
import threading

_flag_cache: dict = {}
_flag_lock = threading.Lock()  # P3-05 FIX: thread-safe cache access


@dataclass(frozen=True)
class _FlagSnapshot:
    """Cache values must survive their loading session's rollback and close."""

    name: str
    enabled: bool
    rollout_percentage: float
    allowed_clinics: Optional[str]
    allowed_users: Optional[str]

    @classmethod
    def from_row(cls, flag: FeatureFlag) -> "_FlagSnapshot":
        return cls(
            flag.name,
            flag.enabled,
            flag.rollout_percentage,
            flag.allowed_clinics,
            flag.allowed_users,
        )


# D-7: env-var override so ops can force validator_v2 on/off across the whole
# fleet without a DB migration. Takes precedence over DB flag. Used during
# rollout ramp and emergency rollback.
# Values: "1"/"true"/"on" → force ON, "0"/"false"/"off" → force OFF, unset → DB.
_ENV_OVERRIDES: dict = {}


def _read_env_override(flag_name: str) -> Optional[bool]:
    env_key = f"FEATURE_FLAG_{flag_name.upper()}"
    if env_key in _ENV_OVERRIDES:
        return _ENV_OVERRIDES[env_key]
    raw = os.environ.get(env_key)
    if raw is None:
        return None
    value = raw.strip().lower()
    if value in {"1", "true", "on", "yes"}:
        return True
    if value in {"0", "false", "off", "no"}:
        return False
    return None


def refresh_flag_cache(db: Session):
    """Refresh in-memory cache from DB."""
    global _flag_cache
    flags = db.query(FeatureFlag).all()
    _new = {f.name: _FlagSnapshot.from_row(f) for f in flags}
    with _flag_lock:  # P3-05 FIX
        _flag_cache = _new
    logger.debug(f"[FeatureFlags] Refreshed cache: {len(_flag_cache)} flags")


def is_enabled(
    flag_name: str,
    user_id: Optional[int] = None,
    clinic_id: Optional[int] = None,
    db: Optional[Session] = None,
) -> bool:
    """
    Check if a feature flag is enabled for the given context.

    Logic:
    1. Flag must exist and be enabled
    2. If rollout_percentage < 100, use deterministic hash for consistency
    3. If allowed_clinics set, only those clinics get the feature
    4. If allowed_users set, only those users get the feature
    """
    # D-7: env override wins over DB. Covers rollout ramps and emergency kill.
    override = _read_env_override(flag_name)
    if override is not None:
        return override

    with _flag_lock:  # P3-05 FIX
        flag = _flag_cache.get(flag_name)

    # If not in cache, try DB
    if flag is None and db:
        flag = db.query(FeatureFlag).filter(FeatureFlag.name == flag_name).first()
        if flag:
            flag = _FlagSnapshot.from_row(flag)
            # This session may see its own uncommitted writes. Use that value
            # for this caller only; admin/seed refreshes after commit publish
            # the shared snapshot. A request must not publish a rolled-back
            # configuration change to unrelated requests.

    if flag is None:
        # A safety/isolation flag that is entirely absent (never seeded) resolves
        # to disabled — i.e. the isolation control is silently inert. Surface it
        # once per flag so an operator can see the capability is not enforced.
        if (
            db is not None
            and flag_name in _SAFETY_FLAGS
            and flag_name not in _warned_missing_safety
        ):
            _warned_missing_safety.add(flag_name)
            logger.warning(
                "[FeatureFlags] SAFETY flag %r is not present in the DB — treating "
                "as DISABLED. The corresponding isolation/audit control is NOT "
                "enforced until this flag is seeded.",
                flag_name,
            )
        return False

    if not flag.enabled:
        return False

    # Check clinic whitelist. A malformed whitelist previously fell through to
    # "unrestricted" (fail-OPEN) — a flag scoped to specific clinics silently
    # went global. The presence of a whitelist expresses intent to restrict, so
    # an unparseable one must fail CLOSED (deny) and be logged.
    if flag.allowed_clinics:
        try:
            allowed = json.loads(flag.allowed_clinics)
            if clinic_id and clinic_id not in allowed:
                return False
        except (json.JSONDecodeError, TypeError) as _wl_err:
            logger.warning(
                "[FeatureFlags] flag %r has malformed allowed_clinics JSON (%s); "
                "denying to fail closed.",
                getattr(flag, "name", "?"),
                _wl_err,
            )
            return False

    # Check user whitelist (same fail-closed rule as the clinic whitelist).
    if flag.allowed_users:
        try:
            allowed = json.loads(flag.allowed_users)
            if user_id and user_id not in allowed:
                return False
        except (json.JSONDecodeError, TypeError) as _wl_err:
            logger.warning(
                "[FeatureFlags] flag %r has malformed allowed_users JSON (%s); "
                "denying to fail closed.",
                getattr(flag, "name", "?"),
                _wl_err,
            )
            return False

    # Canary rollout: deterministic percentage based on a STABLE key so the same
    # subject always gets the same result. A safety/isolation flag must NEVER flip
    # per call: rls_tenant_isolation is checked with clinic_id and no user_id, so
    # falling back to random() here would toggle tenant isolation on/off per
    # transaction for the same clinic. Bucket by user_id when present, else by
    # clinic_id; only truly context-free checks fall back to random.
    if flag.rollout_percentage < 100.0:
        subject = None
        if user_id:
            subject = f"user:{user_id}"
        elif clinic_id:
            subject = f"clinic:{clinic_id}"
        if subject is not None:
            # Deterministic, stable across calls and processes (md5, not the
            # salted built-in hash() which varies per interpreter run).
            import hashlib

            digest = hashlib.md5(f"{flag_name}:{subject}".encode("utf-8")).hexdigest()
            bucket = int(digest, 16) % 100
            return bucket < flag.rollout_percentage
        # No stable subject — random (unchanged; used only by context-free checks).
        return random.random() * 100 < flag.rollout_percentage

    return True


# Safety/isolation flags whose absence means a security control is silently
# inert. is_enabled() logs (once) when one of these is looked up but unseeded.
_SAFETY_FLAGS = {
    "rls_tenant_isolation",
    "audit_hash_chain",
    "enforce_clinic_membership",
}
_warned_missing_safety: set[str] = set()


# Default flags to seed on first run
DEFAULT_FLAGS = [
    {
        "name": "multi_llm_failover",
        "description": "Enable multi-LLM failover (Claude → OpenAI → Gemini)",
        "enabled": True,
        "rollout_percentage": 100.0,
    },
    {
        "name": "token_cost_tracking",
        "description": "Track token costs per API call",
        "enabled": True,
        "rollout_percentage": 100.0,
    },
    {
        "name": "circuit_breaker",
        "description": "Enable per-provider circuit breakers",
        "enabled": True,
        "rollout_percentage": 100.0,
    },
    {
        "name": "enhanced_audit_trail",
        "description": "SaMD-grade audit trail for plan generation",
        "enabled": False,
        "rollout_percentage": 0.0,
    },
    {
        "name": "zero_hallucination_validation",
        "description": "Validate every LLM claim against evidence",
        "enabled": False,
        "rollout_percentage": 0.0,
    },
    {
        "name": "validator_v2",
        "description": "Shadow-run merged plan validator v2 for parity testing",
        "enabled": True,
        "rollout_percentage": 100.0,
    },
    {
        "name": "offline_mode",
        "description": "Enable offline-first architecture",
        "enabled": False,
        "rollout_percentage": 0.0,
    },
    {
        "name": "fhir_endpoints",
        "description": "Enable FHIR R4 interoperability endpoints",
        "enabled": False,
        "rollout_percentage": 0.0,
    },
    # Isolation/audit controls: fully built + migrated, but previously unseeded,
    # so on a fresh DB they defaulted OFF silently (RLS not enforced, audit chain
    # a no-op, clinic-membership unchecked). Seed them ON so the safety posture is
    # the secure default; an operator who explicitly created a disabled row keeps
    # it (seed only inserts when absent).
    {
        "name": "rls_tenant_isolation",
        "description": "Enforce PostgreSQL row-level security for cross-clinic tenant isolation",
        "enabled": True,
        "rollout_percentage": 100.0,
    },
    {
        "name": "audit_hash_chain",
        "description": "Tamper-evident hash-chained audit trail worker",
        "enabled": True,
        "rollout_percentage": 100.0,
    },
    {
        "name": "enforce_clinic_membership",
        "description": "Enforce clinic membership on X-Clinic-Slug resolution",
        "enabled": True,
        "rollout_percentage": 100.0,
    },
]


def seed_default_flags(db: Session):
    """Create default feature flags if they don't exist."""
    for flag_data in DEFAULT_FLAGS:
        existing = db.query(FeatureFlag).filter(FeatureFlag.name == flag_data["name"]).first()
        if not existing:
            db.add(FeatureFlag(**flag_data))
            logger.info(
                f"[FeatureFlags] Seeded: {flag_data['name']} (enabled={flag_data['enabled']})"
            )
    db.commit()
    refresh_flag_cache(db)
