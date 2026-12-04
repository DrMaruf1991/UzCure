"""Verification that empties a phase's only exercise asks the doctor; it does not
fail the paid run.

LEDGER HX L-06 / B-16 / E-03 / E-11 / CB§12 (staging af3a16cb $0.589, 7ae85628;
16 of 222 jobs, $9.85). When verification or the bounded repair removed a
phase's only exercise (a refuted exercise, REGISTRY_MISMATCH after a repair
dropped its id, an unoffered id), `validate_plan_body` reported "exercises is
empty" and the run ended CLAIM_UNVERIFIED after all three logical calls had
been paid for: the verified safety sections, goals and timeline were thrown
away over the one item the doctor could have replaced.

Root: plan_body.validate_plan_body treated a verification-emptied phase like
an author that wrote none, and entities.Phase.exercises (min_length=1) made
the delivered body unrepresentable. Now an AUTHOR that writes no exercise is
still refused before verification (the wire schema keeps minItems 1), while a
phase VERIFICATION emptied is delivered empty with a doctor-action finding,
and approval refuses until every phase has an exercise.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.approval_use_case import _blank_required_leaves
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.application.llm_functions import plan_tool_schema
from tests.bench import candidate_hooks
from tests.unit.test_a_refused_registry_exercise_is_a_doctor_draft_not_a_lost_plan import (
    _three_registry_exercises,
)
from tests.unit.test_candidate_final_plan_contract import run

EXERCISES = ("phases.0.exercises.0", "phases.0.exercises.1", "phases.0.exercises.2")


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _refute_every_exercise(req, value):
    value = candidate_hooks.verify(req, value)
    for row in value["verdicts"]:
        if row["claim_path"] in EXERCISES:
            row.update(verdict="CONTRADICTED", repairable=False, reason_codes=["PATIENT_FACT_MISMATCH"])
    return value


def test_a_phase_whose_only_exercises_were_refuted_is_delivered_for_the_doctor():
    outcome, provider = run({**candidate_hooks.HOOKS,
                             "author_grounded_rehabilitation_plan": _three_registry_exercises,
                             "verify_complete_artifact": _refute_every_exercise})
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert outcome.artifact["plan"]["phases"][0]["exercises"] == []
    asks = [f for f in outcome.findings if f.get("kind") == "phase_exercises_awaiting_doctor"]
    assert asks and asks[0]["paths"] == ["phases.0.exercises"]
    assert set(EXERCISES) <= set(outcome.withheld_paths)
    assert "phases.0.exercises" in _blank_required_leaves(outcome.artifact["plan"])
    # The worker's conversion delivers it, with the doctor's question on it.
    delivered = to_generation_outcome(outcome, "en")
    codes = {finding.code for finding in delivered.plan.findings}
    assert "PHASE_EXERCISES_AWAITING_DOCTOR" in codes


def test_the_author_is_still_required_to_write_an_exercise_per_phase():
    phase = plan_tool_schema()["properties"]["phases"]["items"]
    assert phase["properties"]["exercises"]["minItems"] == 1
