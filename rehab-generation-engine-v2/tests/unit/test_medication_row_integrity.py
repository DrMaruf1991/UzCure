"""Independently refusing a field must not leave a prescription without identity."""
import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    consequential_plan_leaves, prune_plan, unverified_plan_content,
)


def body():
    return {"medication_schedule": [
        {"medication": "synthetic record A", "dose": "10 mg", "frequency": "daily",
         "instructions": "route not recorded", "evidence_pmids": ["12345678"]},
        {"medication": "synthetic record B", "dose": "20 mg", "frequency": "nightly"},
    ]}


def test_schedule_membership_is_independent_of_its_documented_components():
    plan = body()
    paths = consequential_plan_leaves(plan)
    assert "medication_schedule.0" in paths
    assert "medication_schedule.0.dose" in paths
    field_verdicts = [{"claim_path": path, "verdict": "SUPPORTED"}
                      for path in paths if path != "medication_schedule.0"]
    assert "medication_schedule.0" in unverified_plan_content(plan, field_verdicts)


@pytest.mark.parametrize("withheld", [
    ["medication_schedule.0.medication"],
    ["medication_schedule.0.medication", "medication_schedule.0.dose",
     "medication_schedule.0.frequency", "medication_schedule.0.instructions"],
])
def test_refused_medication_identity_removes_its_attributes_and_citations(withheld):
    plan = body()
    result = prune_plan(plan, withheld)
    assert result["medication_schedule"] == [plan["medication_schedule"][1]]
    assert plan["medication_schedule"][0]["medication"] == "synthetic record A"


def test_refused_schedule_membership_removes_only_that_original_row():
    plan = body()
    assert prune_plan(plan, ["medication_schedule.0"])["medication_schedule"] == [
        plan["medication_schedule"][1]
    ]


def test_refused_route_preserves_identity_and_independently_supported_dose():
    plan = body()
    result = prune_plan(plan, ["medication_schedule.0.instructions"])
    assert len(result["medication_schedule"]) == 2
    assert result["medication_schedule"][0]["instructions"] == ""
    assert result["medication_schedule"][0]["medication"] == "synthetic record A"
    assert result["medication_schedule"][0]["dose"] == "10 mg"


def test_refused_identity_and_provenance_use_the_same_original_row_indices():
    from app.features.plan_generation.application.claim_provenance_projection import _delivered_paths

    paths = _delivered_paths(body(), {"medication_schedule.0.medication"})
    assert "medication_schedule.0.dose" not in paths
    assert paths["medication_schedule.1.dose"] == "medication_schedule.0.dose"


@pytest.mark.parametrize("refused_path", ["medication_schedule.0", "medication_schedule.0.medication"])
def test_three_call_pipeline_delivers_no_orphaned_prescription(refused_path, monkeypatch):
    from tests.bench import candidate_hooks
    from tests.unit.test_october_policy_execution import run

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["medication_schedule"] = [
            {**row, "time": "", "duration": "", "dose_times": [], "notes": "",
             "instructions": row.get("instructions", ""), "evidence_pmids": []}
            for row in body()["medication_schedule"]
        ]
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == refused_path:
                row.update(verdict="CONTRADICTED", reason_codes=["CONTRADICTED"], repairable=False)
        return value

    result, _, _ = run(hooks={"author_grounded_rehabilitation_plan": author,
                             "verify_complete_artifact": verify})
    assert result.disposition == "PROCEED", result.failure
    assert result.physical_calls == 3
    assert len(result.logical_stages) == 3
    rows = result.artifact["plan"]["medication_schedule"]
    assert len(rows) == 1
    assert rows[0]["medication"] == "synthetic record B"
    assert rows[0]["dose"] == "20 mg"
    assert "medication_schedule.0" in next(
        row["withheld_content_paths"] for row in result.gates if row["gate"] == "content_authority"
    )
