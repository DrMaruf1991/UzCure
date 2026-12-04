"""Every verification finding carries the disposition the engine graded it with, and its severity (gap 3).

Before (v2-api-contract audit): the pipeline's findings carry `outcome` (PROCEED,
DOCTOR_ATTENTION, HOLD, BLOCK, TECHNICAL_FAILURE) and the policy engine grades each
gate finding by the bundle (policy/engine.py evaluate_*), but
candidate_runner.c4_findings built PlanFinding rows without it, engine.Finding.as_dict
dropped the per-finding grade, and alert_severity.annotate_alert_severity annotated
safety_alerts, drug_interactions, escalation_reasons and the acute review, never
`findings`. The review screen had no severity for any finding.

After: a PlanFinding row carries `outcome` (the engine's own value) and the doctor's
read adds `alert_severity` from it. No clinical table: the grade is the bundle's
(policy engine) or the pipeline's own outcome; the display scale is alert_severity's.
"""

from __future__ import annotations

from app.features.plan_generation.application.alert_severity import (
    annotate_alert_severity,
    strip_alert_severity,
)
from app.features.plan_generation.application.candidate_runner import c4_findings
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.features.plan_generation.policy.engine import evaluate

BUNDLE = bundle_from_payload(
    {
        "policy_version": "test/1",
        "effective_date": "2026-10-05",
        "approved_by": "test",
        "schema_version": "rehab-policy-bundle/1.0.0",
        "required_patient_facts": ["functional_status"],
        "contradiction_policy": {"laterality": "HOLD", "default": "PROCEED"},
        "acute_disposition_rules": {"REQUIRED_FACT_MISSING": "HOLD"},
    }
)


def _gate(**inputs):
    return evaluate(BUNDLE, provider="openai", **inputs)


def test_the_policy_engine_states_the_grade_of_each_finding():
    gate = _gate(
        present_fact_categories=[],
        contradictions=[
            {"kind": "laterality", "first_source_id": "case_history", "second_source_id": "p360"},
            {"kind": "timing", "first_source_id": "case_history", "second_source_id": "p360"},
            {"kind": "timing", "first_source_id": "p360", "second_source_id": "p360"},
        ],
    )
    graded = {(row["rule_kind"], row["subject"]): row.get("disposition") for row in (f.as_dict() for f in gate.findings)}
    assert graded == {
        ("REQUIRED_FACT_MISSING", "functional_status"): "HOLD",
        ("FACT_CONTRADICTION", "laterality"): "HOLD",
        ("FACT_CONTRADICTION", "timing"): "PROCEED",
        ("FACT_INTERNALLY_INCONSISTENT_SOURCE", "timing"): "PROCEED",
        # The bundle configures no privacy policy for this provider: dispatch blocked.
        ("PRIVACY_FIELD_NOT_ALLOWED", "openai"): "BLOCK",
    }


def test_an_ungradeable_acute_signal_is_graded_at_least_hold():
    gate = _gate(acute_findings=[{"rule_id": "", "state": "PRESENT"}, {"rule_id": "not_in_taxonomy", "state": "UNCERTAIN"}])
    acute = [f.as_dict()["disposition"] for f in gate.findings if f.rule_kind == "ACUTE_SIGNAL_PRESENT"]
    assert acute == ["HOLD", "HOLD"]


def test_a_finding_row_keeps_the_outcome_the_pipeline_gave_it():
    rows = c4_findings(
        [
            {"kind": "clinical_document_not_attached", "outcome": "DOCTOR_ATTENTION", "detail": "2 documents"},
            {"kind": "unverified_claims_withheld", "outcome": "PROCEED", "detail": "x", "paths": ["phases.0.goal"]},
            *(f.as_dict() for f in _gate(present_fact_categories=[]).findings),
        ]
    )
    assert [(row.code, row.outcome) for row in rows] == [
        ("CLINICAL_DOCUMENT_NOT_ATTACHED", "DOCTOR_ATTENTION"),
        ("UNVERIFIED_CLAIMS_WITHHELD", "PROCEED"),
        ("REQUIRED_FACT_MISSING", "HOLD"),
        ("PRIVACY_FIELD_NOT_ALLOWED", "BLOCK"),
    ]


def test_the_doctors_read_states_a_severity_on_every_finding():
    rows = [
        {"finding_id": "a", "code": "REQUIRED_FACT_MISSING", "outcome": "HOLD"},
        {"finding_id": "b", "code": "MODEL_PROPOSED_DISPOSITION", "outcome": "BLOCK"},
        {"finding_id": "c", "code": "CLINICAL_DOCUMENT_NOT_ATTACHED", "outcome": "DOCTOR_ATTENTION"},
        {"finding_id": "d", "code": "UNVERIFIED_CLAIMS_WITHHELD", "outcome": "PROCEED"},
        {"finding_id": "e", "code": "EVIDENCE_SOURCE_UNREACHABLE", "outcome": "TECHNICAL_FAILURE"},
        # An acute signal the bundle let proceed is still an acute concern (owner rule: red),
        # as the acute review's concerns already are (alert_severity._review_severity).
        {"finding_id": "f", "code": "ACUTE_SIGNAL_PRESENT", "outcome": "PROCEED"},
        # A row stored before rows carried their outcome is never shown as no alert.
        {"finding_id": "g", "code": "DOMAIN_POSSIBLY_MISSING"},
    ]
    read = annotate_alert_severity({"findings": rows})
    # REWRITTEN 2026-10-11 (root G-A, alert_severity.py:52-57): a PROCEED row
    # (d) is the plan's record, never an amber alarm (minimum safety layer).
    assert {row["finding_id"]: row["alert_severity"] for row in read["findings"]} == {
        "a": "critical", "b": "critical", "c": "attention", "d": "none",
        "e": "attention", "f": "critical", "g": "attention",
    }


def test_an_edit_never_stores_the_read_severity():
    read = annotate_alert_severity({"findings": [{"finding_id": "a", "code": "X", "outcome": "HOLD"}]})
    assert "alert_severity" not in strip_alert_severity(read)["findings"][0]


def test_the_model_proposed_hold_carries_its_disposition_into_the_row():
    from app.features.plan_generation.application import candidate_pipeline

    source = __import__("inspect").getsource(candidate_pipeline)
    # Both places that record the first call's own HOLD/BLOCK as a finding name
    # it as the finding's disposition, so its row is graded by what was proposed.
    assert source.count('"rule_kind": "MODEL_PROPOSED_DISPOSITION"') == 2
    assert source.count('"disposition": proposed_hold') == 2


def test_the_job_read_route_serves_each_finding_with_its_outcome_and_severity(monkeypatch):
    from tests.features.plan_generation.api import review_route_harness as harness

    client, factory = harness.build(monkeypatch)
    rows = [
        {"finding_id": "f1", "code": "REQUIRED_FACT_MISSING", "message_key": "finding.REQUIRED_FACT_MISSING", "outcome": "HOLD"},
        {"finding_id": "f2", "code": "CLINICAL_DOCUMENT_NOT_ATTACHED", "message_key": "finding.CLINICAL_DOCUMENT_NOT_ATTACHED", "outcome": "DOCTOR_ATTENTION"},
    ]
    harness.add_job(factory, job_id="graded", result=harness.plan(findings=rows))
    served = client.get("/api/plans/jobs/graded").json()["result"]["findings"]
    assert [(row["finding_id"], row["outcome"], row["alert_severity"]) for row in served] == [
        ("f1", "HOLD", "critical"),
        ("f2", "DOCTOR_ATTENTION", "attention"),
    ]
