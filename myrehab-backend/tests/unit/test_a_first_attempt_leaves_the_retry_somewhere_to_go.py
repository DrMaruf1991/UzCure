"""A first attempt given the absolute cap leaves the recovery nowhere to go.

MY OWN REGRESSION, caught by running the batch on the deployed system. Staging
job 6fdb9151 (Uzbek Cyrillic, build 0f49f6e, 2026-09-07):

    PROVIDER_TIMEOUT
    assess_patient_context: calls 0, physical_calls 1, aborted_calls 1,
                            latency_ms 300 006, output_tokens 0

One attempt, 300 seconds, nothing written, and no retry. 300 s is
`MAX_CALL_DEADLINE_S` exactly.

`recovery_request` escalates a timed-out call by 1.25x and `candidate_recovery`
refuses the retry when that escalation buys nothing:

    "A timeout with no larger effective budget cannot be repaired by buying the
     same transport again."

That refusal is right. What was wrong is giving the FIRST attempt the whole cap,
because then `min(300, 300 * 1.25)` is 300 and the escalation is empty. Proven
by direct call before the fix:

     758 words -> deadline 246 s, retry gets 300 s, refused False
    1200 words -> deadline 300 s, retry gets 300 s, refused TRUE
    2500 words -> deadline 300 s, retry gets 300 s, refused TRUE

So any case long enough to trip `long_case` had a single-shot layer 1: one
provider hang and the doctor got nothing. Raising the assess deadline to cover
its own ceiling is what pushed it into that corner.
"""

from __future__ import annotations

from dataclasses import MISSING, fields

from app.features.plan_generation.application.candidate_budget import (
    MAX_CALL_DEADLINE_S,
    CaseSignal,
    budget_for,
)

# `recovery_request(request, 1)` multiplies the deadline by 1 + 0.25 * 1.
RECOVERY_MULTIPLIER = 1.25

STAGES = (
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
    "repair_rejected_artifact_paths",
)
LANGUAGES = ("en", "ru", "uz", "uz-cyrl")


def _signal(**over) -> CaseSignal:
    base = {f.name: f.default for f in fields(CaseSignal) if f.default is not MISSING}
    base.update(over)
    return CaseSignal(**base)


def _escalated(deadline: int) -> float:
    return min(float(MAX_CALL_DEADLINE_S), max(30.0, deadline * RECOVERY_MULTIPLIER))


def test_every_first_attempt_leaves_the_recovery_a_larger_budget():
    """The invariant. A retry that buys nothing is refused, so a first attempt
    at the cap is a first attempt with no second."""
    for words in (300, 758, 1200, 2500, 9000):
        for stage in STAGES:
            for language in LANGUAGES:
                budget = budget_for(stage, _signal(case_words=words), language=language)
                assert _escalated(budget.deadline_s) > budget.deadline_s, (
                    f"{stage}/{language} at {words} words: first attempt takes "
                    f"{budget.deadline_s}s and the retry would get "
                    f"{_escalated(budget.deadline_s)}s, so it is refused"
                )


def test_the_long_case_that_broke_it_now_retries():
    """1200 words tripped `long_case`, which pushed the deadline to the cap."""
    budget = budget_for("assess_patient_context", _signal(case_words=1200), language="uz-cyrl")
    assert _escalated(budget.deadline_s) > budget.deadline_s


# `test_the_ceiling_still_fits_the_deadline_after_the_bound` STOOD HERE AND WAS
# WRONG. It asserted `max_output_tokens <= (deadline - first_token) * rate` — a
# ceiling small enough that the deadline could deliver all of it. The provider
# never receives that ceiling: `_responses_total_output_budget` returns
# `min(visible * 2, 24576)`, so every visible ceiling from 12,288 up is the same
# 24,576-token request. Holding the two together forced either a 300 s deadline
# before any work was known to need it, or a ceiling of 14,336 for every
# language — below the 17,353 tokens Uzbek Cyrillic has actually written.
#
# The two guards are separate now, each against its own measurement:
# `test_a_ceiling_covers_what_the_stage_actually_writes` and
# `test_a_deadline_is_measured_latency_not_divided_tokens`.


def test_the_measured_ceilings_still_fit_inside_the_bound():
    """English authoring wrote at most 14 591 tokens and a successful layer 1 at
    most 17 149. The bound must not cut below what the stages measurably write."""
    assert budget_for("author_grounded_rehabilitation_plan", _signal(), language="en").max_output_tokens > 14591
    # 17,149 is a TOTAL (reasoning-inclusive) output; compare it with the wire
    # ceiling the provider actually sends, not the visible allowance. Layer 1 is
    # no longer script-scaled (measured, candidate_budget._PROSE_STAGES); its
    # ceiling 12,288 / 0.70 = 17,554 still clears this older maximum.
    from app.features.plan_generation.application.context_estimator import limits_for, output_ceiling_for
    visible = budget_for("assess_patient_context", _signal(), language="uz-cyrl").max_output_tokens
    assert output_ceiling_for(visible, "assess_patient_context", "gpt-5.6-luna", wire_cap=limits_for("gpt-5.6-luna").max_output, reasoning_effort="low") > 17149


def test_the_job_budget_still_wins_when_it_is_smaller():
    budget = budget_for("assess_patient_context", _signal(), language="en", remaining_job_seconds=40)
    assert budget.deadline_s == 40
