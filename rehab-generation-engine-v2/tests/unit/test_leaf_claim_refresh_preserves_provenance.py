"""Refreshing repaired plan values must not replace evidence with self-citation."""
import json

from app.features.plan_generation.application.candidate_pipeline import (
    CandidatePipeline,
    with_plan_leaf_claims,
)


def test_refresh_keeps_original_citation_and_reads_current_value():
    plan = {"phases": [{"phase_number": 1, "goal": "Original synthetic goal"}]}
    authored = [{"claim_path": "phases.0.goal", "text": "Original supported claim",
                 "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": "12345"}}]
    original = with_plan_leaf_claims(authored, plan)
    plan["phases"][0]["goal"] = "Changed synthetic goal"
    refreshed = with_plan_leaf_claims(original, plan)
    assert refreshed[0]["support"] == original[0]["support"]
    assert refreshed[0]["text"] == "Plan leaf as authored: " + json.dumps(plan["phases"][0]["goal"])
    assert "12345" in CandidatePipeline._cited_identifiers(plan, refreshed)
    assert with_plan_leaf_claims(refreshed, plan) == refreshed


def test_refresh_retains_original_and_repair_provenance_without_duplication():
    plan = {"phases": [{"phase_number": 1, "goal": "Changed synthetic goal"}]}
    repaired = [{"claim_path": "phases.0.goal", "text": "Replacement supported claim",
                 "server_leaf": True, "support_state": "SUPPORTED",
                 "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "fact-2"},
                 "support": [{"text": "Original claim", "support_state": None,
                              "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": "12345"}}]}]
    refreshed = with_plan_leaf_claims(repaired, plan)
    assert [row["provenance"] for row in refreshed[0]["support"]] == [
        {"channel": "GENERAL_EVIDENCE", "pmid": "12345"},
        {"channel": "PATIENT_FACT", "patient_fact_id": "fact-2"},
    ]
    assert with_plan_leaf_claims(refreshed, plan) == refreshed


def test_nested_author_support_is_not_duplicated_on_refresh():
    plan = {"phases": [{"phase_number": 1, "goal": "Original synthetic goal"}]}
    statements = [{"claim_path": "phases.0.goal.detail", "text": "Supporting fact",
                   "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "fact-1"}}]
    original = with_plan_leaf_claims(statements, plan)
    refreshed = with_plan_leaf_claims(original, plan)
    assert refreshed == original
