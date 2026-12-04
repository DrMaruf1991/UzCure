"""C4: a job held for the doctor carries `result.hold = {kind, reasons}`.

The web client (P3-T6) renders each reason by its `message_key` with its
`detail`. The reasons are projected on read from the stored clinical-context
assessment, so older held records carry them too, and `detail` is only text
the assessment already shows the doctor.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.features.plan_generation.api import routes
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.application.ports import JobRecord
from app.features.plan_generation.domain.errors import ClinicalContextNeedsInput
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.unit.test_a_hold_is_only_a_clinical_question import run_under
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _read(monkeypatch, *, status, result):
    record = JobRecord(
        job_id="held-1",
        status=status,
        progress_step="assess_patient_context",
        result=result,
        error_code=None,
        error_message=None,
        created_at="2026-09-12T10:00:00Z",
        started_at=None,
        completed_at="2026-09-12T10:00:39Z",
    )

    class Repository:
        def __init__(self, db):
            pass

        async def get(self, **scope):
            return record

        async def poll_fingerprint(self, **scope):
            return (record.status, record.progress_step, None, 0)

    monkeypatch.setattr(routes, "SqlJobRepo", Repository)
    # Historical fixture has no durable clinical-stage event rows.
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.clinical_stages._projection_events",
        lambda db, job_id: [],
    )
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.clinical_stages.clinical_stages",
        lambda db, job_id, *, events=None: [],
    )
    response = asyncio.run(
        routes.get_plan_job(
            job_id="held-1",
            if_none_match=None,
            db=None,
            current_user=SimpleNamespace(id=9),
            clinic_id=4,
        )
    )
    return json.loads(response.body)


def _held_assessment():
    """A real layer-1 hold: an acute signal the assessment could not resolve."""

    def uncertain(req, value):
        value = candidate_hooks.assess(req, value)
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "UNCERTAIN", "source_ids": ["case_history"]}
        ]
        return value

    # LEGACY ROWS. Since 2026-09-30 the pipeline generates through a clinical
    # concern (safety_review.py), so no new job reaches needs_clinician_input;
    # the rows written before it still do and are still read through this API.
    # The hold is recreated here with the conversion switched off.
    from unittest import mock

    with mock.patch(
        "app.features.plan_generation.application.candidate_pipeline.is_clinical_hold",
        return_value=False,
    ):
        outcome, _ = run({**candidate_hooks.HOOKS, "assess_patient_context": uncertain})
    # NEVER-FAIL d11: a new hold is delivered as a draft carrying this same
    # assessment (doctor_draft); the legacy row is that assessment.
    assert outcome.artifact["delivery"] == "DOCTOR_DRAFT"
    return outcome.artifact["clinical_question"]


def test_a_held_job_states_its_clinical_reasons_with_corpus_keys(monkeypatch):
    assessment = _held_assessment()
    body = _read(monkeypatch, status="needs_clinician_input", result=assessment)
    assert body["outcome_kind"] == "clinical" and body["retryable"] is None
    assert body["result"]["hold"] == {
        "kind": "clinical",
        "reasons": [
            {
                "code": "acute_signal_present",
                "message_key": "prog.held.acuteSignalPresent",
                "detail": "",
            },
            {
                "code": "acute_risk_unresolved",
                "message_key": "prog.held.acuteRiskUnresolved",
                "detail": "",
            },
        ],
    }
    # Typed presentation supplies state labels, not fabricated English clinical
    # questions. The original policy findings remain explicitly available.
    result = body["result"]
    assert result["presentation_format"] == "typed_assessment/1"
    assert result["presentation_verification"] == "not_independently_verified"
    assert result["is_actionable"] is False
    assert result["source_provenance"] == {
        "kind": "original_gate_findings",
        "findings": assessment["findings"],
    }
    assert result["source_provenance"]["findings"] == [
        {
            "rule_kind": "ACUTE_SIGNAL_PRESENT",
            "subject": "acute-chest-pain",
            "detail": "state UNCERTAIN; policy requires HOLD",
            "policy_rule_id": "acute-chest-pain",
            # The bundle's grade of this finding (v2-api-contract gap 3).
            "disposition": "HOLD",
        },
        {
            "kind": "acute_risk_unresolved",
            "outcome": "HOLD",
            "detail": (
                "1 acute finding(s) unresolved: resolve with the clinician, do not spend "
                "— unresolved acute signals: acute-chest-pain"
            ),
        },
    ]


def _only_text_already_shown(body):
    """Every reason's detail is text the same response already shows the doctor."""
    shown = json.dumps(
        {key: value for key, value in body["result"].items() if key != "hold"}, ensure_ascii=False
    )
    return all(reason["detail"] in shown for reason in body["result"]["hold"]["reasons"])


