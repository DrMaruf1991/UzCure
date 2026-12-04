"""Executed adversaries for Opus findings1–3 and9; no live/clinical certification."""

from copy import deepcopy
import json

import pytest

from app.features.plan_generation.application.candidate_runner import c4_findings
from tests.bench import candidate_hooks
from tests.unit.test_october_policy_execution import run as base_run

ROOT = "phases.0.exercises.0"


def run(**kwargs):
    result = base_run(**kwargs)
    outcome = result[0]
    artifact = outcome.artifact or {}
    print(
        "ADVERSARY_OUTCOME="
        + json.dumps(
            {
                "disposition": outcome.disposition,
                "failure": str(outcome.failure),
                "withheld": outcome.withheld_paths,
                "proposals": artifact.get("doctor_review_proposals"),
                "exercise_rows": (artifact.get("plan") or {}).get("phases"),
                "findings": outcome.findings,
            },
            default=str,
        )
    )
    return result


@pytest.fixture(autouse=True)
def bounded_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def two_exercises(req, value):
    value = candidate_hooks.author(req, value)
    retained = deepcopy(value["plan"]["phases"][0]["exercises"][0])
    retained["notes"] = "Independent retained exercise."
    value["plan"]["phases"][0]["exercises"].append(retained)
    return value


def proposals(outcome):
    return (outcome.artifact or {}).get("doctor_review_proposals", {})


def original_paths(outcome):
    return {row.get("original_path", path) for path, row in proposals(outcome).items()}


@pytest.mark.parametrize(
    "server_detected,source_code",
    [
        (False, "SOURCE_ID_NOT_RETRIEVED"),
        (False, "source_id_not_retrieved"),
        (False, " SOURCE_ID_NOT_RETRIEVED "),
        (True, "SOURCE_ID_NOT_RETRIEVED"),
    ],
)
def test_non_verdict_source_integrity_failure_never_becomes_proposal(server_detected, source_code):
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == ROOT:
                if server_detected:
                    row.update(verdict="SUPPORTED", source_ids=["not-in-server-evidence-pack"])
                else:
                    row.update(verdict="NOT_APPLICABLE", reason_codes=[source_code])
        return value

    outcome, _, _ = run(
        hooks={
            "author_grounded_rehabilitation_plan": two_exercises,
            "verify_complete_artifact": verify,
        }
    )
    assert ROOT not in original_paths(outcome), proposals(outcome)


def test_soft_parent_cannot_hide_hard_child_refusal():
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in list(value["verdicts"]):
            if row["claim_path"] == ROOT:
                row.update(verdict="NOT_APPLICABLE", reason_codes=["POPULATION_UNESTABLISHED"])
                child = deepcopy(row)
                child.update(
                    claim_path=ROOT + ".sets", verdict="CONTRADICTED", reason_codes=["CONTRADICTED"]
                )
                value["verdicts"].append(child)
        return value

    outcome, _, _ = run(
        hooks={
            "author_grounded_rehabilitation_plan": two_exercises,
            "verify_complete_artifact": verify,
        }
    )
    assert ROOT not in original_paths(outcome), {
        "proposals": proposals(outcome),
        "withheld": outcome.withheld_paths,
    }


def test_hard_parent_cannot_leave_child_proposal_pointing_at_compacted_sibling():
    child_path = ROOT + ".notes"

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in list(value["verdicts"]):
            if row["claim_path"] == ROOT:
                row.update(verdict="CONTRADICTED", reason_codes=["CONTRADICTED"])
                child = deepcopy(row)
                child.update(
                    claim_path=child_path,
                    verdict="NOT_APPLICABLE",
                    reason_codes=["POPULATION_UNESTABLISHED"],
                )
                value["verdicts"].append(child)
        return value

    outcome, _, _ = run(
        hooks={
            "author_grounded_rehabilitation_plan": two_exercises,
            "verify_complete_artifact": verify,
        }
    )
    actionable = [
        row
        for row in c4_findings(outcome.findings)
        if row.code == "CLINICAL_PROPOSAL_AWAITING_DOCTOR" and row.claim_path == child_path
    ]
    assert not actionable, {
        "rows": [row.model_dump() for row in actionable],
        "proposals": proposals(outcome),
        "withheld": outcome.withheld_paths,
    }


def test_missing_delivered_mapping_never_falls_back_to_authored_address():
    findings = [
        {
            "kind": "clinical_proposal_awaiting_doctor",
            "paths": [ROOT],
            "subjects": {ROOT: {"text": "Removed exercise", "source": "plan"}},
            "delivered_paths": {},
        }
    ]
    rows = c4_findings(findings)
    assert not rows or rows[0].claim_path is None, [row.model_dump() for row in rows]


@pytest.mark.parametrize("reverse", [False, True])
def test_duplicate_soft_verdicts_preserve_all_review_reasons(reverse):
    expected = {"POPULATION_UNESTABLISHED", "EVIDENCE_NOT_VERIFIED"}

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in list(value["verdicts"]):
            if row["claim_path"] == ROOT:
                row.update(verdict="NOT_APPLICABLE", reason_codes=["POPULATION_UNESTABLISHED"])
                duplicate = deepcopy(row)
                duplicate.update(verdict="NOT_APPLICABLE", reason_codes=["EVIDENCE_NOT_VERIFIED"])
                value["verdicts"].append(duplicate)
        if reverse:
            value["verdicts"].reverse()
        return value

    outcome, _, _ = run(hooks={"verify_complete_artifact": verify})
    proposal = next(
        row for path, row in proposals(outcome).items() if row.get("original_path", path) == ROOT
    )
    assert expected <= set(proposal["reason_codes"]), proposal
