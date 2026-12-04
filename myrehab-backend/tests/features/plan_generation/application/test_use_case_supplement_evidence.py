"""V4 — supplement-domain evidence grounding.

Supplement recommendations (now nested in diet_plan.supplements) are grounded in
retrieved evidence with the SAME hard chain as exercises and medications: the LLM
may cite ONLY PMIDs the retriever returned, citations are re-verified at NCBI, and
a grounded supplement left with no verifiable PMID fails the generation closed.

Because supplements are LLM *outputs* with no pre-LLM signal (unlike drugs, which
come from PatientSnapshot.known_medications) and retrieval runs pre-LLM, supplement
evidence is condition-driven and retrieved on the registry-miss trigger (like
exercise) — NOT name-driven (like drugs). These tests lock that contract.
"""

from __future__ import annotations


from app.features.plan_generation.domain.entities import (
    DietPlan,
    GeneratedPlan,
    Phase,
    Supplement,
)
from app.features.plan_generation.application.llm_functions import plan_tool_schema


def _plan_with_supplements(supps):
    return GeneratedPlan.model_construct(
        phases=[Phase.model_construct(exercises=[])],
        medication_schedule=[],
        diet_plan=DietPlan(supplements=supps),
    )


# ── entity + schema + public API ───────────────────────────────────────────


def test_supplement_carries_evidence_pmids():
    s = Supplement(
        name="Vit D", reason="x", frequency="daily", duration="3m", evidence_pmids=["111"]
    )
    assert s.evidence_pmids == ["111"]
    assert Supplement(name="x", reason="r", frequency="f", duration="d").evidence_pmids == []


def test_schema_supplement_has_optional_evidence_pmids():
    item = plan_tool_schema()["properties"]["diet_plan"]["properties"]["supplements"][
        "items"
    ]
    assert "evidence_pmids" in item["properties"]
    assert item["properties"]["evidence_pmids"]["type"] == "array"
    assert "evidence_pmids" not in item["required"]


def test_supplement_evidence_survives_the_clinician_api_projection():
    plan = _plan_with_supplements(
        [Supplement(name="Iron", reason="x", frequency="d", duration="m", evidence_pmids=["S1"])]
    )
    raw = plan.to_api_dict()
    assert raw["diet_plan"]["supplements"][0]["evidence_pmids"] == ["S1"]
    assert raw["diet_plan"]["supplements"][0]["name"] == "Iron"
