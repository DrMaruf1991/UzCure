"""The one stage that cannot be reclassified is given its worst case up front.

MEASURED, across 49 runs on both environments. `assess_patient_context` has a
median latency of 36-50 s and eight first attempts aborted at exactly
120 003-120 005 ms, which is `_BASE["assess_patient_context"].deadline_s`. The
retries then succeeded at 85.8 s, 98.0 s and 138.5 s. The 138.5 s one proves the
work legitimately needed more than the first attempt was allowed.

WHY LAYER 1 AND NOT THE OTHERS. The 1.5x deadline is granted on
`complexity_class`, which is derived from what layer 1 FINDS. Layer 1 runs on the
opening signal, before its own drivers exist, so it can never be classified
complex and can never earn the multiplier. Every later stage can.

The old path spent 120 s failing, then retried on the FRONTIER tier with a 150 s
deadline (`recovery_request`) — 250+ s and the most expensive model, on roughly
one run in six.
"""

from __future__ import annotations

from dataclasses import MISSING, fields

from app.features.plan_generation.application.candidate_budget import (
    CaseSignal,
    budget_for,
    worst_case_stage_deadline,
)

OPENING = "assess_patient_context"
LATER = ("author_grounded_rehabilitation_plan", "verify_complete_artifact")


def _signal(**over) -> CaseSignal:
    base = {f.name: f.default for f in fields(CaseSignal) if f.default is not MISSING}
    base.update(over)
    return CaseSignal(**base)


def test_the_opening_stage_gets_more_than_its_base_deadline():
    """138.5 s of real work must fit inside the first attempt."""
    assert budget_for(OPENING, _signal()).deadline_s >= 150


def test_it_gets_the_same_worst_case_a_complex_case_would_buy():
    simple = budget_for(OPENING, _signal()).deadline_s
    complex_signal = _signal(
        contradiction_count=2, unresolved_acute_count=1, evidence_conflict_count=1
    )
    assert budget_for(OPENING, complex_signal).deadline_s == simple


def test_a_complex_case_earns_its_extra_time_on_the_retry_not_the_first_attempt():
    """A complex case used to buy a 1.5x FIRST attempt. It cannot any more, and
    the reason is the retry, not the multiplier.

    `recovery_request` escalates a timed-out call by 1.25x and the recovery
    layer refuses a retry that buys nothing, so a first attempt at the absolute
    cap has no second. Every first attempt is therefore bounded at
    MAX_CALL_DEADLINE_S / 1.25, and a complex case earns its extra time where it
    is actually useful — on the escalation. Staging job 6fdb9151 is what a
    single-shot layer 1 costs: one hang, 300 seconds, no plan.
    """
    from app.features.plan_generation.application.candidate_budget import (
        MAX_CALL_DEADLINE_S,
        RECOVERY_DEADLINE_MULTIPLIER,
    )

    bound = int(MAX_CALL_DEADLINE_S / RECOVERY_DEADLINE_MULTIPLIER)
    hard = _signal(contradiction_count=2, unresolved_acute_count=1, evidence_conflict_count=1)
    for stage in LATER:
        simple = budget_for(stage, _signal()).deadline_s
        harder = budget_for(stage, hard).deadline_s
        assert harder >= simple, stage
        assert harder <= bound, stage
        # And the escalation it earns is strictly larger than what it started
        # with, which is the whole point of the bound.
        assert min(MAX_CALL_DEADLINE_S, harder * RECOVERY_DEADLINE_MULTIPLIER) > harder, stage


def test_no_call_may_outlive_the_lease_that_covers_it():
    """The worker sizes its lease from `worst_case_stage_deadline`. A deadline
    larger than the lease would hand the lease back mid-call."""
    signal = _signal()
    for stage in (OPENING, *LATER, "repair_rejected_artifact_paths"):
        assert budget_for(stage, signal).deadline_s <= worst_case_stage_deadline(stage, signal), stage


def test_the_remaining_job_time_still_wins():
    """A raised deadline must never outlive the job budget the worker holds."""
    budget = budget_for(OPENING, _signal(), remaining_job_seconds=45)
    assert budget.deadline_s == 45


def test_the_opening_stage_did_not_gain_a_stronger_model():
    """This buys TIME, not a better model. The retry escalated to frontier; the
    point is to need the retry less often, not to start there."""
    assert budget_for(OPENING, _signal()).routing_tier == "economy"
