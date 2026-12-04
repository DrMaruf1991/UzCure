"""Load the clinical policy through one approval boundary for API and worker."""

from __future__ import annotations

import json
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
    # Only a declared local or test process may evaluate an unsigned or draft
    # bundle (decision CF-1, S1/ENV-1). Staging is a real deployment: it ran
    # the unsigned 2026-10-03 draft (hash 9a6f509c) for days because this
    # check read the ENVIRONMENT label, which staging set to development.
    if unsigned_policy_permitted():
        return bundle
    approved_hash = getattr(settings, "PLAN_V3_APPROVED_POLICY_HASH", "").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", approved_hash):
        raise PolicyBundleError("Clinical policy approval hash is missing or invalid")
    verify_bundle_integrity(bundle, approved_hash)
    problems = approval_problems(bundle)
    if problems:
        raise PolicyBundleError(problems[0])
    return bundle


UNAPPROVED_METADATA_MARKERS = ("draft", "pending", "not for production", "not a clinician", "fixture")


def approval_problems(bundle: VersionedPolicyBundle, *, today=None) -> list[str]:
    """Why a signed deployment must not run this bundle, beyond its hash ([] = none).

    The one list the loader enforces and scripts/policy_bundle_hash.py --check
    reports before an owner signs, so a candidate is never approved and then
    refused at boot.
    """
    from app.features.plan_generation.policy.execution_contract import ExecutionContract

    problems: list[str] = []
    metadata = f"{bundle.policy_version} {bundle.approved_by}".lower()
    if any(marker in metadata for marker in UNAPPROVED_METADATA_MARKERS):
        problems.append("Clinical policy metadata declares an unapproved bundle")
    if bundle.effective_date > (today or datetime.now(timezone.utc).date()):
        problems.append("Approved clinical policy is not yet effective")
    try:
        ExecutionContract.from_bundle(bundle)
    except PolicyBundleError as exc:
        problems.append(f"Clinical policy execution contract is invalid: {exc}")
    return problems


def unsigned_policy_permitted() -> bool:
    """True only for a declared local or test process (CF-1, S1/ENV-1)."""
    from app.core.deployment_class import real_deployment

    return not real_deployment()


def generation_provider() -> str:
    """The vendor every generation dispatches to: PLAN_LLM_PROVIDER.

    It was the constant "openai" while the factory could only build OpenAI. With
    a selectable vendor the privacy gate must name the vendor that RECEIVES the
    case; a constant would grade an Anthropic dispatch against OpenAI's policy."""
    from app.features.plan_generation.infrastructure.llm_factory import (
        build_llm_provider, selected_generation_provider,
    )

    from app.core.config import get_settings
    if getattr(get_settings(), "PLAN_LLM_FALLBACK_PROVIDER", ""):
        return getattr(build_llm_provider(), "_configured_provider_name", None) or selected_generation_provider()
    return selected_generation_provider()


class ProviderDispatchNotPermitted(PolicyBundleError):
    """The signed bundle does not permit the case's fields to go to the provider."""


_ALERTED: set[tuple[str, str]] = set()


def require_generation_policy() -> VersionedPolicyBundle:
    """Every generation is graded against the signed bundle (D1); none runs without it.

    NEVER-FAIL e11: a bundle that does not permit dispatching the case to the
    configured provider is a configuration gap, not the patient's. It used to
    surface inside the run as a privacy BLOCK after the job was claimed; it now
    holds the claim here, so every job waits `queued` until the bundle is
    fixed, and the operator is alerted once per process. The pipeline's own
    check before the first byte leaves is unchanged (second line of defence).

    Returns the bundle it checked, so a caller that goes on to run under it
    does not load it again (HX F-G14).
    """
    bundle = load_configured_policy()
    from app.features.plan_generation.application.pipeline.assessment import DISPATCHED_FIELDS
    from app.features.plan_generation.policy import engine as policy_engine

    provider = generation_provider()
    permitted, _ = policy_engine.provider_dispatch_permitted(
        bundle,
        provider=provider,
        classifications=[
            {"field": name, "classification": bundle.classification_of(name)}
            for name in DISPATCHED_FIELDS
        ],
    )
    if not permitted:
        if (bundle.policy_hash(), provider) not in _ALERTED:
            _ALERTED.add((bundle.policy_hash(), provider))
            from app.features.plan_generation.application.operator_alert import operator_alert

            operator_alert(
                "PROVIDER_DISPATCH_NOT_PERMITTED",
                provider=provider,
                policy_version=str(bundle.policy_version)[:80].replace(" ", "_"),
            )
        raise ProviderDispatchNotPermitted(
            "The approved clinical policy does not permit dispatch to the configured provider"
        )
    return bundle


def admitted_policy_identity() -> dict[str, str]:
    """The bundle a new job is admitted under, recorded on the job (CF-1).

    Raises as require_generation_policy does when no bundle may govern.
    """
    bundle = require_generation_policy()
    return {"policy_version": bundle.policy_version, "policy_hash": bundle.policy_hash()}


def generation_policy_condition() -> dict:
    try:
        bundle = require_generation_policy()
    except (ValueError, RuntimeError, TypeError, KeyError):
        return {"ok": False, "status": "approval_required"}
    return {
        "ok": True,
        "status": "configured",
        "policy_version": bundle.policy_version,
        "policy_hash": bundle.policy_hash(),
    }
