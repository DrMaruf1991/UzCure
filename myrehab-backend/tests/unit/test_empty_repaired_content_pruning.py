"""Captured RU96dc repair emptied a section before its NOT_APPLICABLE recheck."""

import copy
import json
from pathlib import Path

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    consequential_plan_leaves,
    prune_plan,
)
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


def captured():
    return json.loads(
        (Path(__file__).resolve().parents[1] / "fixtures/ru_96dc_empty_repair.json").read_text(
            encoding="utf-8"
        )
    )


def test_captured_empty_repair_is_a_noop_while_real_refusal_is_removed():
    evidence = captured()
    plan = evidence["recheck_plan"]
    original = copy.deepcopy(plan)
    assert evidence["repair_patch"]["plan_value_json"] == "[]"
    assert evidence["recheck_refusals"][0]["verdict"] == "NOT_APPLICABLE"
    assert "drug_interactions" not in consequential_plan_leaves(plan)
    result = prune_plan(plan, [row["claim_path"] for row in evidence["recheck_refusals"]])
    assert result["drug_interactions"] == []
    assert result["reassessment"] == plan["reassessment"][:2] + plan["reassessment"][3:]
    assert plan == original


@pytest.mark.parametrize(
    "section,value",
    [
        ("drug_interactions", []),
        ("nutrition", {}),
        ("abstention_reason", ""),
        ("reassessment", None),
    ],
)
def test_empty_clinical_units_can_be_withheld_without_inventing_content(section, value):
    plan = {section: value, "patient_education": ["Retain this."]}
    assert section not in consequential_plan_leaves(plan)
    assert prune_plan(plan, [section]) == plan


@pytest.mark.parametrize(
    "path", ["unknown", "plan_metadata.patient_name", "phases", "reassessment"]
)
def test_empty_noop_does_not_grant_unknown_identity_or_nonempty_parent_authority(path):
    plan = {
        "plan_metadata": {"patient_name": ""},
        "phases": [{"phase_name": "phase", "exercises": []}],
        "reassessment": ["First", "Second"],
    }
    with pytest.raises(ValueError, match="server-enumerated"):
        prune_plan(plan, [path])


@pytest.mark.parametrize("verdict", ["NOT_APPLICABLE", "UNSUPPORTED", "SUPPORTED"])
def test_independently_rechecked_empty_section_does_not_crash_or_save_other_refused_prose(
    monkeypatch, verdict
):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["drug_interactions"] = [
            {
                "title": "Review medication",
                "description": "A draft medication consideration.",
                "severity": "Caution",
            }
        ]
        value["plan"]["reassessment"] = [
            "Keep first observation.",
            "Keep second observation.",
            "Unverified follow-up.",
        ]
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] in {"drug_interactions", "reassessment.2"}:
                row.update(
                    verdict="UNSUPPORTED", repairable=True, reason_codes=["EVIDENCE_NOT_ENTAILING"]
                )
        return value

    def repair(req, value):
        value = candidate_hooks.repair(req, value)
        for patch in value["patches"]:
            path = patch["claim_path"]
            patch.update(
                action="REPLACE",
                plan_value_json="[]"
                if path == "drug_interactions"
                else json.dumps("Unverified revised follow-up."),
                provenance={
                    "channel": "DERIVED_STRUCTURE",
                    "derivation_rule_id": "server:plan-leaf",
                },
            )
        return value

    def recheck(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "drug_interactions":
                row.update(verdict=verdict, repairable=False, reason_codes=["EMPTY_STRUCTURE"])
            if row["claim_path"] == "reassessment.2":
                row.update(
                    verdict="INSUFFICIENT_INFORMATION",
                    repairable=False,
                    reason_codes=["MISSING_FACT_UNVERIFIED"],
                )
        return value

    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": author,
            "verify_complete_artifact": verify,
            "repair_rejected_artifact_paths": repair,
            "recheck_repaired_artifact_paths": recheck,
        }
    )
    assert outcome.disposition == "PROCEED"
    assert outcome.artifact["plan"]["drug_interactions"] == []
    assert outcome.artifact["plan"]["reassessment"] == [
        "Keep first observation.",
        "Keep second observation.",
    ]
    assert "reassessment.2" in outcome.withheld_paths
    assert {"kind": "content_withheld", "path": "reassessment.2"} in outcome.availability_notices
    if verdict != "SUPPORTED":
        assert {
            "kind": "content_withheld",
            "path": "drug_interactions",
        } in outcome.availability_notices
    assert len(provider.calls) == 5
    assert len(outcome.logical_stages) == 3
    assert outcome.repair_used
