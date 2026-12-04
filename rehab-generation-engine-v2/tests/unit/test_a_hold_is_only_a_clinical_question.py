"""C4 / A-CLIN-1 / F10: a clinical hold is an acute condition, a missing required
fact, or the author's clinical abstention, and nothing else. Verification
outcomes stay in the plan; outages and bad output are technical and say
whether a retry can help."""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    CandidateOutcome,
    CandidatePipeline,
)
from app.features.plan_generation.application.candidate_runner import (
    CandidateHeld,
    CandidateTechnicalFailure,
    c4_hold,
    to_generation_outcome,
)
from app.features.plan_generation.domain.errors import ClinicalContextNeedsInput
from app.features.plan_generation.policy import failure_policy as fp
from app.features.plan_generation.policy.bundle import PolicyBundleError, bundle_from_payload
from app.services.generation_episode import class_for_code, public_failure
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_final_plan_contract import CASE, run
from tests.never_fail_support import assert_delivered_as_draft, no_authored_content
from app.features.plan_generation.application import doctor_draft

CLINICAL = {
    fp.FailureKind.ACUTE_RISK_UNRESOLVED,
    fp.FailureKind.REQUIRED_FACT_MISSING,
    fp.FailureKind.AUTHOR_ABSTAINED,
}


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def test_only_the_clinical_kinds_hold():
    assert {kind for kind in fp.FailureKind if fp.outcome_for(kind) == "HOLD"} == CLINICAL


@pytest.mark.parametrize(
    "kind",
    [
        fp.FailureKind.VERIFIER_OMITTED_CLAIM,
        fp.FailureKind.CLAIM_UNVERIFIED,
        fp.FailureKind.EVIDENCE_UNAVAILABLE,
        fp.FailureKind.REPAIR_FAILED,
        fp.FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION,
    ],
)
def test_verification_evidence_and_privacy_outcomes_are_not_clinical_holds(kind):
    assert fp.outcome_for(kind) == "TECHNICAL_FAILURE"


@pytest.mark.parametrize(
    "status,code,expected",
    [
        ("needs_clinician_input", None, ("clinical", None)),
        # A clinical block that ended as `failed` (incumbent codes such as
        # LATERALITY_MISMATCH, class `clinical`) is a clinical stop, not retryable.
        ("failed", "LATERALITY_MISMATCH", ("clinical", False)),
        # An outage: the same request succeeds once the source is back.
        ("failed", "EVIDENCE_SOURCE_UNREACHABLE", ("technical", True)),
        # The author found no usable evidence in a non-empty pack: a fresh
        # authoring can help (C5 resets the failed layer).
        ("failed", "CANDIDATE_TECHNICAL_FAILURE:evidence_unavailable", ("technical", True)),
        # A completed search with zero hits is frozen in the checkpoint, so a
        # retry replays the same empty answer.
        ("failed", "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND", ("technical", False)),
        ("failed", "CANDIDATE_TECHNICAL_FAILURE:claim_unverified", ("technical", True)),
        ("failed", "PROVIDER_5XX", ("technical", True)),
        ("failed", "PROVIDER_RATE_LIMIT", ("technical", True)),
        ("failed", "TOOL_CALL_MISSING", ("technical", True)),
        ("failed", "LLM_TIMEOUT", ("technical", True)),
        ("failed", "LLM_TRUNCATED", ("technical", True)),
        ("failed", "PHYSICAL_CALL_CAP_REACHED", ("technical", False)),
        (
            "failed",
            "CANDIDATE_TECHNICAL_FAILURE:unknown_privacy_classification",
            ("technical", False),
        ),
        # A privacy stop recorded before C4 under the held code: still technical.
        ("failed", "CANDIDATE_HELD:unknown_privacy_classification", ("technical", False)),
        # The held code for an author with no evidence, as C4 reads it.
        ("failed", "CANDIDATE_HELD:author_abstained:evidence_unavailable", ("technical", True)),
        # C4: malformed output after its retry is retryable, whichever check
        # caught it (a malformed batch reports the bare family code).
        ("failed", "CANDIDATE_TECHNICAL_FAILURE:MISSING_REQUIRED_FIELDS", ("technical", True)),
        ("failed", "CANDIDATE_TECHNICAL_FAILURE", ("technical", True)),
        ("failed", "CANDIDATE_RECOVERY_EXHAUSTED", ("technical", True)),
        ("failed", "CANDIDATE_TECHNICAL_FAILURE:TECHNICAL_RECOVERY_EXHAUSTED", ("technical", True)),
        # The incumbent's malformed output after its retry: the same C4 answer
        # as the candidate's, so P2-T5 admits both alike.
        ("failed", "SCHEMA_VALIDATION_FAILED", ("technical", True)),
        ("failed", "LLM_POSTPROCESSING_ERROR", ("technical", False)),
        ("succeeded", None, (None, None)),
        ("running", None, (None, None)),
    ],
)
def test_the_job_record_is_clinical_only_for_a_hold_and_says_whether_a_retry_helps(
    status, code, expected
):
    assert public_failure(status, code) == expected


