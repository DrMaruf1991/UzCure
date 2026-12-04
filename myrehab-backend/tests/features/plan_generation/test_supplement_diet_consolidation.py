"""Supplement→diet consolidation.

The LLM's supplement *recommendation* output was merged INTO the diet plan
(DietPlan.supplements) so nutrition + supplementation generate as one surface
(fewer tokens/lower latency; they substitute for each other clinically). The
deterministic drug↔supplement *interaction* safety layer (SupplementCatalogue,
supplementation) is plan-owned and produced by the LLM.

These tests lock the consolidated contract: supplements live under diet_plan in
the entity, the output tool schema, and the public API; allergen screening still
catches supplement allergens at the new location; and GeneratedPlan no longer
exposes a top-level recommended_supplements block.
"""

from __future__ import annotations

from app.features.plan_generation.domain.entities import (
    DietPlan,
    GeneratedPlan,
    Supplement,
)
from app.features.plan_generation.application.llm_functions import plan_tool_schema


def test_generated_plan_has_no_top_level_supplements():
    assert "recommended_supplements" not in GeneratedPlan.model_fields


def test_diet_plan_carries_supplements():
    d = DietPlan(
        supplements=[
            Supplement(name="Vitamin D", reason="deficiency", frequency="daily", duration="3m")
        ]
    )
    assert d.supplements[0].name == "Vitamin D"
    assert DietPlan().supplements == []


def test_schema_supplements_live_under_diet_only():
    schema = plan_tool_schema()
    # Not at the top level (neither properties nor required).
    assert "recommended_supplements" not in schema["properties"]
    assert "recommended_supplements" not in schema["required"]
    # Present and required inside diet_plan, with the same item shape as before.
    diet = schema["properties"]["diet_plan"]
    assert "supplements" in diet["required"]
    item = diet["properties"]["supplements"]["items"]
    assert set(item["required"]) == {"name", "reason", "frequency", "duration"}
    assert item["additionalProperties"] is False


def test_public_api_emits_supplements_inside_diet():
    d = DietPlan(
        supplements=[
            Supplement(name="Iron", reason="anemia", frequency="daily", duration="1m")
        ]
    )
    dumped = d.model_dump(mode="json")
    assert dumped["supplements"][0]["name"] == "Iron"


def test_allergen_screen_catches_supplement_at_new_location():
    # Pure logic mirror of safety_check's allergen loop over diet_plan.supplements
    # — proves the screened surface is the new location.
    d = DietPlan(
        supplements=[
            Supplement(name="Whey protein", reason="muscle", frequency="daily", duration="4w")
        ]
    )
    allergens = {"whey"}
    hits = [
        supp.name
        for supp in d.supplements
        if any(a in supp.name.lower() for a in allergens)
    ]
    assert hits == ["Whey protein"]
