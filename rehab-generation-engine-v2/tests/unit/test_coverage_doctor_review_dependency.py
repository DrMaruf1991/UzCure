"""Reviewable draft coverage is distinct from independently supported content."""
import pytest

from app.features.plan_generation.application.recommendation_coverage import build_coverage
from app.features.plan_generation.application.approval_use_case import timeline_awaiting_doctor

PATH = "plan_metadata.total_duration_weeks"


def coverage(*, language="en", state="CLINICAL_EVIDENCE_GAP", review=True,
             path=PATH, sources=(), linked=True, reasons=True, withheld=()):
    timeline = {"state": "AWAITING_DOCTOR" if review else "VERIFIED", "paths": [PATH],
                "reasons": {PATH: "verify:UNSUPPORTED"} if reasons else {}}
    graph = build_coverage(
        claims=[{"claim_path": path, "text": "4", "server_leaf": True}],
        verdicts=[{"claim_path": path, "verdict": "UNSUPPORTED", "requirement_state": state,
                   "source_ids": list(sources), "associated_need_ids": ["recovery"] if linked else []}],
        candidates=[], evidence=[], assessment={}, withheld_paths=list(withheld), language=language,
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
    assert not need["doctor_decision_required"]
    assert need["review_deferred_requirement_ids"] == [row["requirement_id"]]
    assert timeline_awaiting_doctor({"__meta": {"artifact": {"timeline": timeline}}}) == [PATH]


@pytest.mark.parametrize("kwargs", [
    {"state": "CONFLICTING_SUPPORT"}, {"state": "TECHNICAL_FAILURE"},
    {"sources": ["invented"]}, {"review": False}, {"reasons": False},
    {"path": "phases.0.exercises.0"}, {"linked": False},
])
def test_timeline_review_cannot_bypass_unrelated_conflicting_missing_or_invalid_support(kwargs):
    graph, _ = coverage(**kwargs)
    assert graph["intake_requirements"][0]["doctor_decision_required"]
    assert not graph["intake_requirements"][0]["independently_supported"]


def test_patient_fact_gap_keeps_its_state_and_existing_doctor_review():
    graph, _ = coverage(state="PATIENT_FACT_MISSING")
    assert graph["recommendations"][0]["state"] == "PATIENT_FACT_MISSING"
    assert graph["intake_requirements"][0]["unresolved_states"] == ["PATIENT_FACT_MISSING"]
    assert not graph["intake_requirements"][0]["doctor_decision_required"]


def test_a_withheld_row_never_requires_a_second_decision_beside_supported_content():
    """EV-5 (staging a0ec0a4d): the only gap row on the need was content the
    verifier refused and withheld; 22 supported claims covered the need."""
    exercise = "phases.0.exercises.0"
    goal = "goals.0"
    graph = build_coverage(
        claims=[{"claim_path": exercise, "text": "e", "server_leaf": True},
                {"claim_path": goal, "text": "g", "server_leaf": True}],
        verdicts=[
            {"claim_path": exercise, "verdict": "NOT_APPLICABLE", "requirement_state": "CLINICAL_EVIDENCE_GAP",
             "source_ids": [], "associated_need_ids": ["recovery"]},
            {"claim_path": goal, "verdict": "SUPPORTED", "requirement_state": "SUPPORTED",
             "source_ids": ["f1"], "associated_need_ids": ["recovery"]},
        ],
        candidates=[], evidence=[], assessment={"facts": [{"fact_id": "f1", "source_id": "case"}]},
        withheld_paths=[exercise], language="en", delivered_paths={goal: goal},
        intake_needs=[{"query_id": "recovery", "declared_state": "SUPPORTED", "required": True}],
    )
    need = graph["intake_requirements"][0]
    assert need["withheld_requirement_ids"] and need["doctor_decision_requirement_ids"] == []
    assert not need["doctor_decision_required"]


def test_a_need_whose_only_linked_content_was_withheld_is_a_doctor_decision():
    graph, _ = coverage(path="phases.0.exercises.0", withheld=["phases.0.exercises.0"])
    need = graph["intake_requirements"][0]
    assert need["doctor_decision_required"]
    assert need["doctor_decision_requirement_ids"] == []
