import copy
import json
from pathlib import Path

from app.features.plan_generation.application.candidate_runner import c4_hold


def test_live_stored_hold_has_clinical_words_and_preserves_restrictions():
    rows = json.loads(
        (Path(__file__).parents[1] / "fixtures/clinical_hold_live_projection.json").read_text(
            encoding="utf-8"
        )
    )
    for row in rows:
        original = copy.deepcopy(row)
        reasons = c4_hold(row)["reasons"]
        text = " ".join(reason["detail"] for reason in reasons)
        assert "reconcile, do not spend" not in text
        assert "acute-danger taxonomy" not in text
        for finding in row["findings"]:
            if " — missing: " in finding["detail"]:
                assert finding["detail"].split(" — missing: ", 1)[1] in text
        assert row == original


def test_projection_preserves_raw_record_negation_unique_reason_and_unknown_prose():
    from app.features.plan_generation.application.clinical_hold_presentation import (
        public_clinical_assessment,
    )

    row = {
        "artifact_type": "clinical_context_assessment",
        "required_clinician_inputs": [
            "No acute-danger taxonomy rules were supplied. Do NOT load left leg until cleared; anticoagulant dose is unknown (case_history).",
            "Unfamiliar implementation phrase; retain the unique clinical question.",
        ],
        "findings": [
            {
                "kind": "required_fact_missing",
                "detail": "operator budget detail",
                "clinician_requests": [
                    "Current spinal loading restrictions",
                    "Do NOT assume clearance",
                ],
            }
        ],
    }
    original = copy.deepcopy(row)
    projected = public_clinical_assessment(row)
    assert (
        projected["required_clinician_inputs"][0]
        == "No criteria for immediate clinical danger were available. Do NOT load left leg until cleared; anticoagulant dose is unknown (case history)."
    )
    assert projected["required_clinician_inputs"][1] == row["required_clinician_inputs"][1]
    assert (
        projected["findings"][0]["detail"]
        == "Current spinal loading restrictions; Do NOT assume clearance"
    )
    assert row == original
    assert (
        public_clinical_assessment(
            {"artifact_type": "plan", "uncertainty": row["required_clinician_inputs"]}
        )["uncertainty"]
        == row["required_clinician_inputs"]
    )


def test_new_assessment_and_stored_read_share_projection_without_changing_raw_findings():
    from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome
    from app.features.plan_generation.application.candidate_runner import (
        clinical_context_assessment,
    )
    from app.features.plan_generation.api.routes import _clinical_result_view

    finding = {
        "kind": "required_fact_missing",
        "detail": "1 required fact(s) missing: reconcile, do not spend — missing: Current spinal restrictions",
        "clinician_requests": ["Current spinal restrictions"],
    }
    outcome = CandidateOutcome(disposition="HOLD", artifact=None, findings=[finding])
    result = clinical_context_assessment(outcome)
    assert result["required_clinician_inputs"] == ["Current spinal restrictions"]
    assert result["findings"] == [finding]
    public = _clinical_result_view(result)
    assert public["required_clinician_inputs"] == ["Current spinal restrictions"]
    assert c4_hold(public)["reasons"][0]["detail"] == "Current spinal restrictions"
    assert result["findings"][0]["detail"] == finding["detail"]


def test_new_model_only_hold_retains_reason_beyond_400_characters():
    from tests.bench import candidate_hooks as h
    from tests.unit.test_codex_candidate_findings_wave2_2026_09_05 import run
    from app.features.plan_generation.application.candidate_runner import (
        clinical_context_assessment,
    )

    reason = (
        "The current clinical record needs confirmation. " * 12
    ) + "Do NOT load the left leg until the surgeon confirms clearance."

    def assess(req, value):
        value = h.assess(req, value)
        value["proposed_disposition"] = "HOLD"
        value["disposition_reason"] = reason
        return value

    outcome, provider = run(assess=assess)
    assert any(f.get("detail") == reason for f in outcome.findings)
    # The whole reason reaches the doctor on the generated plan, not cut at 400.
    assert outcome.artifact["safety_review"]["reason"] == reason


def test_legacy_embedded_hold_and_missing_only_prefix_project_without_losing_state():
    from app.features.plan_generation.application.clinical_hold_presentation import (
        public_clinical_assessment,
        clinician_text,
    )

    row = {
        "artifact_type": "clinical_context_assessment",
        "disposition": "BLOCK",
        "hold": {
            "kind": "clinical",
            "reasons": [
                {
                    "code": "required_fact_missing",
                    "detail": "2 required fact(s) missing: reconcile, do not spend — missing: Do NOT load left leg; current dose unknown",
                }
            ],
        },
    }
    result = public_clinical_assessment(row)
    assert result["disposition"] == "BLOCK"
    assert result["hold"]["reasons"][0]["detail"] == "Do NOT load left leg; current dose unknown"
    assert (
        clinician_text("2 required fact(s) missing: reconcile, do not spend")
        == "Required clinical information is missing."
    )
    assert "reconcile" in row["hold"]["reasons"][0]["detail"]


def test_only_known_leading_state_framing_is_normalized():
    from app.features.plan_generation.application.clinical_hold_presentation import clinician_text

    for prefix in (
        "The assessment proposed HOLD:",
        "The assessment proposed BLOCK:",
        "HOLD:",
        "BLOCK:",
    ):
        assert (
            clinician_text(prefix + " Do NOT load left leg.")
            == "Clinical review required: Do NOT load left leg."
        )
    for value in (
        'Patient said "HOLD: my hand".',
        "Please HOLD the rail.",
        "Unknown: BLOCK: request",
    ):
        assert clinician_text(value) == value


def test_c4_composed_subject_uses_clinical_framing_after_public_view():
    from app.features.plan_generation.api.routes import _clinical_result_view

    rows = json.loads(
        (Path(__file__).parents[1] / "fixtures/clinical_hold_live_projection.json").read_text(
            encoding="utf-8"
        )
    )
    for row in rows:
        original = copy.deepcopy(row)
        public = _clinical_result_view(row)
        hold = c4_hold(public)
        proposed = next(r for r in hold["reasons"] if r["code"] == "model_proposed_disposition")
        assert proposed["detail"].startswith("Clinical review required:")
        assert not any(
            x.startswith("The assessment proposed HOLD:")
            for x in public["required_clinician_inputs"]
        )
        for finding in row["findings"]:
            if " — missing: " in finding["detail"]:
                assert finding["detail"].split(" — missing: ", 1)[1] in " ".join(
                    r["detail"] for r in hold["reasons"]
                )
        assert row == original
