"""Sanity smoke test — fixtures load and ports compose without errors."""

from __future__ import annotations


def test_golden_cases_loaded(golden_cases):
    assert isinstance(golden_cases, list)
    assert len(golden_cases) >= 20


def test_sample_command_valid(sample_command):
    assert sample_command.doctor_id == 1
    assert sample_command.case_history_text


def test_sample_plan_validates_against_domain(sample_plan_payload):
    from app.features.plan_generation.domain import GeneratedPlan

    plan = GeneratedPlan.model_validate(sample_plan_payload)
    assert len(plan.phases) >= 1
    assert plan.actions.approve_button