def test_a_final_evidence_failure_keeps_a_class_todays_client_reads_as_technical():
    """failure_class stays what today's web client reads (C3), and that client
    renders `data` as held. Zero hits is a technical failure, so its class is
    `validation`: not retryable either, and never shown as a hold."""
    assert class_for_code("CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND") == "validation"


def _author_verdict(verdict):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["verdict"] = verdict
        return value

    return {**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author}


def test_an_author_that_found_no_usable_evidence_is_delivered_as_a_doctor_draft():
    """NEVER-FAIL d10, OM-54: over a NON-EMPTY pack the author's
    evidence_unavailable is its clinical abstention (sources did pass
    screening), delivered as a draft carrying its question; the evidence-gap
    cause belongs to the empty pack (tests/unit/test_candidate_evidence_failure_kind.py)."""
    outcome, _ = run(_author_verdict("evidence_unavailable"))
    assert outcome.disposition == "HOLD"
    assert outcome.failure == "author_abstained"
    assert outcome.evidence_pack_size > 0
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.CLINICAL_QUESTION)
    assert generated.plan.verdict.value == "evidence_unavailable"


def test_an_author_that_judged_rehabilitation_contraindicated_is_a_draft_carrying_the_question():
    """NEVER-FAIL d11: the author's clinical stop is a delivered draft with the
    clinical question as Doctor Attention, never `needs_clinician_input` with no plan."""
    outcome, _ = run(_author_verdict("contraindicated"))
    assert outcome.disposition == "HOLD"
    assert outcome.failure == "author_abstained"
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.CLINICAL_QUESTION)
    assert generated.plan.verdict.value == "contraindicated"
    assert outcome.artifact["clinical_question"]["hold"]["kind"] == "clinical"
    assert outcome.artifact["clinical_question"]["hold"]["reasons"]


def test_an_author_without_usable_evidence_reaches_the_worker_as_a_retryable_technical_failure():
    outcome = CandidateOutcome(
        disposition="TECHNICAL_FAILURE", artifact=None, failure="evidence_unavailable"
    )
    with pytest.raises(CandidateTechnicalFailure) as raised:
        to_generation_outcome(outcome, "en")
    assert raised.value.code == "CANDIDATE_TECHNICAL_FAILURE:evidence_unavailable"
    assert public_failure("failed", raised.value.code) == ("technical", True)


def test_an_unclassified_privacy_field_is_a_technical_stop_not_a_clinical_review():
    """The privacy gate stops with BLOCK; the doctor must not read "held for
    clinical review" beside outcome_kind technical (C4)."""
    outcome = CandidateOutcome(
        disposition="BLOCK",
        artifact=None,
        failure="unknown_privacy_classification",
        findings=[
            {
                "rule_kind": "PRIVACY_FIELD_NOT_ALLOWED",
                "subject": "bench",
                "detail": "no privacy policy is configured for this provider; dispatch is blocked",
            }
        ],
    )
    with pytest.raises(CandidateTechnicalFailure) as raised:
        to_generation_outcome(outcome, "en")
    assert raised.value.code == "CANDIDATE_TECHNICAL_FAILURE:unknown_privacy_classification"
    assert "clinical review" not in raised.value.message
    assert public_failure("failed", raised.value.code) == ("technical", False)


