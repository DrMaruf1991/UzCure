"""OM-80: the assessment schema had no stage, symptom or rehabilitation-needs field.

Live audit A §4 measured plan-level goals on 0/0/0/1 plans and an assessment
that could not say where in recovery the patient is or what the rehabilitation
must address. In v2 each has its own grounded field in Call 1's schema:

- stage: `progression_need` (owner decision PL-2, 86a4caf): whether the case
  needs a phased progression, each phase's purpose, the reason, and the source
  ids that ground it;
- rehabilitation needs: `retrieval_needs` (SPEC-ORCHESTRATOR, 1a8ac2e): each
  documented exercise need of this patient, with the facts it comes from;
- symptoms and function: case facts under their IPS categories
  (`functional_status`, `patient_story`), required on every assessment;
- goals: plan-level goals are disclosed when the plan has none (9ec0f3f,
  tests/unit/test_empty_plan_goals_are_disclosed.py).
"""

from __future__ import annotations

from app.features.plan_generation.application import llm_functions as lf


def _schema():
    return lf.PATIENT_CONTEXT_ASSESSMENT_SCHEMA


def test_stage_is_a_grounded_field():
    stage = _schema()["properties"]["progression_need"]
    assert {"phased", "phases", "reason", "source_ids"} <= set(stage["required"])
    assert stage["properties"]["source_ids"]["minItems"] == 1


def test_rehabilitation_needs_are_a_field_traced_to_the_facts():
    needs = _schema()["properties"]["retrieval_needs"]["items"]
    assert {"need_id", "query", "origin_ids"} <= set(needs["required"])


def test_symptoms_and_function_are_fact_categories_on_every_assessment():
    schema = _schema()
    assert "facts" in schema["required"]
    category = schema["properties"]["facts"]["items"]["properties"]["category"]
    assert {"functional_status", "patient_story"} <= set(category["enum"])
