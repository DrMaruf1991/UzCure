"""Presentation orthography may not rewrite source evidence at the worker boundary."""
import pytest

from app.core.uzbek_orthography import normalise_uzbek_latin_tree
from app.features.plan_generation.application.ports import GenerationOutcome
from app.features.plan_generation.domain.entities import (
    Actions, CaseFact, DietPlan, Exercise, GeneratedPlan, Phase, PlanMetadata,
)
from app.features.plan_generation.jobs.worker import _outcome_to_result
from app.features.plan_generation.api.routes import operator_free_result


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-Cyrl"])
def test_verbatim_source_survives_worker_and_doctor_projection(language):
    quote = "Synthetic o‘rin; ma'lumot. Original punctuation must survive."
    plan = GeneratedPlan(
        plan_metadata=PlanMetadata(patient_name="Fixture", patient_id="0", diagnosis_short="fixture",
                                   start_date="2026-10-01", post_discharge_cap_weeks=0, post_discharge_note=""),
        phases=[Phase(phase_number=1, phase_name="o‘rin", duration="1-2", goal="fixture",
                      exercises=[Exercise(name="Fixture movement")])],
        diet_plan=DietPlan(), output_language=language,
        actions=Actions(approve_button="Approve", edit_button="Edit", reject_button="Reject"),
        case_facts=[CaseFact(category="functional_status", source_quote=quote)],
    )
    outcome = GenerationOutcome(plan=plan, llm_input_tokens=0, llm_output_tokens=0,
                                 llm_cache_read_tokens=0, llm_latency_ms=0,
                                 estimated_cost_usd=0, ai_suggested_exercise_count=0)
    result = _outcome_to_result(outcome)
    doctor = operator_free_result(result)
    assert result["case_facts"][0]["source_quote"] == quote
    assert doctor["case_facts"][0]["source_quote"] == quote
    assert plan.case_facts[0].source_quote == quote
    assert result["phases"][0]["phase_name"] == ("oʻrin" if language == "uz" else "o‘rin")


def test_nested_source_fields_are_verbatim_while_authored_prose_is_normalized():
    original = {"nested": [{"source_quote": "o‘rin", "source_text": "ma'lumot",
                            "display_text": "o‘rin"}]}
    result = normalise_uzbek_latin_tree(original)
    assert result["nested"][0] == {"source_quote": "o‘rin", "source_text": "ma'lumot", "display_text": "oʻrin"}
    assert original["nested"][0]["display_text"] == "o‘rin"
