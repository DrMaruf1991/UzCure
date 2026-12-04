"""The three layers, in the shape production runs them.

Not the bench, and not a private structure something would later translate: the
worker's own branch, the worker's own outcome object, and a plan the production
model accepts and the API renders.

Exercised on the complex shapes the contract names — multimorbid, polypharmacy,
registry-poor, long and very long — in all four delivered languages, and
concurrently across clinics. No test here makes a provider call.
"""

from __future__ import annotations

import asyncio
import random

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_runner import (
    to_generation_outcome,
)
from app.features.plan_generation.domain.entities import GeneratedPlan
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.corpus import LANGUAGES, NAMED_CASES, lengthen
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASES = {case.shape: case.text for case in NAMED_CASES}


def _script(language: str) -> str:
    return "alfa" if language in {"en", "uz"} else "алфа"


def _pipeline(language="en", pool_size=24, hooks=None):
    return CandidatePipeline(
        llm=SchemaDrivenProvider(
            hooks=hooks or dict(candidate_hooks.HOOKS), word=_script(language)
        ),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(pool_size)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )


def _run(case_text, language="en", pool_size=24, hooks=None, steps=None):
    async def report(step):
        if steps is not None:
            steps.append(step)

    return asyncio.run(
        _pipeline(language, pool_size, hooks).run(
            case_text=case_text,
            target_language=language,
            source_ids=["case_history"],
            subject={"patient_id": 11, "clinic_id": 1, "job_id": "j-1"},
            report_progress=report if steps is not None else None,
        )
    )


# ── the shape production consumes ─────────────────────────────────────────


def test_the_outcome_is_the_one_the_worker_already_persists():
    outcome = to_generation_outcome(_run(CASES["multimorbid"]), "en")
    assert isinstance(outcome.plan, GeneratedPlan)
    assert outcome.requires_doctor_review is True
    assert outcome.plan.output_language == "en"
    # And it renders through the public representation unchanged.
    api = outcome.plan.to_api_dict()
    assert api["phases"] and api["phases"][0]["exercises"]


def test_the_record_says_which_pipeline_wrote_the_plan():
    meta = to_generation_outcome(_run(CASES["unstructured"]), "en").safety_meta
    assert meta["pipeline"] == "three-layer"
    assert len(meta["logical_layers"]) == 3
    assert meta["artifact_signature"] and meta["policy_hash"]


def test_a_held_run_raises_the_verdict_the_worker_understands():
    """A blank plan on a doctor's screen is worse than a stated hold."""

    def alarming(req, value):
        value = candidate_hooks.assess(req, value)
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "PRESENT", "source_ids": ["case_history"]}
        ]
        return value

    outcome = _run(
        CASES["acute_missing"], hooks={**candidate_hooks.HOOKS, "assess_patient_context": alarming}
    )
    # The worker receives a generated plan with the acute review on it and an
    # escalation, so the "review now" notice fires; approval stays refused
    # until the doctor permits activation (approval_use_case).
    assert outcome.disposition == "PROCEED"
    generated = to_generation_outcome(outcome, "en")
    review = generated.artifact["safety_review"]
    assert review["state"] == "ACUTE_ACTIVATION_REVIEW"
    assert [c["rule_id"] for c in review["concerns"]] == ["acute-chest-pain"]
    assert generated.escalation_level == "escalated"
    assert {"code": "acute_activation_review", "count": 1} in generated.escalation_reasons


def test_the_dial_follows_the_layers():
    steps: list[str] = []
    outcome = _run(CASES["structured"], steps=steps)
    assert outcome.logical_stages == (
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    )
    # Three logical calls permit truthful deterministic substates. Check their
    # ordering without freezing the complete list of backend progress events.
    required = [
        "assess_patient_context",
        "match_exercises",
        "retrieve_evidence",
        "author_grounded_rehabilitation_plan",
        "validate_prescriptions",
        "verify_complete_artifact",
        "bind_demonstrations",
    ]
    positions = [steps.index(step) for step in required]
    assert positions == sorted(positions)
    assert outcome.disposition == "PROCEED" and outcome.failure is None
    assert outcome.artifact["approval_state"] == "AWAITING_DOCTOR_REVIEW"


def test_a_progress_write_that_fails_does_not_fail_the_generation():
    async def broken(step):
        raise RuntimeError("the status write failed")

    outcome = asyncio.run(
        _pipeline().run(
            case_text=CASES["structured"],
            target_language="en",
            source_ids=["case_history"],
            subject={"patient_id": 1, "clinic_id": 1, "job_id": "j"},
            report_progress=broken,
        )
    )
    assert outcome.disposition == "PROCEED"