def _gate_assessment(*, acute_state="ABSENT", proposed="PROCEED", quasi=True):
    """Layer 1 as the gate sees it: a dispatched field the bench bundle does not
    allow (QUASI_IDENTIFIER), an acute finding, and the model's own proposal."""

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        if quasi:
            value["facts"].append({**value["facts"][0], "category": "demographics", "field": "age", "value": "68"})
            value["field_classifications"] = list(value.get("field_classifications") or []) + [
                {"field": "age", "classification": "QUASI_IDENTIFIER"}
            ]
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": acute_state, "source_ids": ["case_history"]}
        ]
        value["proposed_disposition"] = proposed
        if proposed != "PROCEED":
            value["disposition_reason"] = "the case describes a recent fall with a head strike"
        return value

    return {**candidate_hooks.HOOKS, "assess_patient_context": assess}


def _projected_text(outcome, generated):
    """Everything the draft puts in front of a doctor or into the stored plan."""
    import json

    return json.dumps(
        [generated.plan.model_dump(mode="json"), outcome.artifact["plan"], outcome.artifact["draft_findings"]],
        ensure_ascii=False,
    )


def test_a_gate_privacy_block_without_an_acute_signal_is_a_privacy_draft():
    """NEVER-FAIL d7: the gate's privacy stop is delivered as a draft that names
    the privacy cause and projects no assessment content (the stop itself is
    unchanged: nothing further is sent)."""
    outcome, _ = run(_gate_assessment())
    assert outcome.disposition == "BLOCK" and outcome.failure is None
    assert "PRIVACY_FIELD_NOT_ALLOWED" in {f.get("rule_kind") for f in outcome.findings}
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.PRIVACY_WITHHELD)
    assert [finding.code for finding in generated.plan.findings] == [doctor_draft.PRIVACY_WITHHELD]
    assert generated.plan.case_facts == []
    for text in ("68", "QUASI_IDENTIFIER", "clinical review"):
        assert text not in _projected_text(outcome, generated)


def test_a_gate_privacy_block_beside_a_present_acute_signal_is_an_acute_review_draft():
    """NEVER-FAIL d33: the acute signal is never hidden behind the privacy stop;
    the draft carries the activation review and no assessment content."""
    outcome, _ = run(_gate_assessment(acute_state="PRESENT"))
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.ACUTE_UNDER_PRIVACY)
    assert {"code": "acute_activation_review", "count": 1} in generated.escalation_reasons
    assert outcome.artifact["safety_review"]["state"] == "ACUTE_ACTIVATION_REVIEW"
    assert "acute-chest-pain" not in _projected_text(outcome, generated)


def test_a_block_the_model_proposed_is_a_clinical_question_carrying_its_reason():
    """Controller ruling: a model-proposed BLOCK with no acute signal and no
    privacy or access stop is MODEL_PROPOSED_DISPOSITION, clinical under C4."""
    outcome, _ = run(_gate_assessment(proposed="BLOCK", quasi=False))
    # An explicit current status of NONE plus a generic BLOCK is a clinical
    # question, not evidence of a current emergency. Preserve the reason.
    assert outcome.disposition == "PROCEED" and outcome.artifact is not None
    review = outcome.artifact["safety_review"]
    assert review["current_acute_status"] == "NONE"
    assert review["state"] == "DOCTOR_ATTENTION"
    assert "recent fall with a head strike" in review["reason"]
    assert "MODEL_PROPOSED_DISPOSITION" in {f.get("rule_kind") for f in outcome.findings}


def test_a_model_proposed_block_beside_a_privacy_stop_is_not_projected():
    outcome, _ = run(_gate_assessment(proposed="BLOCK"))
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.PRIVACY_WITHHELD)
    assert "head strike" not in _projected_text(outcome, generated)
    assert "head strike" not in str(generated.safety_meta)


ACUTE_UNDER_PRIVACY = (
    "An acute-danger signal in this case needs clinical assessment before rehabilitation. "
    "A privacy stop withheld its details from this record."
)


