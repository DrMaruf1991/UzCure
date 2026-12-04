"""Canonical identity and explicit media survive alongside verified external work.

The September 12 per-phase minimum overextended the zero-exercise safeguard;
the current user contract and runtime policy permit verified external fallback.
"""
from __future__ import annotations

import pytest

from app.features.plan_generation.application.candidate_pipeline import registry_binding_problems
from app.services.generation_episode import public_failure
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

BOUND = {"name": "a", "origin": "registry", "exercise_id": "BENCH-EX-0000", "media_state": "available"}
AUTHORED = {"name": "b", "origin": "ai_suggested", "exercise_id": None, "media_state": "unavailable"}


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _plan(*phases, verdict="proceed"):
    return {"verdict": verdict, "phases": [{"exercises": list(exercises)} for exercises in phases]}


def test_a_bound_exercise_in_every_phase_passes_beside_an_authored_one():
    assert registry_binding_problems(_plan([BOUND, AUTHORED], [BOUND])) == []


def test_a_phase_with_only_authored_exercises_has_explicit_valid_identity():
    assert registry_binding_problems(_plan([BOUND], [AUTHORED])) == []


def test_a_plan_with_no_exercise_is_refused():
    assert registry_binding_problems(_plan([], [])) == ["the plan prescribes no exercise"]


def test_every_exercise_states_its_media():
    silent = {key: value for key, value in BOUND.items() if key != "media_state"}
    assert registry_binding_problems(_plan([silent])) == [
        "phases.0.exercises.0 states no media_state"
    ]


def test_an_abstaining_plan_is_not_graded_here():
    assert registry_binding_problems(_plan([], verdict="insufficient_information")) == []


def test_a_caution_plan_is_graded_like_proceed():
    assert registry_binding_problems(_plan([AUTHORED], verdict="caution")) == []


def test_an_empty_registry_id_counts_as_unbound():
    empty_id = {**BOUND, "exercise_id": ""}
    assert registry_binding_problems(_plan([empty_id])) == [
        "phases.0.exercises.0 has inconsistent exercise identity"
    ]


def test_a_missing_verdict_is_graded_not_exempted():
    """Fail closed (review Important-adjacent minor): only the author's own
    abstention is exempt; a plan with no verdict at all is not."""
    plan = {"phases": [{"exercises": [{**AUTHORED, "origin": "forged"}]}]}
    assert registry_binding_problems(plan) == ["phases.0.exercises.0 has inconsistent exercise identity"]


def test_an_independently_verified_external_plan_reaches_doctor_review():
    def unbound(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["phases"][0]["exercises"][0].pop("exercise_id", None)
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": unbound})
    assert outcome.disposition == "PROCEED"
    assert outcome.artifact["approval_state"] == "AWAITING_DOCTOR_REVIEW"
    assert outcome.artifact["plan"]["phases"][0]["exercises"][0]["origin"] == "ai_suggested"


def test_the_job_record_calls_it_technical_and_retryable():
    assert public_failure("failed", "CANDIDATE_TECHNICAL_FAILURE:registry_binding_missing") == (
        "technical",
        True,
    )


def test_pruning_the_bound_exercise_leaves_the_phase_unbound():
    """Ruling 2 (review Important 1): pruning, not the author, is what leaves
    phase 0 with no registry-bound exercise. Verifies the check runs on the
    FINAL body -- after pruning -- not on what the author wrote."""

    def author(req, value):
        value = candidate_hooks.author(req, value)
        exercises = value["plan"]["phases"][0]["exercises"]
        exercises.append(
            {k: v for k, v in exercises[0].items() if k != "exercise_id"} | {"name": "movement 1"}
        )
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "phases.0.exercises.0":
                row.update(verdict="UNSUPPORTED", repairable=False, reason_codes=["probe"])
        return value

    outcome, _ = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": author,
            "verify_complete_artifact": verify,
        }
    )
    # CONTRACT CHANGED 2026-09-29 (staging jobs 00bdaa68, f877d26c): a
    # registry-bound exercise with a registry-supported dose that the verifier
    # could not support (UNSUPPORTED / INSUFFICIENT_INFORMATION / no verdict)
    # is delivered as a DRAFT with the author's advisory prose withheld, and
    # approval waits for the doctor's confirmation; it is no longer removed.
    # A refuted exercise (CONTRADICTED, mismatches, policy, not applicable),
    # an out-of-range dose, or a model-authored exercise is withheld as before.
    assert outcome.disposition == "PROCEED" and outcome.failure is None
    assert "phases.0.exercises.0" in outcome.artifact["exercise_drafts"]
    assert "phases.0.exercises.0" not in outcome.withheld_paths
    exercises = outcome.artifact["plan"]["phases"][0]["exercises"]
    assert len(exercises) == 2
    assert exercises[0].get("exercise_id") and exercises[1]["origin"] == "ai_suggested"


def test_script_withholding_the_bound_exercise_leaves_the_phase_unbound():
    """Ruling 2 (review Important 1): P1-T8's script withholding, not the
    author, is what leaves the phase with no registry-bound exercise -- a
    Russian plan whose bound exercise carries a Latin note."""
    from tests.unit.test_one_wrong_script_field_never_fails_a_plan import _author_with, _run

    def mutate(value):
        phase = value["plan"]["phases"][0]
        extra = {k: v for k, v in phase["exercises"][0].items() if k != "exercise_id"}
        phase["exercises"].append(extra)
        # A lowercase Latin prose note on the BOUND exercise of a Russian plan:
        # P1-T8 withholds the whole exercise for the wrong script.
        phase["exercises"][0]["notes"] = "rest between sets as needed"

    outcome, _ = _run(_author_with(mutate))
    finding = next(
        (f for f in outcome.findings if f.get("kind") == "wrong_output_script_withheld"), {}
    )
    assert finding.get("exercises_withheld") == ["phases.0.exercises.0"]
    assert outcome.disposition == "PROCEED" and outcome.failure is None
    exercises = outcome.artifact["plan"]["phases"][0]["exercises"]
    assert len(exercises) == 1 and exercises[0]["origin"] == "ai_suggested"