def test_a_held_jobs_reasons_repeat_only_what_the_response_already_shows(monkeypatch):
    body = _read(monkeypatch, status="needs_clinician_input", result=_held_assessment())
    assert _only_text_already_shown(body)


def _laterality_conflict(req, value):
    value = candidate_hooks.assess(req, value)
    value["data_quality"]["contradictions"] = [
        {
            "kind": "laterality",
            "first_source_id": "case_history",
            "second_source_id": "imaging_report",
            "detail": "the referral says right knee, the imaging report says left",
        }
    ]
    return value


def _no_diagnosis(req, value):
    value = candidate_hooks.assess(req, value)
    value["facts"] = []
    return value


BUNDLE_BLOCKS = {
    # The engine contract's own bundle maps laterality to BLOCK.
    "contradiction": (
        lambda disposition: {"contradiction_policy": {"laterality": disposition}},
        _laterality_conflict,
        ("case_history", "imaging_report"),
        "fact_contradiction",
    ),
    "required fact": (
        lambda disposition: {
            "acute_disposition_rules": {
                **BENCH_POLICY_PAYLOAD["acute_disposition_rules"],
                "REQUIRED_FACT_MISSING": disposition,
            }
        },
        _no_diagnosis,
        ("case_history",),
        "required_fact_missing",
    ),
}


@pytest.mark.parametrize("finding", sorted(BUNDLE_BLOCKS))
def test_a_block_the_bundle_gives_a_clinical_finding_is_the_question_its_hold_asks(
    monkeypatch, finding
):
    """C4: needs_clinician_input carries the policy's clinical dispositions and
    required-patient-fact gaps. Mapped to BLOCK instead of HOLD, the same finding
    must reach the same question with its disposition kept, never a technical
    dead end (CANDIDATE_HELD:BLOCK) that reads "held for clinical review"."""
    rules, assess, source_ids, reason = BUNDLE_BLOCKS[finding]
    for mapped in ("HOLD", "BLOCK"):
        outcome = run_under(
            {**candidate_hooks.HOOKS, "assess_patient_context": assess},
            rules(mapped),
            source_ids=source_ids,
        )
        # Since 2026-09-30 the bundle's grade is kept on the generated plan's
        # review record: a policy BLOCK for a contradiction or a missing fact is
        # doctor attention, not a dead end and not an acute emergency.
        assert outcome.disposition == "PROCEED" and outcome.artifact is not None
        review = outcome.artifact["safety_review"]
        assert review["gate_disposition"] == mapped
        assert review["state"] == "DOCTOR_ATTENTION"
        assert reason.upper() in {
            str(f.get("rule_kind") or f.get("kind") or "").upper() for f in outcome.findings
        }


def test_a_hold_without_gate_findings_carries_the_requests_the_record_already_shows(monkeypatch):
    # The incumbent's hold (and any record without gate findings): one reason
    # per clinician request the same response already shows, under its code.
    requests = ["Confirm the weight-bearing restriction", "State the current blood pressure"]
    body = _read(
        monkeypatch,
        status="needs_clinician_input",
        result={
            "artifact_type": "clinical_context_assessment",
            "escalation_reasons": [{"code": "clinical_review_required"}],
            "required_clinician_inputs": requests,
        },
    )
    assert body["result"]["hold"] == {
        "kind": "clinical",
        "reasons": [
            {
                "code": "clinical_review_required",
                "message_key": "prog.held.clinicianInputRequired",
                "detail": request,
            }
            for request in requests
        ],
    }
    assert _only_text_already_shown(body)
    # Nothing the record already had is dropped.
    assert body["result"]["required_clinician_inputs"] == requests


def test_a_hold_with_nothing_to_say_still_names_its_code(monkeypatch):
    body = _read(
        monkeypatch,
        status="needs_clinician_input",
        result={
            "artifact_type": "clinical_context_assessment",
            "reason": "no_evidence_supported_phase",
        },
    )
    assert body["result"]["hold"]["reasons"] == [
        {
            "code": "no_evidence_supported_phase",
            "message_key": "prog.held.clinicianInputRequired",
            "detail": "",
        }
    ]


def test_only_a_held_job_carries_a_hold(monkeypatch):
    body = _read(monkeypatch, status="succeeded", result={"verdict": "proceed"})
    assert "hold" not in body["result"]
