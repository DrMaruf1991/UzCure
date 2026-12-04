"""A repair the call cap refuses withholds its claims; it does not fail the plan.

Staging job 5b23e5f7 (2026-09-23): the case that used to hold at 3/10 ran all
three layers ($0.56, 329 s), the verifier rejected nine repairable and ten
unrepairable claims, and the gate decided to repair. The repair is a fourth
provider request; `MAX_PHYSICAL_CALLS_PER_JOB` is three. The refusal dispatched
nothing, yet it failed the whole generation as TECHNICAL_FAILURE and threw away
a verified plan.

A claim that is not fixed already has an outcome here: WITHHELD, NOT FATAL.
The claim leaves the plan, is disclosed, a doctor-completable safety section is
delivered empty for the doctor to write, and the deterministic validation
decides the rest. Under the three-call contract (owner, 2026-10-09) that is the
outcome of EVERY rejected claim: no repair is attempted, so none can be refused
by the cap or time out, and no fourth request is ever sent. A lease boundary in
the last call is still a resume under a fresh worker, never a withholding.
"""

from __future__ import annotations

import pytest

from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _run


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    return dict(candidate_hooks.HOOKS)


def _reject_one_repairable_leaf(req, value):
    value = candidate_hooks.verify(req, value)
    leaf = next(r for r in value["verdicts"] if r["claim_path"] == "safety_alerts")
    leaf.update(
        verdict="CONTRADICTED",
        repairable=True,
        repair_instruction="Stop for pain that increases during exercise.",
    )
    return value


CONTRACT_REASON = "Exactly three paid calls: rejected claims are withheld for the doctor, never repaired."


def _outcome(hooks, verify=_reject_one_repairable_leaf):
    asked = []

    def repair(req, value):
        asked.append(req)
        raise AssertionError("no repair request may be made")

    provider = SchemaDrivenProvider(
        hooks={**hooks, "verify_complete_artifact": verify, "repair_rejected_artifact_paths": repair}
    )
    outcome = _run(provider)
    assert asked == []
    return outcome, provider


def test_the_plan_is_delivered_with_the_claim_withheld(hooks):
    outcome, provider = _outcome(hooks)

    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings)
    assert outcome.artifact is not None
    assert "safety_alerts" in outcome.withheld_paths
    assert outcome.artifact["plan"]["safety_alerts"] == []
    assert any(f.get("kind") == "safety_section_awaiting_doctor" for f in outcome.findings)
    assert outcome.repair_used is False
    assert not [c for c in outcome.calls if c.operation == "repair_rejected_artifact_paths"]
    assert len(provider.calls) == 3
    (gate,) = [g for g in outcome.gates if g["gate"] == "repair"]
    assert (gate["decision"], gate["reason"]) == ("skipped", CONTRACT_REASON)


def test_no_repair_is_attempted_so_none_can_fail_to_finish(hooks):
    """Was: a repair that does not finish is a withholding too (staging b3f751d6).
    No repair request exists to time out: the claim is withheld at the gate,
    with the contract's reason, and the verified plan is delivered."""
    outcome, _ = _outcome(hooks)

    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings)
    assert "safety_alerts" in outcome.withheld_paths
    (gate,) = [g for g in outcome.gates if g["gate"] == "repair"]
    assert gate["decision"] == "skipped" and "failure" not in gate


def test_a_lease_boundary_in_the_last_call_still_stops_the_run(hooks):
    """Was: a lease boundary during the repair still stops the run. VERIFY is now
    the last call: a lease boundary there is a resume under a fresh worker
    (AWAIT_SERVICE), never a withholding and never a delivered plan."""
    from app.features.plan_generation.application.dispatch_budget import CandidateJobBudgetBoundary
    from app.features.plan_generation.application.doctor_draft import resolution
    from app.features.plan_generation.policy.failure_policy import AWAIT_SERVICE

    def boundary(req, value):
        raise CandidateJobBudgetBoundary("fresh lease required")

    outcome, _ = _outcome(hooks, boundary)

    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "job_budget_boundary"
    assert resolution(outcome) == AWAIT_SERVICE
