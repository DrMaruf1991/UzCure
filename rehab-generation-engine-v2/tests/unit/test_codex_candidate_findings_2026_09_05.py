"""Codex's 2026-09-05 adversarial audit of the three-layer candidate, as tests.

Each test is a reproduction that FAILED on 7e9351aa before the fix it names.
They hold the deterministic controls the mandate says the server, not the
model, must own: source-id membership, patient-fact membership, envelope
validation, and privacy enforcement BEFORE dispatch.

No test here makes a provider call.
"""
from __future__ import annotations

import asyncio
import copy

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.never_fail_support import no_authored_content

CASE = (
    "68-year-old woman, five days after right total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame. "
    "Paracetamol and enoxaparin. No wound complication. Confidential sentinel."
)


def _pipeline(provider, policy_payload=BENCH_POLICY_PAYLOAD) -> CandidatePipeline:
    return CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(policy_payload),
        provider_name="bench",
    )


def _run(provider, **kwargs):
    return asyncio.run(
        _pipeline(provider, **kwargs).run(
            case_text=CASE, target_language="en", source_ids=["src-1", "src-2"]
        )
    )


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    return dict(candidate_hooks.HOOKS)


# ── finding 8: a patient-fact id the server never supplied passes admission ──


def test_a_fabricated_patient_fact_id_is_withheld_not_admitted(hooks):
    original = hooks["author_grounded_rehabilitation_plan"]

    def author(req, value):
        value = original(req, value)
        if isinstance(value, dict):
            value["statements"][0]["provenance"] = {
                "channel": "PATIENT_FACT",
                "patient_fact_id": "NEVER_SUPPLIED",
            }
        return value

    hooks["author_grounded_rehabilitation_plan"] = author
    outcome = _run(SchemaDrivenProvider(hooks=hooks))

    admitted = [
        s
        for s in ((outcome.artifact or {}).get("statements") or [])
        if (s.get("provenance") or {}).get("patient_fact_id") == "NEVER_SUPPLIED"
    ]
    assert admitted == [], "a patient_fact_id the server never supplied reached the artifact"
    assert "statements.0" in outcome.withheld_paths, (
        "the statement citing the invented fact id must be recorded as withheld"
    )


# ── finding 9a: a verdict citing an id that was never retrieved is not SUPPORTED ──


def test_a_supported_verdict_citing_an_unretrieved_source_is_not_a_pass(hooks):
    original = hooks["verify_complete_artifact"]

    def verify(req, value):
        value = original(req, value)
        if isinstance(value, dict):
            for row in value["verdicts"]:
                row["source_ids"] = ["NEVER_RETRIEVED"]
        return value

    hooks["verify_complete_artifact"] = verify
    outcome = _run(SchemaDrivenProvider(hooks=hooks))

    verdicts = (outcome.artifact or {}).get("verdicts") or []
    silently_passed = [
        v for v in verdicts if v.get("verdict") == "SUPPORTED" and v.get("source_ids") == []
    ]
    assert silently_passed == [], (
        "the server stripped an invented source id and kept the verdict SUPPORTED; "
        "an unverifiable verdict must not pass"
    )
    # One delivery path (R-W7-1): an unverifiable verdict is no pass. Every leaf it covered is withheld or under a
    # doctor gate, and the persisted outcome is never "completed".
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from app.features.plan_generation.application.generation_outcome import COMPLETED_FOUR_LANGUAGE, generation_outcome
    from app.features.plan_generation.jobs.worker import _outcome_to_result
    from tests.never_fail_support import assert_every_verifier_refusal_withholds

    assert_every_verifier_refusal_withholds(outcome.artifact, "NEVER_RETRIEVED")
    result = _outcome_to_result(to_generation_outcome(outcome, "en"))
    assert generation_outcome("succeeded", result) != COMPLETED_FOUR_LANGUAGE


# ── finding 9b: the verifier's own envelope is what gets validated ──


def test_a_verifier_envelope_missing_its_contract_fields_fails_closed(hooks):
    original = hooks["verify_complete_artifact"]

    def verify(req, value):
        value = original(req, value)
        if isinstance(value, dict):
            value.pop("contract_version", None)
            value.pop("policy_version", None)
        return value

    hooks["verify_complete_artifact"] = verify
    outcome = _run(SchemaDrivenProvider(hooks=hooks))

    assert outcome.disposition != "PROCEED", (
        "the envelope validated was a synthetic one the server built, not the verifier's"
    )


# ── finding 7a: no privacy policy for the provider means NO dispatch, not a block after ──


def test_case_text_is_not_sent_when_the_provider_has_no_privacy_policy(hooks):
    payload = copy.deepcopy(BENCH_POLICY_PAYLOAD)
    payload["provider_privacy_policies"] = []
    provider = SchemaDrivenProvider(hooks=hooks)
    outcome = _run(provider, policy_payload=payload)

    assert outcome.disposition == "BLOCK"
    assert no_authored_content(outcome.artifact)
    assert outcome.calls == [], (
        "the case was dispatched to a provider the bundle never cleared; "
        f"{len(outcome.calls)} call(s) were made before the block"
    )


# ── finding 7b: the bundle's own classification of a field is enforced, not the model's ──


def test_a_field_the_bundle_classifies_as_not_allowed_blocks_before_dispatch(hooks):
    payload = copy.deepcopy(BENCH_POLICY_PAYLOAD)
    payload["field_classification_map"] = {"case": "DIRECT_IDENTIFIER"}
    payload["provider_privacy_policies"] = [
        {
            "provider": "bench",
            "allowed_classifications": ["CLINICAL_REQUIRED", "CLINICAL_OPTIONAL"],
            "allow_direct_identifiers": False,
        }
    ]
    provider = SchemaDrivenProvider(hooks=hooks)
    outcome = _run(provider, policy_payload=payload)

    assert outcome.disposition == "BLOCK"
    assert outcome.calls == [], (
        "the bundle says the case field is a direct identifier this provider may not "
        "receive, yet it was dispatched"
    )