def _unclassified_after_layer_one(acute_state):
    """Layer 1 labels a dispatched field UNKNOWN beside an acute finding. The
    privacy stop after quarantine fires before the gate grades acute findings."""

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["field_classifications"] = list(value.get("field_classifications") or []) + [
            {"field": "case", "classification": "UNKNOWN_CLASSIFICATION"}
        ]
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": acute_state, "source_ids": ["case_history"]}
        ]
        return value

    return {**candidate_hooks.HOOKS, "assess_patient_context": assess}


def test_an_unclassified_field_after_layer_one_never_hides_a_present_acute_signal():
    """R1b: the fourth privacy stop grades the acute findings first, exactly as
    the two residual-identifier stops do: a failed clinical stop in fixed text,
    public codes only, and not the reconciliation hold (no successor job)."""
    outcome, _ = run(_unclassified_after_layer_one("PRESENT"))
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "unknown_privacy_classification"
    assert {"rule_kind": "ACUTE_SIGNAL_PRESENT"} in outcome.findings  # codes only
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.ACUTE_UNDER_PRIVACY)
    assert outcome.artifact["safety_review"]["state"] == "ACUTE_ACTIVATION_REVIEW"
    # Codes only in the artifact's record of the stop; nothing layer 1 wrote.
    assert outcome.artifact["stop_findings"] == [
        {"kind": "ACUTE_SIGNAL_PRESENT"}, {"kind": "unknown_privacy_classification"}
    ]
    assert "acute-chest-pain" not in _projected_text(outcome, generated)


def test_an_unclassified_field_after_layer_one_without_an_acute_signal_stays_technical():
    outcome, _ = run(_unclassified_after_layer_one("ABSENT"))
    assert "ACUTE_SIGNAL_PRESENT" not in {f.get("rule_kind") for f in outcome.findings}
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.PRIVACY_WITHHELD)
    assert "clinical review" not in _projected_text(outcome, generated)


def run_under(hooks, rules, *, source_ids=("case_history",)):
    """`run`, under the bench bundle with some of its rules replaced: a signed
    bundle may map any gate kind to any disposition."""
    policy = {**BENCH_POLICY_PAYLOAD, **rules}
    pipe = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=hooks),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(policy),
        provider_name="bench",
    )
    return asyncio.run(pipe.run(case_text=CASE, target_language="en", source_ids=list(source_ids)))


def _hand_built_privacy_hold(acute_state):
    """A HOLD outcome carrying a PFNA finding, built directly — never through
    `bundle_from_payload`, which now refuses to load a bundle that maps
    PRIVACY_FIELD_NOT_ALLOWED off BLOCK (see the loader-refusal test below).
    This is the runner's second line of defence: even a hand-built outcome
    must still resolve as the privacy stop, never the reconciliation hold."""
    findings = [
        {
            "rule_kind": "PRIVACY_FIELD_NOT_ALLOWED",
            "subject": "age",
            "detail": "no privacy policy is configured for this provider; dispatch is blocked",
        }
    ]
    if acute_state == "UNCERTAIN":
        findings.append(
            {
                "rule_kind": "ACUTE_SIGNAL_PRESENT",
                "subject": "acute-chest-pain",
                "detail": "state UNCERTAIN; policy requires HOLD",
            }
        )
    return CandidateOutcome(disposition="HOLD", artifact=None, findings=findings)


@pytest.mark.parametrize(
    "acute_state,code,expected",
    [
        (
            "ABSENT",
            "CANDIDATE_TECHNICAL_FAILURE:unknown_privacy_classification",
            ("technical", False),
        ),
        ("UNCERTAIN", "CANDIDATE_HELD:ACUTE_SIGNAL_UNDER_PRIVACY_STOP", ("clinical", False)),
    ],
)
def test_a_privacy_stop_the_bundle_maps_to_hold_is_still_the_privacy_stop(
    acute_state, code, expected
):
    """Privacy precedence, kept as a second line of defence: whatever
    disposition a PFNA finding carries, it must not become the reconciliation
    hold, which writes the assessment to `result_json` / `result.hold` for the
    doctor to answer."""
    outcome = _hand_built_privacy_hold(acute_state)
    assert outcome.disposition == "HOLD"
    assert "PRIVACY_FIELD_NOT_ALLOWED" in {f.get("rule_kind") for f in outcome.findings}
    with pytest.raises((CandidateHeld, CandidateTechnicalFailure)) as raised:
        to_generation_outcome(outcome, "en")
    assert raised.value.code == code
    assert public_failure("failed", code) == expected
    # Public reason codes only: nothing layer 1 wrote reaches the job error.
    for text in ("acute-chest-pain", "68", "age", "UNCERTAIN", "clinical review"):
        assert text not in raised.value.message
    assert raised.value.forensic_trace["findings"] == outcome.findings


