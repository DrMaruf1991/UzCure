"""An optional call whose outcome is unknown withholds; it never costs the plan.

HX R5-04, L-33 (forensic R5): the bounded repair and its recheck are optional
calls inside layer 3. When a worker died after one of them was dispatched, the
resumed run found the call's checkpoint `pending` with a reservation and no
receipt (candidate_recovery: PendingDispatchUnresolved, code
CANDIDATE_DISPATCH_UNRESOLVED). pipeline/outcome.py listed DISPATCH_UNRESOLVED
among the failures an optional call may never abandon, so the run stopped
DISPATCH_UNRESOLVED and the plan that assess, author and verify had already
produced was forfeited (old engine: ended failed; v2 never-fail: an endless
`waiting_for_ai_service`, because every resume meets the same unresolved
checkpoint and nothing ever settles it).

Under the three-call contract (owner, 2026-10-09) there is no optional call:
no repair and no recheck. What this guaranteed stays true in its contract form:
a rejected claim is withheld and the verified plan is delivered, with no call
after VERIFY; an unconfirmed MANDATORY call (VERIFY itself) is never bought
again - the job waits for its receipt (AWAIT_SERVICE, bounded by the
submission deadline) instead of re-sending it; and a lease boundary (a resume
under a fresh worker) still stops the run.

Driven through the real CandidatePipeline on the offline bench (no network).
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.candidate_recovery import (
    PendingDispatchUnresolved,
)
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _unresolved() -> PendingDispatchUnresolved:
    return PendingDispatchUnresolved(
        "A previous provider dispatch has no confirmed result. Its checkpoint is retained."
    )


def _reject_safety_alerts(req, value):
    value = candidate_hooks.verify(req, value)
    row = next(r for r in value["verdicts"] if r["claim_path"] == "safety_alerts")
    row.update(
        verdict="UNSUPPORTED",
        repairable=True,
        repair_instruction="Reconcile the stop criterion with the case facts.",
    )
    return value


def test_a_withheld_claim_still_delivers_the_verified_plan():
    """Was: an unresolved repair withholds its claims and delivers the plan."""
    after_verify = []

    def repair(req, value):
        after_verify.append(req)
        raise _unresolved()

    provider = SchemaDrivenProvider(
        hooks={
            **candidate_hooks.HOOKS,
            "verify_complete_artifact": _reject_safety_alerts,
            "repair_rejected_artifact_paths": repair,
        }
    )
    outcome = _run(provider)

    assert outcome.failure is None, (outcome.failure, outcome.findings)
    assert outcome.disposition == "PROCEED"
    assert outcome.artifact is not None
    assert "safety_alerts" in outcome.withheld_paths
    assert not outcome.artifact["plan"]["safety_alerts"], "an unverified claim is never delivered"
    assert outcome.repair_used is False
    assert after_verify == [], "nothing is sent after VERIFY"
    (gate,) = [g for g in outcome.gates if g["gate"] == "repair"]
    assert gate["decision"] == "skipped"


def test_an_unresolved_verification_is_waited_out_never_bought_again():
    """Was: an unresolved recheck withholds the repaired values. The one VERIFY
    request has no confirmed outcome: it is not re-sent and no plan is presented
    as verified; the job waits for its receipt (AWAIT_SERVICE)."""
    from app.features.plan_generation.application.doctor_draft import resolution
    from app.features.plan_generation.policy.failure_policy import AWAIT_SERVICE

    rounds = []

    def verify(req, value):
        rounds.append(req)
        raise _unresolved()

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    outcome = _run(provider)

    assert len(rounds) == 1, "the unknown call is not bought again"
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "dispatch_unresolved"
    assert outcome.technical_failure["code"] == "CANDIDATE_DISPATCH_UNRESOLVED"
    assert resolution(outcome) == AWAIT_SERVICE
    assert outcome.repaired_paths == []


def test_a_lease_boundary_during_verification_still_resumes_under_a_fresh_worker():
    from app.features.plan_generation.application.dispatch_budget import (
        CandidateJobBudgetBoundary,
    )

    def verify(req, value):
        raise CandidateJobBudgetBoundary("fresh lease required")

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    outcome = _run(provider)

    assert outcome.failure == "job_budget_boundary"
