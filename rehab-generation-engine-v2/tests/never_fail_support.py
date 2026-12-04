"""NEVER-FAIL test support (owner 2026-10-04).

A stopped run used to return no artifact; it now returns either nothing (a wait
for the AI service) or a doctor draft (application/doctor_draft.py) that holds
no authored content. Tests that pinned "nothing is delivered" keep their
security intent through `no_authored_content`: it is True for no artifact and
for a draft whose body is the empty fail-closed shape, and False for any
artifact that carries authored, verified or unverified plan content.
"""

from __future__ import annotations

from typing import Any, Mapping


def is_doctor_draft(artifact: Mapping[str, Any] | None) -> bool:
    # Read by its wire value, so the support works on a build without the funnel
    # (the fail-before run): there the answer is simply False.
    return isinstance(artifact, Mapping) and artifact.get("delivery") == "DOCTOR_DRAFT"


def no_authored_content(artifact: Mapping[str, Any] | None) -> bool:
    if artifact is None:
        return True
    if not is_doctor_draft(artifact):
        return False
    plan = artifact.get("plan") or {}
    return (
        plan.get("phases") == []
        and not plan.get("medication_schedule")
        and not plan.get("safety_alerts")
        and not plan.get("drug_interactions")
        and not artifact.get("statements")
        and not artifact.get("verdicts")
        and not artifact.get("evidence_pack")
        and not artifact.get("media_bindings")
    )


def assert_delivered_as_draft(outcome, *, cause: str, language: str = "en"):
    """The never-fail outcome of an internal stop: a signed doctor draft that the
    runner returns as a plan (never an exception), escalated, never actionable,
    holding no authored content, with the typed cause as its first finding."""
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    CONTEXT_CAPACITY = "GENERATION_DRAFT_CONTEXT_CAPACITY"
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    from app.features.plan_generation.application.review_localization import review_detail

    artifact = outcome.artifact
    assert artifact is not None, (outcome.disposition, outcome.failure)
    assert artifact["delivery"] == "DOCTOR_DRAFT"
    assert artifact["draft"]["cause"] == cause, artifact["draft"]
    assert artifact["disposition"] == outcome.disposition != "PROCEED"
    assert no_authored_content(artifact)
    assert artifact["artifact_signature"] == artifact_signature(artifact)
    if not cause.startswith(CONTEXT_CAPACITY):
        assert artifact["plan"]["abstention_reason"] == review_detail(cause, language)
    generated = to_generation_outcome(outcome, language)
    assert generated.plan.findings[0].code == cause
    assert generated.plan.findings[0].detail
    assert generated.plan.verdict.abstains and generated.plan.phases == []
    assert generated.is_actionable is False and generated.plan.is_actionable is False
    assert generated.escalation_level == "escalated"
    assert {"code": "generation_draft_awaiting_doctor", "count": 1} in generated.escalation_reasons
    return generated


def assert_every_verifier_refusal_withholds(artifact: Mapping[str, Any], invented_id: str) -> None:
    """A run whose verifier refused everything (here: support resting on an id the
    server never retrieved) delivers nothing the doctor can approve unexamined
    (one delivery path, R-W7-1; was: "the d18 remainder holds only SUPPORTED leaves").

    Every plan leaf left is under a doctor gate: the programme length and the
    discharge cap (TIMELINE_UNCONFIRMED; DELIVERED_UNVERIFIED_LEAVES) or a registry
    exercise draft (identity and dose the registry's, keyed by its delivered path,
    EXERCISE_AWAITING_DOCTOR). Approval refuses the plan as delivered: what the
    verifier removed from a phase is the doctor's to write. The invented id is
    nowhere in the artifact."""
    import json

    from app.features.plan_generation.application.approval_use_case import (
        _blank_required_leaves,
        exercise_drafts_awaiting_doctor,
        timeline_awaiting_doctor,
    )
    from app.features.plan_generation.application.pipeline.claim_paths import consequential_plan_leaves
    from app.features.plan_generation.application.pipeline.plan_body import DELIVERED_UNVERIFIED_LEAVES
    from app.features.plan_generation.application.pipeline.plan_metadata import TIMELINE_CLAIM_PATH

    assert invented_id not in json.dumps(artifact, default=str)
    plan = artifact.get("plan") or {}
    result = {**plan, "__meta": {"artifact": artifact}}
    drafts = set((artifact.get("exercise_drafts") or {}).keys())
    left = set(consequential_plan_leaves(plan))
    ungated = {
        leaf for leaf in left - {TIMELINE_CLAIM_PATH, *DELIVERED_UNVERIFIED_LEAVES}
        if not any(leaf == draft or leaf.startswith(draft + ".") for draft in drafts)
    }
    assert not ungated, sorted(ungated)
    if TIMELINE_CLAIM_PATH in left:
        assert timeline_awaiting_doctor(result)
    assert set(exercise_drafts_awaiting_doctor(result)) == drafts
    assert _blank_required_leaves(plan) or drafts or timeline_awaiting_doctor(result), "approvable as delivered"

