"""N2 / C7-3 / E2-10: a plan the first call flagged reaches no patient undecided.

C7-3: approval required decisions only on safety alerts unless the policy was
the clinician-draft one (`requires_verification_findings_review`, False on 20
of 20 staging artifacts). Staging 561aa188 (DOCTOR_ATTENTION, two UNCERTAIN
current-acute signals) approved with dispositions on its four alerts only.

N2: an UNCERTAIN current-acute judgement under a PROCEED gate is
DOCTOR_ATTENTION with no finding at all, so nothing asked for a decision.

E2-10: a CURRENT_UNRESOLVED status whose only current finding the first call
marked ABSENT produced ACUTE_ACTIVATION_REVIEW with no concern, no reason and
escalation "routine" (no critical push). No provider call.
"""
from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application import candidate_pipeline as cp
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.application.safety_review import build_safety_review
from app.features.plan_generation.domain.findings import DispositionsIncomplete, reconcile_dispositions
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = (
    "68-year-old woman, five days after right total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame."
)


def _result_561aa188_shape():
    """The finding codes and flags of staging 561aa188, with synthetic text."""
    return {
        "safety_alerts": [{"alert": "a1", "detail": "d1"}],
        "findings": [
            {"finding_id": "q1", "code": "FACT_SOURCE_QUOTE_INVALID", "detail": "x"},
            {"finding_id": "a1x", "code": "ACUTE_SIGNAL_PRESENT", "detail": "x"},
            {"finding_id": "a2x", "code": "ACUTE_SIGNAL_PRESENT", "detail": "y"},
            {"finding_id": "m1", "code": "MODEL_PROPOSED_DISPOSITION", "detail": "x"},
            {"finding_id": "r1", "code": "REQUIRED_FACT_MISSING", "detail": "x"},
            {"finding_id": "c1", "code": "CLINICAL_SAFETY_REVIEW", "detail": "x"},
        ],
        "__meta": {"artifact": {"requires_verification_findings_review": False}},
    }


def _alert_only():
    from app.features.plan_generation.domain.findings import finding_id

    return [{"finding_id": finding_id("a1", "d1"), "disposition": "acknowledged"}]


def test_an_acute_signal_finding_needs_a_decision_under_every_policy():
    with pytest.raises(DispositionsIncomplete) as refused:
        reconcile_dispositions(_result_561aa188_shape(), _alert_only())
    assert "ACUTE_SIGNAL_PRESENT" in str(refused.value)


def test_with_those_decisions_it_approves_and_records_them():
    given = _alert_only() + [
        {"finding_id": fid, "disposition": "acknowledged"} for fid in ("a1x", "a2x", "m1", "r1", "c1")
    ]
    record = reconcile_dispositions(_result_561aa188_shape(), given)
    assert {row["finding_id"] for row in record} >= {"a1x", "a2x", "m1", "r1", "c1"}
    # A bookkeeping row (quote alignment) is still not forced on the doctor.
    assert "q1" not in {row["finding_id"] for row in record}


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 20)
    return dict(candidate_hooks.HOOKS)


def _run(hooks, edit):
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        edit(value)
        return value

    pipeline = cp.CandidatePipeline(
        llm=SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": assess}),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    return asyncio.run(
        pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    )


def test_an_uncertain_current_acute_status_is_a_decision_row(hooks):
    def edit(value):
        value["current_acute_status"] = "UNCERTAIN"

    outcome = _run(hooks, edit)
    assert outcome.disposition == "PROCEED", outcome.failure
    assert outcome.safety_review["state"] == "DOCTOR_ATTENTION"
    assert any(f.get("kind") == "clinical_safety_review" for f in outcome.findings)


def test_a_normal_plan_gets_no_review_row(hooks):
    outcome = _run(hooks, lambda value: value.update(current_acute_status="NONE"))
    assert outcome.safety_review["state"] == "NORMAL"
    assert not any(f.get("kind") == "clinical_safety_review" for f in outcome.findings)


def test_a_current_status_with_only_a_dismissed_finding_still_says_why():
    record = build_safety_review(
        assessment={
            "current_acute_status": "CURRENT_UNRESOLVED",
            "disposition_reason": "current concern needs assessment",
            "acute_findings": [
                {"rule_id": "x", "state": "ABSENT", "currency": "CURRENT_UNRESOLVED", "source_ids": []}
            ],
        },
        gate_disposition="PROCEED",
    )
    assert record["state"] == "ACUTE_ACTIVATION_REVIEW"
    assert record["concerns"] and record["concerns"][0]["concern"] == "current concern needs assessment"
    assert record["integrity_codes"] == ["ACUTE_STATUS_WITHOUT_FINDING"]


def test_an_acute_review_with_no_listed_concern_escalates(hooks):
    def edit(value):
        value["current_acute_status"] = "CURRENT_UNRESOLVED"
        value["acute_findings"] = [
            {"rule_id": "acute-x", "state": "ABSENT", "currency": "CURRENT_UNRESOLVED",
             "source_ids": [value["facts"][0]["source_id"]]}
        ]

    outcome = _run(hooks, edit)
    assert outcome.safety_review["state"] == "ACUTE_ACTIVATION_REVIEW"
    # Force the E2-10 shape regardless of the concern fix above.
    outcome.artifact["safety_review"] = {**outcome.artifact["safety_review"], "concerns": []}
    generated = to_generation_outcome(outcome, "en")
    assert generated.escalation_level == "escalated"
