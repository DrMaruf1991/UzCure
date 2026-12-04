"""F2 — the evidence ledger records REAL grounding, including registry-guideline
provenance (evidence_source + GRADE), not only PMIDs. A guideline-cited registry
plan must no longer be recorded as unique_pmid_count=0 / grounding_evidence=[]."""

from __future__ import annotations

from app.features.plan_generation.infrastructure.ledger_writer import build_grounding_summary
from app.features.plan_generation.domain.entities import (
    Actions,
    ClaimProvenance,
    DietPlan,
    Exercise,
    GeneratedPlan,
    Phase,
    PlanMetadata,
)


def _plan(exercises: list[Exercise]) -> GeneratedPlan:
    return GeneratedPlan(
        plan_metadata=PlanMetadata(
            patient_name="X",
            patient_id="1",
            diagnosis_short="knee",
            start_date="2026-07-14",
            total_duration_weeks=4,
            total_duration_days=28,
            reward_day="Mon",
            post_discharge_cap_weeks=4,
            post_discharge_note="x",
        ),
        phases=[
            Phase(phase_number=1, phase_name="P1", duration="4w", goal="g", exercises=exercises)
        ],
        diet_plan=DietPlan(),
        actions=Actions(approve_button="A", edit_button="E", reject_button="R"),
    )


def test_registry_guideline_grounding_is_recorded():
    ex = Exercise(
        name="Quad Set",
        exercise_id="KNEE_MENISC_QUAD_SET_001",
        evidence_source="ESSKA 2016",
        evidence_level="B",
    )
    summary = build_grounding_summary(_plan([ex]))
    assert summary["guideline_grounded_count"] == 1
    assert summary["grounding_evidence"] == [
        {
            "element": "exercise",
            "ref": "KNEE_MENISC_QUAD_SET_001",
            "guideline": "ESSKA 2016",
            "grade": "B",
        }
    ]
    # No PMIDs here — but the plan is NOT recorded as ungrounded.
    assert summary["unique_pmid_count"] == 0
    assert summary["grounding_evidence"], "guideline-cited plan must not be recorded as ungrounded"


def test_pmid_grounding_takes_precedence_over_guideline():
    ex = Exercise(
        name="Invented Move",
        exercise_id=None,
        evidence_pmids=["37811518"],
        evidence_source="",
        evidence_level="",
    )
    summary = build_grounding_summary(_plan([ex]))
    assert summary["unique_pmid_count"] == 1
    assert summary["unique_pmids"] == ["37811518"]
    assert summary["guideline_grounded_count"] == 0
    assert summary["grounding_evidence"][0]["pmids"] == ["37811518"]


def test_mixed_plan_counts_both_kinds():
    exs = [
        Exercise(name="Reg", exercise_id="R1", evidence_source="AHA/ASA 2019", evidence_level="A"),
        Exercise(name="Inv", exercise_id=None, evidence_pmids=["29993119"]),
    ]
    summary = build_grounding_summary(_plan(exs))
    assert summary["unique_pmid_count"] == 1
    assert summary["guideline_grounded_count"] == 1
    assert len(summary["grounding_evidence"]) == 2


def test_truly_ungrounded_plan_is_empty():
    ex = Exercise(name="Bare", exercise_id=None)
    summary = build_grounding_summary(_plan([ex]))
    assert summary["unique_pmid_count"] == 0
    assert summary["guideline_grounded_count"] == 0
    assert summary["grounding_evidence"] == []


def test_verified_nonexercise_claim_provenance_is_recorded():
    plan = _plan([Exercise(name="Registry exercise", exercise_id="R1")])
    plan.claim_provenance = [
        ClaimProvenance(
            claim_path="phases.0.goal",
            claim_text="Restore safe walking tolerance.",
            evidence_pmids=["12345678"],
            applicability="applicable",
            conflict_status="clear",
            freshness_status="current",
        )
    ]

    summary = build_grounding_summary(plan)

    row = summary["grounding_evidence"][0]
    assert row["element"] == "clinical_claim"
    assert row["ref"] == "phases.0.goal"
    assert row["pmids"] == ["12345678"]
    assert row["claim_text_sha256"]
    assert summary["unique_pmids"] == ["12345678"]


def test_ledger_provider_is_not_hardcoded_to_anthropic():
    import inspect

    from app.features.plan_generation.infrastructure import ledger_writer

    source = inspect.getsource(ledger_writer.build_ledger_entry)
    assert 'llm_provider="anthropic"' not in source
    assert "outcome.llm_provider" in source
