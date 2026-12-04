"""Executable candidate-policy contracts; isolated tests, not live proof."""
import asyncio
import json
from pathlib import Path
from copy import deepcopy

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import PolicyBundleError, bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider

POLICY = json.loads((Path(__file__).resolve().parents[2] / "policy_bundles/uzcure-rehab-policy-2026-10-01.candidate.json").read_text())
CASE = "Adult after knee surgery. Walking with a frame and clinically stable."


@pytest.fixture(autouse=True)
def small_plan(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def run(*, hooks=None, evidence=None):
    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, **(hooks or {})})
    evidence = evidence or BenchEvidence()
    pipe = CandidatePipeline(llm=provider, evidence_retriever=evidence,
        exercise_repo=BenchExerciseRepo(), policy=bundle_from_payload(POLICY), provider_name="openai")
    from app.features.plan_generation.domain.patient_label_ambiguity import ambiguous_label_keys

    # A case carrying an ambiguous patient-label line runs as after the doctor
    # accepted generating without it (patient_label_ambiguity.py); with none
    # the acceptance is empty and nothing changes.
    outcome = asyncio.run(pipe.run(
        case_text=CASE, target_language="en", source_ids=["case_history"],
        accepted_withheld_label_lines=ambiguous_label_keys({"case_history": CASE}),
    ))
    return outcome, provider, evidence


def test_minimum_retrieval_does_not_dispatch_supplementary_questions():
    outcome, _, evidence = run()
    assert outcome.disposition == "PROCEED", outcome.failure
    assert [q.status for q in evidence.retrievals] == ["REQUIRED"]


def test_current_concern_needs_no_taxonomy_match_to_hold_activation():
    assert POLICY["acute_danger_taxonomy"] == []

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["current_acute_status"] = "CURRENT_UNRESOLVED"
        value["proposed_disposition"] = "PROCEED"
        value["acute_findings"] = [{
            "rule_id": "new_contextual_observation", "state": "UNCERTAIN",
            "currency": "CURRENT_UNRESOLVED", "source_ids": ["case_history"],
        }]
        return value

    outcome, _, _ = run(hooks={"assess_patient_context": assess})
    assert outcome.disposition == "PROCEED", outcome.failure
    assert outcome.artifact["plan"]["phases"]
    assert outcome.artifact["safety_review"]["state"] == "ACUTE_ACTIVATION_REVIEW"
    assert outcome.artifact["safety_review"]["activation_review_required"] is True
    assert outcome.physical_calls == 3


def test_an_empty_successful_search_still_authors_and_verifies_a_doctor_draft():
    outcome, _, _ = run(evidence=BenchEvidence(per_query=0))
    assert outcome.disposition == "PROCEED", outcome.failure
    assert outcome.artifact is not None
    assert len(outcome.logical_stages) == 3


def test_registry_only_assessment_can_state_no_external_question():
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["evidence_queries"] = []
        return value
    outcome, _, evidence = run(hooks={"assess_patient_context": assess})
    assert outcome.disposition == "PROCEED", outcome.failure
    assert evidence.retrievals == []
    assert len(outcome.logical_stages) == 3


@pytest.mark.parametrize("code", ["EVIDENCE_NOT_VERIFIED", "NO_APPLICABLE_SOURCE"])
def test_evidence_gap_retains_required_proposal_without_repair_or_recheck(code):
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "phases.0.goal":
                row.update(verdict="INSUFFICIENT_INFORMATION", reason_codes=[code],
                    repairable=True, repair_instruction="Support this goal from the supplied evidence.")
        return value
    outcome, _, _ = run(hooks={"verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED", outcome.failure
    assert outcome.physical_calls == 3
    assert outcome.repair_used is False
    assert outcome.artifact["plan"]["phases"][0]["goal"]
    assert "phases.0.goal" in outcome.artifact["doctor_review_proposals"]
    assert outcome.artifact["requires_verification_findings_review"] is True
    assert "phases.0.goal" not in outcome.withheld_reasons
    assert not any("phases.0.goal" in row.get("paths", [])
        for row in outcome.findings if row.get("kind") == "unverified_claims_withheld")


@pytest.mark.parametrize("section,key,value", [
    ("evidence_source_requirements", "external_search_mode", "typo"),
    ("delivery_signoff_requirements", "generation_mode", "typo"),
    ("delivery_signoff_requirements", "logical_llm_calls", 4),
    ("evidence_source_requirements", "max_recheck_operations", True),
    ("evidence_source_requirements", "allow_empty_external_pack", "true"),
])
def test_invalid_execution_contract_is_rejected_when_policy_is_loaded(section, key, value):
    payload = deepcopy(POLICY)
    payload[section][key] = value
    with pytest.raises(PolicyBundleError):
        bundle_from_payload(payload)


def test_unsupported_application_does_not_drop_its_real_source_before_independent_verification():
    expected = []
    supplied = []
    def author(req, value):
        value = candidate_hooks.author(req, value)
        source = json.loads(req.user_message)["evidence"][0]["pmid"]
        expected.append(source)
        fact = next(s["provenance"]["patient_fact_id"] for s in value["statements"]
                    if s["provenance"].get("channel") == "PATIENT_FACT")
        for statement in value["statements"]:
            if statement["provenance"].get("channel") == "GENERAL_EVIDENCE":
                statement["provenance"] = {"channel": "PATIENT_FACT", "patient_fact_id": fact}
        value["statements"] = [s for s in value["statements"]
            if s["claim_path"] != "plan_metadata.total_duration_weeks"]
        value["statements"].append({
            "claim_path": "plan_metadata.total_duration_weeks",
            "text": "The source describes this duration for a different population; application to this case needs Doctor review.",
            "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": source, "evidence_id": source},
            "support_state": "UNSUPPORTED", "missing_support": ["Population applicability"],
        })
        return value
    def verify(req, value):
        supplied.extend(row["pmid"] for row in json.loads(req.user_message)["shared_context"]["evidence"])
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "plan_metadata.total_duration_weeks":
                row.update(verdict="UNSUPPORTED", reason_codes=["NO_APPLICABLE_SOURCE"], repairable=False)
        return value
    outcome, _, _ = run(hooks={"author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED", outcome.failure
    assert supplied == expected, "Only the actually cited source must survive; no extra retrieval or invented support"
    assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"
    assert not any("plan_metadata.total_duration_weeks" in row.get("paths", [])
        for row in outcome.findings if row.get("kind") == "unverified_claims_withheld")
