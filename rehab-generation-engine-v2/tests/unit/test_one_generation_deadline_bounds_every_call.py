"""One 240 s attempt deadline (decision D-1; was 180 s), on one clock, bounds every provider call;
a rejected claim is withheld for the doctor, never a lost plan.

EXACTLY THREE PAID CALLS (owner, 2026-10-09): the repair and the recheck below
no longer exist, so root 2 has its contract form - a VERIFY rejection is
withheld (never repaired, so nothing is left unfinished), and a call that times
out is the stage's one call: the job ends typed as a doctor draft, never a
second request. Root 1 holds for the three calls.

Staging job b3f751d6 (en, build 3408e583, same tree as origin/main aceec82d):
assess 11 s, author 35 s, verify 31 s, repair 12 s, then the independent
recheck was issued with the verifier's own per-stage deadline
(`stage_deadline("verify_complete_artifact", "en")` = ceil(89 x 1.4) = 125 s)
although 91 s of a 180 s promise remained. It aborted at 125 s and the job
failed PROVIDER_TIMEOUT at 225 s: the verified plan was lost.

Two roots, both reproduced here against origin/main:

1. NO GENERATION DEADLINE EXISTED. `budget_for(..., remaining_job_seconds=)`
   was never passed by any caller; every call got its stage constant, and the
   only wall bound was the worker lease (the sum of three worst-case stage
   deadlines, ~700 s).
2. A REPAIR OR RECHECK THAT DID NOT FINISH FAILED THE JOB. Only a
   PHYSICAL_CALL_CAP_REACHED refusal of the repair was tolerated; a timed-out
   repair or recheck propagated as LayerCallFailed and `run()` stopped the job
   TECHNICAL_FAILURE, although both calls are optional: without them the
   rejected (or repaired-but-unverified) paths are simply withheld.

Offline bench only; the clock is `dispatch_budget.time`, advanced by the hooks
by the latencies b3f751d6 recorded.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import dispatch_budget
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_final_plan_contract import CASE, run

SAFETY = "safety_alerts"


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _reject_safety_once():
    rounds = {"n": 0}

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds["n"] += 1
        if rounds["n"] == 1:
            for row in value["verdicts"]:
                if row["claim_path"] == SAFETY:
                    row.update(verdict="UNSUPPORTED", repairable=True, reason_codes=["NO_SOURCE"],
                               repair_instruction="Limit the action to what the record supports.")
        return value

    return verify


def _times_out(req, value):
    raise TimeoutError(f"{req.generation_stage} exceeded its deadline")


# -- root 2, contract form: nothing optional is left to time out --


def test_a_verifier_rejection_is_withheld_for_the_doctor_and_the_plan_delivered():
    """Was: a recheck (or repair) that times out delivers the plan with the
    claim withheld. The claim is withheld at VERIFY; no later call exists."""
    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": _reject_safety_once()})
    stages = [c.stage for c in provider.calls]
    assert stages == ["assess_patient_context", "author_grounded_rehabilitation_plan",
                      "verify_complete_artifact"], stages
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.artifact is not None
    # Never presented as verified: withheld, for the doctor.
    assert SAFETY not in outcome.repaired_paths and SAFETY in outcome.withheld_paths
    assert not outcome.artifact["plan"][SAFETY]
    assert outcome.artifact["safety_awaiting_doctor"][SAFETY]["verified"] is False
    assert any(f.get("kind") == "safety_section_awaiting_doctor" for f in outcome.findings), outcome.findings


def test_a_verification_that_times_out_ends_typed_as_a_draft_with_no_second_call():
    """The timed-out VERIFY was the stage's one call: nothing re-sends it, no
    authored content is presented as verified, and the job ends now as a doctor
    draft naming the failed AI request (doctor_draft.resolution)."""
    from app.features.plan_generation.application.doctor_draft import resolution
    from app.features.plan_generation.policy.failure_policy import DOCTOR_DRAFT
    from tests.never_fail_support import no_authored_content

    attempts = []

    def verify(req, value):
        attempts.append(req)
        return _times_out(req, value)

    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    assert len(attempts) == 1
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "llm_timeout"
    assert no_authored_content(outcome.artifact)
    assert outcome.paid_call_failed
    assert resolution(outcome) == DOCTOR_DRAFT


# -- root 1: every call is cut to what remains of one deadline --


class _Clock:
    def __init__(self, start: float) -> None:
        self.now = start

    def monotonic(self) -> float:
        return self.now


def _run_on_clock(monkeypatch, hooks, *, elapsed: dict[str, float]):
    """Run the pipeline with a generation deadline; each call advances the clock
    by the latency b3f751d6 recorded for its stage, and records its deadline."""
    from app.features.plan_generation.application.dispatch_budget import GENERATION_DEADLINE_SECONDS

    clock = _Clock(1000.0)
    monkeypatch.setattr(dispatch_budget, "time", SimpleNamespace(monotonic=clock.monotonic))
    deadline = clock.now + GENERATION_DEADLINE_SECONDS
    seen: list[tuple[str, float, float]] = []

    def timed(stage, hook):
        def call(req, value):
            seen.append((stage, clock.now, float(req.deadline_s)))
            clock.now += elapsed.get(stage, 0.0)
            return hook(req, value)
        return call

    wrapped = {stage: timed(stage, hook) for stage, hook in hooks.items()}
    provider = SchemaDrivenProvider(hooks=wrapped)

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep, generation_deadline_monotonic=deadline),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
        generation_deadline_monotonic=deadline,
    )
    outcome = asyncio.run(pipe.run(case_text=CASE, target_language="en", source_ids=["case_history"]))
    return outcome, seen, deadline


B3F751D6 = {
    "assess_patient_context": 11.0,
    "author_grounded_rehabilitation_plan": 35.0,
    "verify_complete_artifact": 31.0,
}


def test_every_call_deadline_is_what_remains_of_the_one_generation_deadline(monkeypatch):
    hooks = {**candidate_hooks.HOOKS, "verify_complete_artifact": _reject_safety_once()}
    from app.features.plan_generation.application.dispatch_budget import (
        GENERATION_DEADLINE_SECONDS,
        GENERATION_FINALIZATION_RESERVE_SECONDS,
    )

    outcome, seen, deadline = _run_on_clock(monkeypatch, hooks, elapsed=B3F751D6)
    assert [stage for stage, _, _ in seen] == list(B3F751D6), seen
    for stage, at, given in seen:
        remaining = deadline - at - GENERATION_FINALIZATION_RESERVE_SECONDS
        assert given <= remaining + 1e-6, (stage, given, remaining)
    verify = next(given for stage, _, given in seen if stage == "verify_complete_artifact")
    # Never its own stage constant: what remains after assess (11 s) and author (35 s).
    assert verify <= GENERATION_DEADLINE_SECONDS - 46 - GENERATION_FINALIZATION_RESERVE_SECONDS
    assert outcome.disposition == "PROCEED", outcome.findings


def test_a_late_rejection_is_withheld_and_nothing_follows_verification(monkeypatch):
    """Was: when the deadline cannot fund repair and recheck, neither is bought.
    Neither is bought at any deadline now; the gate gives the contract's reason."""
    # Scaled to the 240 s attempt (decision D-1): after these, under 20 s remain.
    slow = {**B3F751D6, "author_grounded_rehabilitation_plan": 120.0, "verify_complete_artifact": 100.0}
    hooks = {
        **candidate_hooks.HOOKS,
        "verify_complete_artifact": _reject_safety_once(),
    }
    outcome, seen, _ = _run_on_clock(monkeypatch, hooks, elapsed=slow)
    assert [stage for stage, _, _ in seen] == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"
    ], "three logical calls; nothing the deadline cannot fund is dispatched"
    assert outcome.disposition == "PROCEED", outcome.findings
    gate = next(g for g in outcome.gates if g["gate"] == "repair")
    assert (gate["decision"], gate["reason"]) == (
        "skipped", "Exactly three paid calls: rejected claims are withheld for the doctor, never repaired."), gate
    assert SAFETY in outcome.withheld_paths and SAFETY not in outcome.repaired_paths
    assert outcome.artifact["safety_awaiting_doctor"][SAFETY]["verified"] is False


def test_the_clock_starts_at_job_creation_not_at_pickup():
    from app.features.plan_generation.application.dispatch_budget import (
        GENERATION_DEADLINE_SECONDS,
        generation_deadline_monotonic,
    )

    created = datetime(2026, 9, 29, 13, 23, 50, tzinfo=timezone.utc)
    picked_up = created + timedelta(seconds=40)
    deadline = generation_deadline_monotonic(created, now=picked_up, monotonic_now=500.0)
    assert deadline == 500.0 + GENERATION_DEADLINE_SECONDS - 40
    assert generation_deadline_monotonic(None, monotonic_now=500.0) == 500.0 + GENERATION_DEADLINE_SECONDS
