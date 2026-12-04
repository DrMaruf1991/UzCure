"""The four plan sections retired on 2026-10-01 are gone from every generation contract.

Owner decision: home monitoring (`monitoring_parameters`), the doctor's notes
(`doctor_notes`), the pre-start clearance list (`pre_clearance_criteria`) and the
plan-level stop criteria with their emergency action (`emergency_stop_criteria`,
`emergency_action`) are no longer part of the plan. The model is never asked
for them: the plan entity, the author tool schema, the verify and repair
contracts and their prompts name none of them, and the contract version says
the contracts changed. The assess call keeps its REQUIRED evidence question as
an exercise-safety question, whose passages the verifier's safety slice reads.
"""

from __future__ import annotations

import json

from app.features.plan_generation.application import llm_functions as lf
from app.features.plan_generation.domain import entities

RETIRED = (
    "monitoring_parameters",
    "doctor_notes",
    "pre_clearance_criteria",
    "emergency_stop_criteria",
    "emergency_action",
)


def _contract_texts() -> dict[str, str]:
    contracts = {
        "assess": lf.FUNCTION_CONTRACTS[lf.LLMFunction.ASSESS_PATIENT_CONTEXT],
        "author": lf.FUNCTION_CONTRACTS[lf.LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN],
        "verify": lf.FUNCTION_CONTRACTS[lf.LLMFunction.VERIFY_COMPLETE_ARTIFACT],
        "repair": lf.BOUNDED_REPAIR_CONTRACT,
    }
    return {
        name: json.dumps(contract.schema, ensure_ascii=False) + "\n" + contract.system_prompt
        for name, contract in contracts.items()
    }


def test_no_author_verify_or_repair_schema_or_prompt_names_a_retired_section():
    named = {
        (name, field)
        for name, text in _contract_texts().items()
        for field in RETIRED
        if field in text
    }
    assert named == set(), sorted(named)


def test_the_plan_entity_and_its_wire_schemas_declare_none_of_them():
    assert set(RETIRED) & set(entities.GeneratedPlan.model_fields) == set()
    assert not hasattr(entities, "MonitoringParameter")
    assert not hasattr(entities, "DoctorNote")
    for schema in (lf.plan_tool_schema(), lf.delivered_plan_schema()):
        assert set(RETIRED) & set(schema["properties"]) == set()
        assert set(RETIRED) & set(schema.get("required") or []) == set()
    keys = lf.delivered_plan_schema()["properties"]["omitted_sections"]["items"]["properties"][
        "section_keys"
    ]["items"]["enum"]
    assert set(RETIRED) & set(keys) == set()


def test_no_prompt_asks_for_plan_stop_criteria_or_an_emergency_action():
    for name, text in _contract_texts().items():
        lowered = text.lower()
        for phrase in ("stop criteria", "stop criterion", "emergency action"):
            assert phrase not in lowered, (name, phrase)


def test_the_assess_call_keeps_its_safety_domain_questions():
    """B2B: the single "exercise safety" question became one question per relevant
    safety domain (stop / hold warning signs among them), whatever the disposition."""
    from app.features.plan_generation.application.candidate_pipeline import safety_query_ids

    prompt = lf.ASSESS_PATIENT_CONTEXT_PROMPT
    assert "SAFETY DOMAINS. In safety_domain_relevance write one row for EVERY safety" in prompt
    assert "for each relevant domain write exactly one evidence\nquestion" in prompt
    assert "warning signs for stopping or holding\nan exercise" in prompt
    # The verifier's safety slice is selected by the planner's own typed answer (SPEC-X5).
    assert safety_query_ids(
        {"evidence_queries": [{"query_id": "q-safety", "domain": "exercise safety", "safety_question": True}]}
    ) == {"q-safety"}


def test_the_contract_version_names_the_change():
    assert lf.CONTRACT_VERSION == "rehab-llm-functions/2.3.0"
