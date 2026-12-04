from copy import deepcopy

from app.features.plan_generation.application.claim_provenance_projection import (
    preserve_unchanged_claim_provenance,
    project_claim_provenance,
)


def fixture():
    return dict(
        authored_plan={"safety_alerts": ["Rejected", "Retained"]},
        delivered_plan={"safety_alerts": ["Retained"]},
        content_withheld_paths={"safety_alerts.0"},
        statements=[
            {
                "claim_path": "safety_alerts.1",
                "server_leaf": True,
                "text": 'Plan leaf as authored: "Retained"',
                "support": [
                    {
                        "support_state": "SUPPORTED",
                        "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": "123"},
                    },
                ],
            }
        ],
        verdicts=[{"claim_path": "safety_alerts.1", "verdict": "SUPPORTED", "source_ids": ["123"]}],
        evidence_pack=[{"pmid": "123"}],
    )


def test_original_indices_map_after_prune_and_no_clinical_text_is_generated():
    rows = project_claim_provenance(**fixture())
    assert len(rows) == 1
    assert rows[0] == dict(
        claim_path="safety_alerts.0",
        claim_text="Retained",
        grounding_source="external_evidence",
        evidence_pmids=["123"],
        # An evidence-only claim is bound to no case fact (O1, 2026-10-09).
        patient_fact_ids=[],
        applicability="applicable",
        conflict_status="clear",
        freshness_status="unknown",
    )


def test_unverified_membership_and_synthetic_server_provenance_are_not_evidence():
    args = fixture()
    args["verdicts"][0]["source_ids"] = []
    assert project_claim_provenance(**args) == []
    args = fixture()
    args["statements"][0]["support"][0]["provenance"] = {
        "channel": "DERIVED_STRUCTURE",
        "derivation_rule_id": "server:plan-leaf",
    }
    assert project_claim_provenance(**args) == []


def test_conflicting_duplicate_verdict_and_post_verification_changes_fail_closed():
    args = fixture()
    args["verdicts"].append({"claim_path": "safety_alerts.1", "verdict": "UNSUPPORTED"})
    assert project_claim_provenance(**args) == []
    args = fixture()
    args["delivered_plan"]["safety_alerts"][0] = "Changed after verification"
    assert project_claim_provenance(**args) == []


def test_nested_pruning_preserves_identity_and_rejected_sibling_is_never_projected():
    args = fixture()
    args.update(
        authored_plan={"phases": [{"warnings": ["Reject", "Keep"]}]},
        delivered_plan={"phases": [{"warnings": ["Keep"]}]},
        content_withheld_paths={"phases.0.warnings.0"},
    )
    args["statements"][0]["claim_path"] = "phases.0.warnings.1"
    args["statements"][0]["text"] = 'Plan leaf as authored: "Keep"'
    args["verdicts"][0]["claim_path"] = "phases.0.warnings.1"
    removed = deepcopy(args["statements"][0])
    removed["claim_path"] = "phases.0.warnings.0"
    args["statements"].append(removed)
    args["verdicts"].append(
        {"claim_path": removed["claim_path"], "verdict": "SUPPORTED", "source_ids": ["123"]}
    )
    rows = project_claim_provenance(**args)
    assert [(row["claim_path"], row["claim_text"]) for row in rows] == [
        ("phases.0.warnings.0", "Keep")
    ]


def test_source_membership_does_not_leak_unrelated_articles_or_untrusted_support():
    args = fixture()
    args["evidence_pack"].append({"pmid": "456"})
    args["verdicts"][0]["source_ids"].append("456")
    assert project_claim_provenance(**args)[0]["evidence_pmids"] == ["123"]
    args["statements"][0]["support"][0]["support_state"] = "UNSUPPORTED"
    assert project_claim_provenance(**args) == []


def test_case_only_statements_and_exercise_registry_provenance_do_not_masquerade_as_plan_claims():
    args = fixture()
    args["statements"][0]["server_leaf"] = False
    assert project_claim_provenance(**args) == []
    args = fixture()
    args["statements"].append(deepcopy(args["statements"][0]))
    assert project_claim_provenance(**args) == []
    args = fixture()
    args.update(
        authored_plan={"phases": [{"exercises": ["Exercise"]}]},
        delivered_plan={"phases": [{"exercises": ["Exercise"]}]},
        content_withheld_paths=set(),
    )
    args["statements"][0]["claim_path"] = "phases.0.exercises.0"
    args["verdicts"][0]["claim_path"] = "phases.0.exercises.0"
    assert project_claim_provenance(**args) == []


