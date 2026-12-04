"""Reviewable draft coverage is distinct from independently supported content."""
import pytest

from app.features.plan_generation.application.recommendation_coverage import build_coverage
from app.features.plan_generation.application.approval_use_case import timeline_awaiting_doctor

PATH = "plan_metadata.total_duration_weeks"


def coverage(*, language="en", state="CLINICAL_EVIDENCE_GAP", review=True,
             path=PATH, sources=(), linked=True, reasons=True):
    timeline = {"state": "AWAITING_DOCTOR" if review else "VERIFIED", "paths": [PATH],
                "reasons": {PATH: "verify:UNSUPPORTED"} if reasons else {}}
    graph = build_coverage(
        claims=[{"claim_path": path, "text": "4", "server_leaf": True}],
        verdicts=[{"claim_path": path, "verdict": "UNSUPPORTED", "requirement_state": state,
                   "source_ids": list(sources), "associated_need_ids": ["recovery"] if linked else []}],
        candidates=[], evidence=[], assessment={}, withheld_paths=[], language=language,
        delivered_paths={path: path}, timeline_review=timeline,
        intake_needs=[{"query_id": "recovery", "declared_state": "CLINICAL_EVIDENCE_GAP", "required": True}],
    )
    return graph, timeline


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_a_timeline_draft_remains_unsupported_and_approval_stays_blocked(language):
    graph, timeline = coverage(language=language)
    row = graph["recommendations"][0]
    need = graph["intake_requirements"][0]
    assert row["state"] == need["state"] == "CLINICAL_EVIDENCE_GAP"
    assert row["verdict"] == "UNSUPPORTED" and row["sources"] == []
    assert not need["independently_supported"]
    assert not need["generation_blocked"]
    assert need["review_deferred_requirement_ids"] == [row["requirement_id"]]
    assert timeline_awaiting_doctor({"__meta": {"artifact": {"timeline": timeline}}}) == [PATH]


@pytest.mark.parametrize("kwargs", [
    {"state": "CONFLICTING_SUPPORT"}, {"state": "TECHNICAL_FAILURE"},
    {"sources": ["invented"]}, {"review": False}, {"reasons": False},
    {"path": "phases.0.exercises.0"}, {"linked": False},
])
def test_timeline_review_cannot_bypass_unrelated_conflicting_missing_or_invalid_support(kwargs):
    graph, _ = coverage(**kwargs)
    assert graph["intake_requirements"][0]["generation_blocked"]
    assert not graph["intake_requirements"][0]["independently_supported"]


def test_patient_fact_gap_keeps_its_state_and_existing_doctor_review():
    graph, _ = coverage(state="PATIENT_FACT_MISSING")
    assert graph["recommendations"][0]["state"] == "PATIENT_FACT_MISSING"
    assert graph["intake_requirements"][0]["unresolved_states"] == ["PATIENT_FACT_MISSING"]
    assert not graph["intake_requirements"][0]["generation_blocked"]
