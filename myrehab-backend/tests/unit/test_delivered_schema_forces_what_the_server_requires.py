"""The delivered schema forces every section the server refuses to deliver without.

Staging job 546234ed (2026-09-05): layer 2 authored for 136 seconds; the
server then refused the plan for required sections the tool schema had not
required, so a forced-tool provider could return the refused shape legally. A
contract that can be satisfied and then refused is two contracts.

Since 2026-10-01 the plan-level stop criteria and emergency action are retired:
the server requires neither and the schema declares neither, so a plan that
omits them is not refused by either half.
"""
from __future__ import annotations

from jsonschema import Draft202012Validator

from app.features.plan_generation.application.candidate_pipeline import (
    NON_EMPTY_PLAN_SECTIONS,
    REQUIRED_PLAN_SCALARS,
    validate_plan_body,
)
from app.features.plan_generation.application.llm_functions import delivered_plan_schema
from tests.bench.schema_double import synthesise


def test_the_schema_refuses_the_shape_the_server_refuses():
    schema = delivered_plan_schema()
    plan = synthesise(schema)
    plan["safety_alerts"] = []
    errors = {e.absolute_path[0] for e in Draft202012Validator(schema).iter_errors(plan) if e.absolute_path}
    assert "safety_alerts" in errors


def test_a_minimal_schema_instance_passes_the_server_body_check_on_those_sections():
    plan = synthesise(delivered_plan_schema())
    problems = validate_plan_body(plan)
    for key in (*REQUIRED_PLAN_SCALARS, *NON_EMPTY_PLAN_SECTIONS):
        assert not any(problem.startswith(f"plan.{key} ") for problem in problems), (key, problems)


def test_the_retired_sections_are_required_by_neither_half():
    plan = synthesise(delivered_plan_schema())
    for retired in ("emergency_action", "emergency_stop_criteria"):
        assert retired not in plan
        assert retired not in REQUIRED_PLAN_SCALARS and retired not in NON_EMPTY_PLAN_SECTIONS
    assert not any("emergency" in problem for problem in validate_plan_body(plan))
