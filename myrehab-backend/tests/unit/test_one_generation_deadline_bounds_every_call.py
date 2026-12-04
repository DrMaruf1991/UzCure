"""One 180 s generation deadline, on one clock, bounds every provider call; a
repair or recheck it cannot fund is withheld for the doctor, never a lost plan.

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
import json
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


def _replace_safety(req, value):
    value = candidate_hooks.repair(req, value)
    value["patches"] = [{
        "claim_path": SAFETY, "action": "REPLACE",
        "plan_value_json": json.dumps(
            [{"alert": "Stop the session", "detail": "Contact the treating team the same day."}]
        ),
        "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": candidate_hooks._supplied_ids(req)[0]},
        "preserved_reason_codes": [],
    }]
    return value


def _times_out(req, value):
    raise TimeoutError(f"{req.generation_stage} exceeded its deadline")


# -- root 2: an optional call that does not finish is withheld, not fatal --


def test_a_recheck_that_times_out_delivers_the_plan_with_the_repair_withheld():
    outcome, provider = run({
        **candidate_hooks.HOOKS,
        "verify_complete_artifact": _reject_safety_once(),
        "repair_rejected_artifact_paths": _replace_safety,
        "recheck_repaired_artifact_paths": _times_out,
    })
    stages = [c.stage for c in provider.calls]
    assert stages[-1] == "recheck_repaired_artifact_paths", stages
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.artifact is not None
    # Never presented as verified: the repaired value is withheld, for the doctor.
    assert SAFETY not in outcome.repaired_paths
    assert outcome.withheld_reasons[SAFETY] == "recheck:NOT_COMPLETED"
    assert not outcome.artifact["plan"][SAFETY]
    assert outcome.artifact["safety_awaiting_doctor"][SAFETY]["verified"] is False
    gate = next(g for g in outcome.gates if g["gate"] == "recheck")
    assert gate["not_completed"] == "llm_timeout" and gate["withheld_after_repair"] == [SAFETY]
    assert any(f.get("kind") == "safety_section_awaiting_doctor" for f in outcome.findings), outcome.findings


def test_a_repair_that_times_out_withholds_the_rejected_paths_and_delivers():
    outcome, provider = run({
        **candidate_hooks.HOOKS,
        "verify_complete_artifact": _reject_safety_once(),
        "repair_rejected_artifact_paths": _times_out,
    })
    stages = [c.stage for c in provider.calls]
    assert "recheck_repaired_artifact_paths" not in stages, stages
    assert outcome.disposition == "PROCEED", outcome.findings
    gate = next(g for g in outcome.gates if g["gate"] == "repair")
    assert gate["decision"] == "not_completed", gate
    assert SAFETY in outcome.withheld_paths and SAFETY not in outcome.repaired_paths
    assert not outcome.artifact["plan"][SAFETY]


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
    "repair_rejected_artifact_paths": 12.0,
    "recheck_repaired_artifact_paths": 20.0,
}


def test_every_call_deadline_is_what_remains_of_the_one_generation_deadline(monkeypatch):
    hooks = {
        **candidate_hooks.HOOKS,
        "verify_complete_artifact": _reject_safety_once(),
        "recheck_repaired_artifact_paths": _reject_safety_once_then_support(),
        "repair_rejected_artifact_paths": _replace_safety,
    }
    from app.features.plan_generation.application.dispatch_budget import (
        GENERATION_DEADLINE_SECONDS,
        GENERATION_FINALIZATION_RESERVE_SECONDS,
    )

    outcome, seen, deadline = _run_on_clock(monkeypatch, hooks, elapsed=B3F751D6)
    assert [stage for stage, _, _ in seen] == list(B3F751D6), seen
    for stage, at, given in seen:
        remaining = deadline - at - GENERATION_FINALIZATION_RESERVE_SECONDS
        assert given <= remaining + 1e-6, (stage, given, remaining)
    recheck = next(given for stage, _, given in seen if stage == "recheck_repaired_artifact_paths")
    # b3f751d6 issued this call with 125 s while 91 s remained.
    assert recheck <= GENERATION_DEADLINE_SECONDS - 89 - GENERATION_FINALIZATION_RESERVE_SECONDS
    repair = next(given for stage, _, given in seen if stage == "repair_rejected_artifact_paths")
    assert repair <= (GENERATION_DEADLINE_SECONDS - 77 - GENERATION_FINALIZATION_RESERVE_SECONDS) / 2
    assert outcome.disposition == "PROCEED", outcome.findings


def _reject_safety_once_then_support():
    def verify(req, value):
        return candidate_hooks.verify(req, value)
    return verify


def test_when_the_deadline_cannot_fund_repair_and_recheck_neither_is_bought(monkeypatch):
    slow = {**B3F751D6, "author_grounded_rehabilitation_plan": 73.0, "verify_complete_artifact": 90.0}
    hooks = {
        **candidate_hooks.HOOKS,
        "verify_complete_artifact": _reject_safety_once(),
        "repair_rejected_artifact_paths": _replace_safety,
    }
    outcome, seen, _ = _run_on_clock(monkeypatch, hooks, elapsed=slow)
    assert [stage for stage, _, _ in seen] == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"
    ], "three logical calls; nothing the deadline cannot fund is dispatched"
    assert outcome.disposition == "PROCEED", outcome.findings
    gate = next(g for g in outcome.gates if g["gate"] == "repair")
    assert gate["decision"] == "skipped" and "generation deadline" in gate["reason"], gate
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
