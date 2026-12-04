"""R4: a generated prescription the doctor must complete cannot report ready.

Generation already names an absent amount/cadence (plan_body), and delivery
refuses an unstated cadence. Approval must name the same missing prescription
before claiming the job, rather than recording an approved, undeliverable plan.
"""

import asyncio
from copy import deepcopy

import pytest

from app.features.plan_generation.application.approval_readiness import readiness
from app.features.plan_generation.application.approval_use_case import ApprovePlanUseCase
from app.features.plan_generation.application.generation_outcome import (
    COMPLETED_FOUR_LANGUAGE,
    DRAFT_INCOMPLETE,
    terminal_outcome,
)
from app.features.plan_generation.application.review_contract import build_review
from app.features.plan_generation.domain import JobNotApprovable
from tests.features.plan_generation.api import review_route_harness as harness
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import (
    _CurrentRepo,
    _decision,
    _Writer,
)

EXERCISE = "phases.0.exercises.0"
AMOUNT_FIELDS = ("sets", "reps", "hold_seconds", "duration_minutes")


def _plan():
    body = harness.plan()
    body["phases"][0]["exercises"][0]["days_per_week"] = 5
    return body


def _missing(amount, cadence):
    body = _plan()
    exercise = body["phases"][0]["exercises"][0]
    if amount:
        exercise.update({field: None for field in AMOUNT_FIELDS})
    if cadence:
        exercise.update(days_per_week=None, frequency="every day")
    return body


@pytest.mark.parametrize("amount,cadence,paths", [
    (True, False, [EXERCISE]),
    (False, True, [f"{EXERCISE}.days_per_week"]),
    (True, True, [EXERCISE, f"{EXERCISE}.days_per_week"]),
])
def test_read_and_approve_name_the_same_missing_prescription_before_any_write(amount, cadence, paths):
    repo, writer = _CurrentRepo(_missing(amount, cadence)), _Writer()
    result = repo.rec.result
    ready = readiness(status="succeeded", result=result, episode_status=None, edit_count=repo.rec.edit_count)
    assert not ready["approvable"] and not ready["ready_for_decision"]
    assert ready["blockers"][0]["reason"] == "REQUIRED_SECTION_BLANK"
    assert ready["blockers"][0]["details"] == {"paths": paths}
    review = build_review(status="succeeded", result=result, view=result, episode_status=None,
                          edit_count=repo.rec.edit_count)
    item = next(i for i in review["decision_queue"] if i["kind"] == "required_content")
    assert item["blocks_approval"] and item["targets"] == paths
    with pytest.raises(JobNotApprovable) as refused:
        asyncio.run(ApprovePlanUseCase(repo, writer).execute(
            _decision(repo, expected_edit_count=repo.rec.edit_count)))
    assert (refused.value.reason, refused.value.details) == ("REQUIRED_SECTION_BLANK", {"paths": paths})
    assert not repo.claimed and writer.written is None


@pytest.mark.parametrize("amount,cadence", [(True, False), (False, True), (True, True)])
def test_four_ready_languages_do_not_certify_an_unfinished_prescription(amount, cadence):
    result = _missing(amount, cadence)
    result["__meta"]["generation_completion"] = {"state": "complete"}
    assert terminal_outcome(result) == DRAFT_INCOMPLETE


@pytest.mark.parametrize("amount", [{"sets": 2, "reps": 8}, {"hold_seconds": 20}, {"duration_minutes": 10}])
def test_a_stated_prescription_needs_no_invented_optional_dose_fields(amount):
    result = _plan()
    result["phases"][0]["exercises"][0].update({field: None for field in AMOUNT_FIELDS})
    result["phases"][0]["exercises"][0].update(amount)
    repo, writer = _CurrentRepo(result), _Writer()
    ready = readiness(status="succeeded", result=repo.rec.result, episode_status=None, edit_count=repo.rec.edit_count)
    assert ready["approvable"]
    out = asyncio.run(ApprovePlanUseCase(repo, writer).execute(
        _decision(repo, expected_edit_count=repo.rec.edit_count)))
    assert out.status == "approved" and writer.written is not None
    result["__meta"]["generation_completion"] = {"state": "complete"}
    assert terminal_outcome(result) == COMPLETED_FOUR_LANGUAGE


def test_removing_or_completing_the_incomplete_exercise_clears_only_its_question():
    result = _missing(True, True)
    complete = deepcopy(_plan()["phases"][0]["exercises"][0])
    result["phases"][0]["exercises"].append(complete)
    result["phases"][0]["exercises"].pop(0)
    repo = _CurrentRepo(result)
    assert readiness(status="succeeded", result=repo.rec.result, episode_status=None,
                     edit_count=repo.rec.edit_count)["approvable"]
