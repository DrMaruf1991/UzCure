"""A plan whose required text the doctor must still write is never "completed" (R-W7-1; Astra live w56: 3ca82bca
"a DOCTOR_DRAFT presented as complete").

On the one delivery path a phase name or goal verification withheld is delivered blank for the doctor to write, and
approval refuses it blank (approval_use_case._blank_required_leaves). The persisted outcome reads the same single
definition: such a plan is `draft_incomplete`, even when its four presentations were READY when the run ended.
"""
from app.features.plan_generation.application.generation_outcome import (
    COMPLETED_FOUR_LANGUAGE,
    DRAFT_INCOMPLETE,
    terminal_outcome,
)
from tests.features.plan_generation.api import review_route_harness as harness


def _result(goal):
    body = harness.plan()
    body["phases"][0]["goal"] = goal
    body["verdict"] = "caution"
    return {**body, "__meta": {"generation_completion": {"state": "complete"}}}


def test_a_complete_plan_is_completed():
    assert terminal_outcome(_result("Reduce pain")) == COMPLETED_FOUR_LANGUAGE


def test_a_blank_required_phase_text_is_an_incomplete_draft():
    assert terminal_outcome(_result("")) == DRAFT_INCOMPLETE
