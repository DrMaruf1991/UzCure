"""Runtime reproductions from the bounded independent follow-up review."""

import copy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import dispatch_budget
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.dispatch_budget import CandidateJobBudgetBoundary
from tests.bench import candidate_hooks
from tests.unit.test_candidate_durable_recovery import (
    MemoryCheckpoint,
    SequenceProvider,
    no_sleep,
    request,
    response,
)
from tests.unit.test_candidate_final_plan_contract import run


def test_continuation_wall_budget_uses_original_age_not_new_lease():
    from datetime import datetime, timedelta, timezone
    from app.features.plan_generation.jobs.recovery_budget import wall_seconds_remaining

    now = datetime(2026, 9, 6, tzinfo=timezone.utc)
    assert wall_seconds_remaining(now - timedelta(seconds=2600), now=now) == 100
    assert wall_seconds_remaining(now - timedelta(seconds=2701), now=now) == -1
    assert wall_seconds_remaining(None, now=now) == 0


def test_local_budget_boundary_has_its_own_forensic_failure_kind():
    def pause(req, value):
        raise CandidateJobBudgetBoundary("controlled local boundary")

    outcome, _ = run({**candidate_hooks.HOOKS, "assess_patient_context": pause})
    assert outcome.failure == "job_budget_boundary"
    assert outcome.technical_failure["code"] == "CANDIDATE_JOB_BUDGET_BOUNDARY"
    assert outcome.calls == []


def test_two_refused_exercises_are_never_presented_as_verified(monkeypatch):
    """Was: a partial typed repair gets one independent scoped recheck. Under the
    three-call contract neither refused exercise is repaired or re-verified: both
    stay out of the verified plan (a refused registry exercise is the doctor's
    draft, gated before approval), after one verification request."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    verifier_requests = []
    rejected = {"phases.0.exercises.0", "phases.0.exercises.1"}

    def author(req, value):
        result = candidate_hooks.author(req, value)
        exercises = result["plan"]["phases"][0]["exercises"]
        assert len(exercises) == 1
        exercises.append(copy.deepcopy(exercises[0]))
        return result

    def verify(req, value):
        verifier_requests.append(req)
        result = candidate_hooks.verify(req, value)
        for row in result["verdicts"]:
            if row["claim_path"] in rejected:
                row.update(verdict="REGISTRY_MISMATCH", repairable=True, reason_codes=["fixture_mismatch"])
        return result

    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": author,
            "verify_complete_artifact": verify,
        }
    )
    assert len(verifier_requests) == 1
    assert outcome.repaired_paths == []
    assert len(outcome.logical_stages) == 3
    assert outcome.physical_calls == 3
    assert not any(g["gate"] == "recheck" for g in outcome.gates)
    unverified = set(outcome.withheld_paths) | set((outcome.artifact or {}).get("exercise_drafts") or {})
    assert rejected <= unverified, (outcome.withheld_paths, outcome.exercise_drafts)


@pytest.mark.asyncio
async def test_internal_lease_refusal_resumes_original_envelope_without_spending_recovery_attempt(
    monkeypatch,
):
    monkeypatch.setattr(dispatch_budget, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    checkpoint = MemoryCheckpoint()
    inner = SequenceProvider(
        CandidateJobBudgetBoundary("controlled pre-dispatch refusal"), response()
    )
    original = request()
    with pytest.raises(CandidateJobBudgetBoundary):
        await CandidateRecoveryProvider(
            inner, checkpoint, sleep=no_sleep, job_deadline_monotonic=1200
        ).call_with_tool(original)
    resumed = CandidateRecoveryProvider(
        inner, checkpoint, sleep=no_sleep, job_deadline_monotonic=1600
    )
    answer = await resumed.call_with_tool(original)
    assert answer.tool_input == response().tool_input
    first, second = inner.requests
    assert replace(first, job_deadline_monotonic=None) == replace(
        second, job_deadline_monotonic=None
    )
    state = next(iter(checkpoint.entries.values()))
    assert state["attempts"] == 1
    assert state["state"] == "complete"


@pytest.mark.asyncio
async def test_multiple_local_refusals_cannot_exhaust_model_recovery_without_a_dispatch(
    monkeypatch,
):
    monkeypatch.setattr(dispatch_budget, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    checkpoint = MemoryCheckpoint()
    inner = SequenceProvider(
        *[CandidateJobBudgetBoundary("un-dispatched fixture") for _ in range(3)], response()
    )
    for _ in range(3):
        with pytest.raises(CandidateJobBudgetBoundary):
            await CandidateRecoveryProvider(
                inner, checkpoint, sleep=no_sleep, job_deadline_monotonic=1800
            ).call_with_tool(request())
    answer = await CandidateRecoveryProvider(
        inner, checkpoint, sleep=no_sleep, job_deadline_monotonic=1800
    ).call_with_tool(request())
    assert answer.tool_input == response().tool_input
    assert all(req.routing_tier == "economy" and req.deadline_s == 120 for req in inner.requests)
