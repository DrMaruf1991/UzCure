"""Every settled job states its typed terminal outcome, persisted with its result.

REWRITTEN 2026-10-11 (ROOT-LEDGER S2). This file pinned the earlier contract: an
outcome re-derived by each reader (`completed / technical_stop / clinical_question /
held`), `None` for a settled row whose result was not a plan, and "completed" for a
verified plan whatever its four languages. That contract was the defect: on staging
job 61560468 (a provider quota stop) was announced "plan ready", the job list carried
no outcome at all, and the timing said `objective_met` while `four_language_slo_met`
was false (staging-probes/S2-engine/before.txt). The invariant now:

- the outcome is one of completed_four_language / draft_incomplete / stopped_technical
  for EVERY settled row (never None: an unreadable result is a draft, never a plan);
- completed_four_language needs a verified plan AND its four presentations complete;
- a technical cause is stopped_technical whatever projection was saved with it;
- the frozen classifier the v1218 backfill uses agrees with the live derivation.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.features.plan_generation.application import doctor_draft as dd
from app.features.plan_generation.application.generation_outcome import (
    COMPLETED_FOUR_LANGUAGE,
    DRAFT_INCOMPLETE,
    STOPPED_TECHNICAL,
    TERMINAL_OUTCOMES,
    generation_outcome,
    terminal_outcome,
)

TECHNICAL = sorted(c for c in dd.DRAFT_CAUSES if dd.is_technical_cause(c))
CLINICAL = sorted(set(dd.DRAFT_CAUSES) - set(TECHNICAL))
ROOT = Path(__file__).resolve().parents[2]


def _frozen():
    path = ROOT / "alembic" / "frozen" / "generation_outcome_20261011.py"
    spec = importlib.util.spec_from_file_location("frozen_generation_outcome_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _draft_result(cause):
    return {"verdict": dd._VERDICT_BY_CAUSE.get(cause, "insufficient_information"), "phases": [],
            "__meta": {"safety": {"doctor_draft": {"cause": cause}}}}


def _plan(state):
    from tests.features.plan_generation.api.review_route_harness import plan

    body = plan(verdict="caution")
    if state is not None:
        body["__meta"]["generation_completion"] = {"state": state}
    return body


@pytest.mark.parametrize("cause", TECHNICAL)
def test_a_technical_draft_is_stopped_technical_whatever_it_was_saved_with(cause):
    assert generation_outcome("succeeded", _draft_result(cause)) == STOPPED_TECHNICAL
    assert dd.draft_outcome(cause) == STOPPED_TECHNICAL


@pytest.mark.parametrize("cause", CLINICAL)
def test_a_clinical_or_evidence_draft_is_an_incomplete_draft(cause):
    assert generation_outcome("succeeded", _draft_result(cause)) == DRAFT_INCOMPLETE
    assert dd.draft_outcome(cause) == DRAFT_INCOMPLETE


def test_only_a_plan_with_four_complete_languages_is_completed():
    assert generation_outcome("succeeded", _plan("complete")) == COMPLETED_FOUR_LANGUAGE
    assert generation_outcome("approved", _plan("complete")) == COMPLETED_FOUR_LANGUAGE
    # A verified plan whose presentations were incomplete (L1, 4/4 staging plans) is a draft.
    assert generation_outcome("succeeded", _plan("incomplete")) == DRAFT_INCOMPLETE
    assert generation_outcome("succeeded", _plan(None)) == DRAFT_INCOMPLETE


def test_an_unsettled_job_has_no_outcome_and_a_settled_one_always_has_one():
    for status in ("queued", "running", "needs_clinician_input", "failed", "cancelled"):
        assert generation_outcome(status, _plan("complete")) is None
    assert set(TERMINAL_OUTCOMES) == {COMPLETED_FOUR_LANGUAGE, DRAFT_INCOMPLETE, STOPPED_TECHNICAL}


@pytest.mark.parametrize("result", [None, {}, {"phases": []}, {"phases": None},
    {"phases": [None]}, {"phases": [{}]}, {"verdict": "proceed", "phases": [{}]},
    {"verdict": "technical_interruption", "phases": [{}]}, {"__meta": {"safety": "invalid"}}])
def test_persistence_without_a_plan_is_a_draft_never_a_completed_plan(result):
    assert generation_outcome("succeeded", result) == DRAFT_INCOMPLETE


@pytest.mark.parametrize("recorded", ["completed", "completed_four_language", "clinical_question", "unrecognized"])
def test_a_recorded_projection_cannot_override_a_technical_cause(recorded):
    result = _draft_result(TECHNICAL[0])
    result["__meta"]["safety"]["doctor_draft"]["outcome"] = recorded
    result["__meta"]["generation_completion"] = {"state": "complete"}
    assert generation_outcome("succeeded", result) == STOPPED_TECHNICAL


def test_the_backfill_classifier_agrees_with_the_live_derivation():
    frozen = _frozen()
    shapes = [None, {}, {"phases": [{}]}, {"verdict": "proceed", "phases": [{}]},
              _plan("complete"), _plan("incomplete"), _plan(None), _plan("unavailable")]
    shapes += [_draft_result(cause) for cause in sorted(dd.DRAFT_CAUSES)]
    shapes += [{"verdict": "technical_interruption", "phases": [],
                "__meta": {"safety": {"doctor_draft": {"cause": "UNKNOWN_CAUSE"}}}}]
    for result in shapes:
        assert frozen.terminal_outcome(result) == terminal_outcome(result), result
    # The frozen copy's non-technical causes are exactly the live ones.
    assert frozen._NON_TECHNICAL_CAUSES == set(CLINICAL)
    assert set(frozen.SETTLED_STATUSES) == {"succeeded", "approving", "approved", "rejected"}


def test_only_writers_derive_the_outcome_and_every_success_write_persists_it():
    """The class cannot come back silently: a reader that re-derives the outcome from
    the result, or a success write that stores a result without its outcome, fails here."""
    import ast
    import re

    app = ROOT / "app"
    writers = {
        "app/features/plan_generation/application/generation_outcome.py",
        "app/features/plan_generation/infrastructure/job_repo.py",
        "app/features/plan_generation/jobs/worker.py",
    }
    derive = re.compile(r"\b(generation_outcome|terminal_outcome)\(")
    readers = sorted(
        str(path.relative_to(ROOT)).replace("\\", "/")
        for path in app.rglob("*.py")
        if derive.search(path.read_text(encoding="utf-8"))
        and str(path.relative_to(ROOT)).replace("\\", "/") not in writers
    )
    assert readers == [], f"read PlanGenerationJob.outcome instead of re-deriving it: {readers}"

    unpersisted = []
    for path in app.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Dict):
                continue
            keys = {k.value for k in node.keys if isinstance(k, ast.Constant)}
            status = next((v for k, v in zip(node.keys, node.values)
                           if isinstance(k, ast.Constant) and k.value == "status"), None)
            if ("result_json" in keys and isinstance(status, ast.Constant)
                    and status.value == "succeeded" and "outcome" not in keys):
                unpersisted.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert unpersisted == [], f"a success write stores a result without its outcome: {unpersisted}"
