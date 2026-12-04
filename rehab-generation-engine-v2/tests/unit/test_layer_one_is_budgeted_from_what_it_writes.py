"""A ceiling 42 of 45 runs exceed is not a ceiling.

MEASURED across 45 runs on both environments, layer 1's OUTPUT tokens against
its 4096 base ceiling:

    min 3 743   median 6 938   p90 9 589   max 33 052
    runs above the ceiling: 42 of 45

The number was set without measurement. It only bites when the provider
truncates, and then the one bounded retry raises it by 35% (`recovery_request`)
to 5 530 — still below the MEDIAN — so a truncated first attempt is retried with
a ceiling that cannot hold the answer either. That is why layer 1 dies of
`technical_recovery_exhausted` instead of recovering: production job fc5e230b
(English, build e8613f4, 2026-09-07) spent two physical calls and 217 s, emitted
33 052 output tokens, and produced no plan.

(2026-09-29: the claim that layer 1's output grows with the script was
falsified by 198 completed Luna assessments; see the test below.)
"""

from __future__ import annotations

from dataclasses import MISSING, fields

from app.features.plan_generation.application.candidate_budget import CaseSignal, budget_for

OPENING = "assess_patient_context"
MEASURED_P90 = 9589


def _signal(**over) -> CaseSignal:
    base = {f.name: f.default for f in fields(CaseSignal) if f.default is not MISSING}
    base.update(over)
    return CaseSignal(**base)


def test_the_ceiling_covers_the_measured_ninetieth_percentile():
    assert budget_for(OPENING, _signal()).max_output_tokens > MEASURED_P90


def test_the_bounded_retry_now_escalates_from_a_number_that_can_hold_the_answer():
    """`recovery_request` raises the ceiling by 35%. From 4096 that reached
    5530, below the median. From the measured base it clears every successful
    run observed."""
    base = budget_for(OPENING, _signal()).max_output_tokens
    assert int(base * 1.35) > 16000


def test_the_opening_stage_does_not_scale_with_the_script_measured():
    """FALSIFIED 2026-09-29 and replaced. The rule here asserted that layer 1's
    output grows with the script like authoring does; it was a premise, not a
    measurement, and the 33,052-token "maximum" above was a runaway that
    produced no plan. Staging ledger, 198 COMPLETED Luna assessments: largest
    total output en 11,318, uz 10,073, uz-cyrl 9,189, ru 8,185 - the base
    language is the largest. Scaling only widened the window every one of the
    7 truncated (runaway) assessments filled: 27,676-63,355 tokens."""
    english = budget_for(OPENING, _signal(), language="en").max_output_tokens
    for language in ("ru", "uz", "uz-cyrl"):
        assert budget_for(OPENING, _signal(), language=language).max_output_tokens == english, language


def test_it_did_not_become_a_prose_stage_in_any_other_respect():
    """This buys OUTPUT ROOM. The tier and the deliberation stay where they
    were: a bigger answer is not a better one."""
    budget = budget_for(OPENING, _signal())
    assert budget.routing_tier == "economy"
    assert budget.thinking_effort == "medium"  # the measured base since 2026-10-17, never raised by output room


def test_authoring_still_has_its_own_larger_allowance_for_the_plan_itself():
    assert (
        budget_for("author_grounded_rehabilitation_plan", _signal(), language="uz-cyrl").max_output_tokens
        > budget_for("author_grounded_rehabilitation_plan", _signal(), language="en").max_output_tokens
    )