# ── the complex shapes, in every delivered language ───────────────────────


@pytest.mark.parametrize("shape", sorted(CASES))
@pytest.mark.parametrize("language", LANGUAGES)
def test_every_case_shape_in_every_language_produces_a_real_plan(shape, language):
    pool = 2 if shape == "registry_poor" else 24
    outcome = _run(CASES[shape], language=language, pool_size=pool)
    assert outcome.disposition == "PROCEED", (shape, language, outcome.failure)
    assert len(outcome.logical_stages) == 3
    generation = to_generation_outcome(outcome, language)
    assert isinstance(generation.plan, GeneratedPlan)
    assert generation.plan.output_language == language


@pytest.mark.parametrize("words", [1200, 5200])
def test_a_long_case_still_takes_three_layers_and_gets_a_bigger_budget(words):
    case = lengthen(CASES["multimorbid"], words, random.Random(101))
    outcome = _run(case)
    assert outcome.disposition == "PROCEED"
    assert len(outcome.logical_stages) == 3
    assert "long_case" in outcome.budget_drivers
    if words >= 3000:
        assert "very_long_case" in outcome.budget_drivers


def test_an_empty_registry_pool_uses_verified_external_fallback():
    """A successful empty lookup is not an outage or a clinical refusal."""
    outcome = _run(CASES["registry_poor"], pool_size=0)
    assert outcome.disposition == "PROCEED", outcome.failure
    assert outcome.registry_offered == 0
    assert outcome.failure is None
    assert outcome.artifact["approval_state"] == "AWAITING_DOCTOR_REVIEW"
    # This fixture has 150 statements: all judged in VERIFY's one call (it used
    # to take two batches). The external path costs nothing beyond the three.
    assert outcome.physical_calls == 3
    assert len(outcome.logical_stages) == 3
    assert outcome.artifact["plan"]["phases"] and all(
        phase["exercises"] for phase in outcome.artifact["plan"]["phases"]
    ), "the verified external fallback delivered exercises"
    assert not outcome.withheld_paths, outcome.withheld_paths
    assert all(
        exercise["origin"] == "ai_suggested" and exercise["exercise_id"] is None
        for phase in outcome.artifact["plan"]["phases"]
        for exercise in phase["exercises"]
    )


# ── many clinics at once ──────────────────────────────────────────────────


def test_eight_clinics_generating_at_once_stay_separate():
    async def run_all():
        async def one(index: int):
            marker = f"clinic-{index:02d}"

            def assess(req, value):
                value = candidate_hooks.assess(req, value)
                value["facts"][0]["value"] = f"recorded at {marker}"
                return value

            pipeline = CandidatePipeline(
                llm=SchemaDrivenProvider(
                    hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess}
                ),
                evidence_retriever=BenchEvidence(),
                exercise_repo=BenchExerciseRepo(pool=bench_pool(8)),
                policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
                provider_name="bench",
            )
            outcome = await pipeline.run(
                case_text=CASES["polypharmacy"],
                target_language="en",
                source_ids=["case_history"],
                subject={"patient_id": index, "clinic_id": index, "job_id": f"j-{index}"},
            )
            return marker, outcome

        return await asyncio.gather(*(one(index) for index in range(8)))

    results = asyncio.run(run_all())
    signatures = set()
    for marker, outcome in results:
        assert outcome.disposition == "PROCEED", marker
        assert outcome.artifact["subject"]["clinic_id"] == int(marker.split("-")[1])
        signatures.add(outcome.artifact["artifact_signature"])
    # Eight patients, eight distinct artifacts.
    assert len(signatures) == 8


# ── the flag is the only way in ───────────────────────────────────────────


def test_turning_it_on_without_a_policy_bundle_is_refused(monkeypatch):
    """A bundle this code invented would be clinical policy nobody signed."""
    from app.features.plan_generation.jobs import worker
    from app.features.plan_generation.settings import PlanV2Settings, get_plan_v2_settings

    assert PlanV2Settings.model_fields["PLAN_V3_POLICY_BUNDLE"].default == ""
    # tests/conftest.py configures a test bundle for the suite; this test is its absence.
    monkeypatch.setenv("PLAN_V3_POLICY_BUNDLE", "")
    get_plan_v2_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError) as exc:
            worker._candidate_policy()
    finally:
        get_plan_v2_settings.cache_clear()
    assert "PLAN_V3_POLICY_BUNDLE" in str(exc.value)