def test_joint_context_requires_bound_fact_and_numeric_membership_is_not_enough():
    args = fixture()
    args["statements"][0]["support"].append(
        {
            "support_state": "SUPPORTED",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "fact-1"},
        }
    )
    args["patient_fact_ids"] = ["fact-1"]
    args["verdicts"][0]["source_ids"].append("fact-1")
    assert project_claim_provenance(**args)[0]["grounding_source"] == "patient_context_and_evidence"
    args["evidence_pack"] = []
    rows = project_claim_provenance(**args)
    assert rows[0]["grounding_source"] == "patient_context"
    assert rows[0]["evidence_pmids"] == []


def test_doctor_edits_ignore_forged_rows_and_invalidate_changed_or_reordered_lists():
    stored = {
        "summary": "Same",
        "safety_alerts": ["First", "Second"],
        "claim_provenance": [
            {"claim_path": "summary", "claim_text": "Same"},
            {"claim_path": "safety_alerts.0", "claim_text": "First"},
        ],
    }
    edited = deepcopy(stored)
    edited["claim_provenance"] = [{"claim_path": "summary", "evidence_pmids": ["999"]}]
    edited["safety_alerts"] = ["Second", "First"]
    preserve_unchanged_claim_provenance(stored, edited)
    assert edited["claim_provenance"] == [stored["claim_provenance"][0]]
    edited["summary"] = "Changed"
    preserve_unchanged_claim_provenance(stored, edited)
    assert edited["claim_provenance"] == []


def test_real_edit_use_case_drops_stale_claim_and_never_reinstates_client_evidence():
    from tests.unit.test_candidate_delivery_path_edit import _edit, _plan

    stored = _plan()
    stored["claim_provenance"] = [
        dict(
            claim_path="uncertainty.0",
            claim_text=stored["uncertainty"][0],
            grounding_source="external_evidence",
            evidence_pmids=["123"],
            applicability="uncertain",
            conflict_status="unchecked",
            freshness_status="unknown",
        ),
        dict(
            claim_path="plan_metadata.diagnosis_short",
            claim_text=stored["plan_metadata"]["diagnosis_short"],
            grounding_source="patient_context",
            evidence_pmids=[],
            applicability="uncertain",
            conflict_status="unchecked",
            freshness_status="unknown",
        ),
    ]
    edited = deepcopy(stored)
    edited["uncertainty"][0] = "Doctor's revised wording"
    written = _edit(stored, edited)
    assert written["claim_provenance"] == [stored["claim_provenance"][1]]
    # Sending back the original clinical text and evidence does not re-verify it.
    restored = deepcopy(written)
    restored["uncertainty"][0] = stored["uncertainty"][0]
    restored["claim_provenance"] = stored["claim_provenance"]
    assert _edit(written, restored)["claim_provenance"] == [stored["claim_provenance"][1]]


def test_server_question_must_bind_the_exact_verified_value():
    args = fixture()
    args["authored_plan"]["safety_alerts"][1] = "Replacement"
    args["delivered_plan"]["safety_alerts"][0] = "Replacement"
    assert project_claim_provenance(**args) == []


def test_edit_cannot_preserve_stale_text_or_ambiguous_duplicate_rows():
    stored = {
        "summary": "Exact",
        "claim_provenance": [{"claim_path": "summary", "claim_text": "Stale"}],
    }
    edited = deepcopy(stored)
    preserve_unchanged_claim_provenance(stored, edited)
    assert edited["claim_provenance"] == []
    stored["claim_provenance"] = [
        {"claim_path": "summary", "claim_text": "Exact", "evidence_pmids": ["123"]},
        {"claim_path": "summary", "claim_text": "Exact", "evidence_pmids": ["456"]},
    ]
    preserve_unchanged_claim_provenance(stored, edited)
    assert edited["claim_provenance"] == []
