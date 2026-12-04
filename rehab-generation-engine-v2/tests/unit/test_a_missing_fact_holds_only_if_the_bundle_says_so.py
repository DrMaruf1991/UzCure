"""CLINICAL REVIEW REQUIRED is for acute instability, not for missing paperwork.

Measured on staging: of six held generations, FIVE were held for the operated
side, the weight-bearing status or a movement restriction, and exactly ONE was
a genuine acute case (fever 38.9, chest pain at rest, unexplained loss of
consciousness). A review signal that fires mostly on paperwork is a signal
doctors learn to skip, which is how a rare real alert stops being read.

Two things had to change for the bundle to be able to say so:

  * `blocking_missing_facts` in the layer-1 contract no longer names
    post-operative logistics (llm_functions);
  * the budget reconciler no longer hardcodes `"HOLD"` for a missing fact; it
    reads `acute_disposition_rules["REQUIRED_FACT_MISSING"]`, the same key the
    deterministic gate already grades its own finding from.

What these tests pin is that the DECISION moved into the bundle without the
DEFAULT moving: a bundle that says nothing still holds, so no deployment
changes behaviour until a clinician changes the policy.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.llm_functions import (
    PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_clinical_attacks import CASE, hooks  # noqa: F401


def _run(provider, payload):
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(payload),
        provider_name="bench",
    )
    return asyncio.run(
        pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    )


def _assessor_reports_a_missing_fact(hooks):
    """Layer 1 names a post-operative absence it considers blocking."""

    def incomplete(req, value):
        value = candidate_hooks.assess(req, value)
        value["data_quality"] = {
            "missing_required_facts": ["postoperative weight-bearing status"],
            "blocking_missing_facts": ["postoperative weight-bearing status"],
            "contradictions": [],
        }
        return value

    return SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": incomplete})


def test_the_default_grades_a_missing_fact_as_doctor_attention_on_a_generated_plan(hooks):  # noqa: F811
    """No bundle key -> HOLD grade, which since 2026-09-29 is a review state on a
    generated plan (generate broadly, warn precisely), never a lost plan."""
    payload = {**BENCH_POLICY_PAYLOAD}
    payload["acute_disposition_rules"] = {
        k: v
        for k, v in BENCH_POLICY_PAYLOAD["acute_disposition_rules"].items()
        if k != "REQUIRED_FACT_MISSING"
    }
    outcome = _run(_assessor_reports_a_missing_fact(hooks), payload)
    assert outcome.disposition == "PROCEED"
    review = outcome.artifact["safety_review"]
    assert review["state"] == "DOCTOR_ATTENTION"
    assert review["gate_disposition"] == "HOLD"
    assert review["blocking_missing_facts"] == ["postoperative weight-bearing status"]


def test_a_bundle_may_let_a_missing_fact_proceed_and_disclose(hooks):  # noqa: F811
    """The clinician's call, as data: plan around the absence and name it."""
    payload = {
        **BENCH_POLICY_PAYLOAD,
        "acute_disposition_rules": {
            **BENCH_POLICY_PAYLOAD["acute_disposition_rules"],
            "REQUIRED_FACT_MISSING": "PROCEED",
        },
    }
    outcome = _run(_assessor_reports_a_missing_fact(hooks), payload)

    assert outcome.disposition == "PROCEED", "the bundle said proceed"
    # A delivered plan must not carry the reason it was nearly withheld.
    assert outcome.failure is None
    # The absence is not swallowed: it still reaches the doctor.
    assert any(
        "weight-bearing" in str(f.get("detail", "")).lower() for f in outcome.findings
    ), outcome.findings


def test_the_privacy_stop_is_unreachable_from_this_key(hooks):  # noqa: F811
    """Relaxing missing facts must not relax anything else.

    The bundle loader already refuses PRIVACY_FIELD_NOT_ALLOWED off BLOCK; this
    asserts the two keys stay independent, so a policy that plans around an
    unknown restriction cannot also start forwarding identifiers.
    """
    payload = {
        **BENCH_POLICY_PAYLOAD,
        "acute_disposition_rules": {
            **BENCH_POLICY_PAYLOAD["acute_disposition_rules"],
            "REQUIRED_FACT_MISSING": "PROCEED",
        },
    }
    bundle = bundle_from_payload(payload)
    assert bundle.acute_disposition_rules["PRIVACY_FIELD_NOT_ALLOWED"] == "BLOCK"


def test_post_operative_logistics_are_no_longer_called_blocking() -> None:
    """The contract tells layer 1 what may block. It must not name paperwork.

    This is the half of the change that stops the hold being PROPOSED at all,
    rather than overriding the model after it proposes one - patient-specific
    reasoning is the point, so the instruction changes, not the answer.
    """
    described = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["data_quality"]["properties"]
    blocking = described["blocking_missing_facts"]["description"].lower()

    assert "acute" in blocking
    # The five staging holds were absences the plan could be written around.
    # The rule is stated structurally (owner invariant 2026-10-04: no clinical
    # condition or category list in a prompt), so it covers them without
    # naming any condition.
    assert "an absence the plan can be written around is not blocking" in blocking
    assert "belongs only in missing_required_facts" in blocking
    for named in ("pulmonary embolism", "syncope", "sepsis", "weight-bearing", "operated side"):
        assert named not in blocking, f"{named!r} is clinical vocabulary in a prompt"