@pytest.mark.parametrize("disposition", ["HOLD", "PROCEED"])
def test_a_bundle_cannot_map_the_privacy_stop_off_block(disposition):
    """The loader is the first line of defence: a bundle that maps
    PRIVACY_FIELD_NOT_ALLOWED to anything but BLOCK either misreports the stop
    (HOLD, above) or lets a disallowed field reach the model (PROCEED,
    unreachable today but forwards the field once reachable). Refuse it at
    load, not at run."""
    rules = {
        "acute_disposition_rules": {
            **BENCH_POLICY_PAYLOAD["acute_disposition_rules"],
            "PRIVACY_FIELD_NOT_ALLOWED": disposition,
        }
    }
    with pytest.raises(PolicyBundleError):
        bundle_from_payload({**BENCH_POLICY_PAYLOAD, **rules})


def _cause_of(outcome):
    return outcome.artifact["draft"]["cause"]


def _schema_violating_aggregate(monkeypatch):
    """Every verifier batch passes its own check; the assembled envelope does not."""
    original = CandidatePipeline._verify

    async def verify(self, **kwargs):
        verdicts, calls = await original(self, **kwargs)
        verdicts[0]["unexpected"] = True
        return verdicts, calls

    monkeypatch.setattr(CandidatePipeline, "_verify", verify)


def test_a_schema_violating_verification_envelope_stops_the_run(monkeypatch):
    """D1: only a missing verdict is withheld path by path. A malformed
    envelope carries no trustworthy per-path answer, so it stops, technical."""
    _schema_violating_aggregate(monkeypatch)
    outcome, _ = run(dict(candidate_hooks.HOOKS))
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "missing_required_fields"
    # NEVER-FAIL d17: delivered as a draft with nothing presented as verified.
    assert_delivered_as_draft(outcome, cause=doctor_draft.MODEL_OUTPUT_UNUSABLE)
    assert outcome.artifact["draft"]["stage"] == "verify"


def test_a_plan_that_abstains_at_the_last_door_is_delivered_with_doctor_attention():
    """NEVER-FAIL d12: an abstaining verdict at the runner's last door is
    delivered as what it is (no phases, its reason), escalated with the typed
    cause, and never actionable."""
    plan = candidate_hooks.delivered_plan(["BENCH-EX-0000"])
    plan.update(verdict="evidence_unavailable", abstention_reason="No trial matched the question.")
    outcome = CandidateOutcome(disposition="PROCEED", artifact={"plan": plan})
    generated = to_generation_outcome(outcome, "en")
    assert generated.plan.findings[0].code == doctor_draft.EVIDENCE_UNAVAILABLE
    assert generated.plan.phases == [] and not generated.plan.is_actionable
    assert generated.escalation_level == "escalated"

    plan.update(verdict="contraindicated")
    generated = to_generation_outcome(
        CandidateOutcome(disposition="PROCEED", artifact={"plan": plan}), "en"
    )
    assert generated.plan.findings[0].code == doctor_draft.CLINICAL_QUESTION
    assert generated.plan.phases == [] and not generated.plan.is_actionable


def test_a_malformed_verification_gets_one_answer_whichever_check_catches_it(monkeypatch):
    def malformed(req, value):
        value = candidate_hooks.verify(req, value)
        value["verdicts"][0]["unexpected"] = True
        return value

    by_batch, _ = run({**candidate_hooks.HOOKS, "verify_complete_artifact": malformed})
    _schema_violating_aggregate(monkeypatch)
    by_aggregate, _ = run(dict(candidate_hooks.HOOKS))
    assert by_aggregate.failure == "missing_required_fields"
    assert {_cause_of(by_batch), _cause_of(by_aggregate)} == {doctor_draft.MODEL_OUTPUT_UNUSABLE}
