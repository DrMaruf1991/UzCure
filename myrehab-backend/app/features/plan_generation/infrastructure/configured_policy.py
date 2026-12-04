"""Load the clinical policy through one approval boundary for API and worker."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone

from app.features.plan_generation.policy.bundle import (
    PolicyBundleError,
    VersionedPolicyBundle,
    bundle_from_payload,
    verify_bundle_integrity,
)


def load_configured_policy() -> VersionedPolicyBundle:
    from app.features.plan_generation.settings import get_plan_v2_settings

    settings = get_plan_v2_settings()
    payload = getattr(settings, "PLAN_V3_POLICY_BUNDLE", None)
    if not payload:
        raise RuntimeError(
            "PLAN_V3_POLICY_BUNDLE is not set; there is no clinician-approved default "
            "and no plan can be generated without one"
        )
    bundle = bundle_from_payload(json.loads(payload) if isinstance(payload, str) else payload)
    # Only isolated development/test runs may evaluate an unsigned fixture.
    if os.environ.get("ENVIRONMENT", "production").lower() in {
        "test",
        "testing",
        "development",
        "local",
    }:
        return bundle
    approved_hash = getattr(settings, "PLAN_V3_APPROVED_POLICY_HASH", "").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", approved_hash):
        raise PolicyBundleError("Clinical policy approval hash is missing or invalid")
    verify_bundle_integrity(bundle, approved_hash)
    metadata = f"{bundle.policy_version} {bundle.approved_by}".lower()
    if any(
        marker in metadata
        for marker in (
            "draft",
            "pending",
            "not for production",
            "not a clinician",
            "fixture",
        )
    ):
        raise PolicyBundleError("Clinical policy metadata declares an unapproved bundle")
    if bundle.effective_date > datetime.now(timezone.utc).date():
        raise PolicyBundleError("Approved clinical policy is not yet effective")
    return bundle


def require_generation_policy() -> None:
    """Every generation is graded against the signed bundle (D1); none runs without it."""
    load_configured_policy()


def generation_policy_condition() -> dict:
    try:
        bundle = load_configured_policy()
    except (ValueError, RuntimeError, TypeError, KeyError):
        return {"ok": False, "status": "approval_required"}
    return {
        "ok": True,
        "status": "configured",
        "policy_version": bundle.policy_version,
        "policy_hash": bundle.policy_hash(),
    }
