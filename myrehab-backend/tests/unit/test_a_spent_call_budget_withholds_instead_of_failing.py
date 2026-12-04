"""A repair the call cap refuses withholds its claims; it does not fail the plan.

Staging job 5b23e5f7 (2026-09-23): the case that used to hold at 3/10 ran all
three layers ($0.56, 329 s), the verifier rejected nine repairable and ten
unrepairable claims, and the gate decided to repair. The repair is a fourth
provider request; `MAX_PHYSICAL_CALLS_PER_JOB` is three. The refusal dispatched
nothing, yet it failed the whole generation as TECHNICAL_FAILURE and threw away
a verified plan.

A repair that cannot fix a claim already has an outcome here: WITHHELD, NOT
FATAL. The claim leaves the plan, is disclosed, a doctor-completable safety
section is delivered empty for the doctor to write, and the deterministic
validation decides the rest. A repair the cap refuses fixed nothing, so it gets
exactly that outcome. The cap itself is untouched: no fourth request is sent.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.dispatch_budget import PhysicalCallCapReached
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


def _repair_refused_by(exc):
    def hook(req, value):
        raise exc

    return hook


def _outcome(hooks, repair_error):
    provider = SchemaDrivenProvider(
        hooks={
            **hooks,
            "verify_complete_artifact": _reject_one_repairable_leaf,
            "repair_rejected_artifact_paths": _repair_refused_by(repair_error),
        }
    )
    return _run(provider)


def test_the_plan_is_delivered_with_the_claim_withheld(hooks):
    outcome = _outcome(hooks, PhysicalCallCapReached("the limit is 3"))

    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings)
    assert outcome.artifact is not None
    assert "safety_alerts" in outcome.withheld_paths
    assert outcome.repair_used is False
    assert not [c for c in outcome.calls if c.operation == "repair_rejected_artifact_paths"], (
        "nothing was dispatched, so no call is counted"
    )
    (gate,) = [g for g in outcome.gates if g["gate"] == "repair"]
    assert gate["decision"] == "skipped"
    assert "cap" in gate["reason"]


def test_a_repair_that_does_not_finish_is_a_withholding_too(hooks):
    """CHANGED 2026-09-30 (staging b3f751d6). A repair is optional: one that
    times out fixed nothing, so its rejected claims are withheld exactly as
    when the cap refuses it, and the verified plan is delivered. It used to
    fail the run TECHNICAL_FAILURE and lose the plan."""
    outcome = _outcome(hooks, TimeoutError("provider did not answer"))

    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings)
    assert "safety_alerts" in outcome.withheld_paths
    (gate,) = [g for g in outcome.gates if g["gate"] == "repair"]
    assert gate["decision"] == "not_completed"


def test_a_lease_boundary_during_the_repair_still_stops_the_run(hooks):
    """A lease boundary is a resume under a fresh worker, not a failed repair."""
    from app.features.plan_generation.application.dispatch_budget import CandidateJobBudgetBoundary

    outcome = _outcome(hooks, CandidateJobBudgetBoundary("fresh lease required"))

    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "job_budget_boundary"
