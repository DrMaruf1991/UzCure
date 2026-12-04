"""A stage's deadline comes from how long that stage actually takes.

REPRODUCED FROM THE DURABLE LEDGER OF 71 RUNS across production (059e3007) and
staging (4048f16), 2026-09-06/07. Three Uzbek-Cyrillic generations died
PROVIDER_TIMEOUT with ZERO output tokens — staging 2c1ae9d7, 6fdb9151 and
4606d4d4 — while English and Russian runs interleaved with them succeeded on the
same builds.

THE MEASURED LATENCY OF ONE COMPLETED CALL, 207 stage rows, both environments:

    stage    en    ru    uz    uz-cyrl
    assess   75    70    51     94
    author  174   208   189    252      <- staging 732d9dcc SUCCEEDED at 252 s
    verify   89    99    89     85
    repair   56    55    59     63

Every authoring call was given 240 s. English had 27% of room under that number,
Russian 13%, Uzbek 21%, and Uzbek Cyrillic had less than none: its observed
maximum is 5% ABOVE its own deadline, so a plan of ordinary length in that
script times out on schedule.

MEASURED THE ONLY WAY THAT IS UNAMBIGUOUS, after my first pass got it wrong. A
stage row whose `aborted_calls` is non-zero carries the aborted attempt's
seconds inside its own `latency_ms` with no way to split them — production job
f450ac90 reads `calls 1, physical_calls 2, aborted_calls 1, latency 282 493 ms`.
Dividing those six rows produced an assess maximum of 216 s and a verify maximum
of 161 s that nothing had ever taken. They are excluded, not divided.

WHY THE BUDGET COULD NOT SEE IT. The deadline was derived from the visible token
ceiling divided by a token rate. That ceiling is a fiction above 12,288:
`openai_provider._responses_total_output_budget` returns
`min(visible * 2, _WIRE_OUTPUT_CAP)`, so a stage asking for 12,288 and a stage
asking for 56,770 send the SAME 24,576-token request. Five rounds of raising and
cutting that ceiling could not move the provider's envelope by one token, and
the deadline computed from it described nothing the provider ever saw.

Latency is measured directly. It is the honest number, and it is per language,
which is also why English must not wait behind Uzbek Cyrillic's clock.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.candidate_budget import (
    CaseSignal,
    MAX_CALL_DEADLINE_S,
    RECOVERY_DEADLINE_MULTIPLIER,
    budget_for,
)

# The slowest single physical call each (stage, language) is known to have made,
# in seconds, from the durable ledger of both environments on 2026-09-06/07.
# A deadline below one of these numbers refuses work that demonstrably completes.
OBSERVED_MAX_SECONDS = {
    ("author_grounded_rehabilitation_plan", "en"): 174,
    ("author_grounded_rehabilitation_plan", "ru"): 208,
    ("author_grounded_rehabilitation_plan", "uz"): 189,
    ("author_grounded_rehabilitation_plan", "uz-cyrl"): 252,
    ("verify_complete_artifact", "en"): 89,
    ("verify_complete_artifact", "ru"): 99,
    ("verify_complete_artifact", "uz"): 89,
    ("verify_complete_artifact", "uz-cyrl"): 85,
    ("repair_rejected_artifact_paths", "en"): 56,
    ("repair_rejected_artifact_paths", "ru"): 55,
    ("repair_rejected_artifact_paths", "uz"): 59,
    ("repair_rejected_artifact_paths", "uz-cyrl"): 63,
    # LAYER 1 IS HELD TO MORE THAN ITS WINDOW. This clean window maxes at
    # 51-94 s, but eight of its first attempts have aborted at exactly
    # 120 003-120 005 ms and a retry then succeeded at 138.5 s. It is the one
    # stage that cannot earn a longer deadline later — it decides the complexity
    # class, so it runs before its own drivers exist — so its worst observed
    # work, not its median week, is what it must be able to finish.
    ("assess_patient_context", "en"): 139,
    ("assess_patient_context", "ru"): 139,
    ("assess_patient_context", "uz"): 139,
    ("assess_patient_context", "uz-cyrl"): 139,
}


def _signal(**over):
    return CaseSignal(**over)


@pytest.mark.parametrize(("stage", "language"), sorted(OBSERVED_MAX_SECONDS))
def test_a_deadline_covers_what_that_stage_has_actually_taken(stage, language):
    """THE REPRODUCTION. uz-cyrl authoring is given 240 s for work measured at
    252 s, which is the exact shape of jobs 2c1ae9d7 and 4606d4d4: two attempts,
    540 s of the doctor's time, zero output tokens, no plan."""
    observed = OBSERVED_MAX_SECONDS[(stage, language)]
    deadline = budget_for(stage, _signal(), language=language).deadline_s
    assert deadline >= observed, (
        f"{stage} in {language} is given {deadline}s for work measured at {observed}s"
    )


@pytest.mark.parametrize(("stage", "language"), sorted(OBSERVED_MAX_SECONDS))
def test_the_deadline_carries_real_headroom_over_the_measured_maximum(stage, language):
    """A deadline equal to the observed maximum fails half the runs that reach
    it. The measured spread of authoring is 51-252 s; 25% over the maximum is
    the margin that puts every observed call inside its budget with room for one
    slower than any seen."""
    observed = OBSERVED_MAX_SECONDS[(stage, language)]
    deadline = budget_for(stage, _signal(), language=language).deadline_s
    assert deadline >= observed * 1.25, (
        f"{stage} in {language}: {deadline}s is under 1.25x the measured {observed}s"
    )


def test_english_is_not_made_to_wait_behind_the_slowest_script():
    """The owner's requirement, and the measurement agrees with it: English
    authoring has never taken more than 174 s and Uzbek Cyrillic has reached
    252 s. One deadline for both either starves Cyrillic or lets an English
    hang run 45% longer than it ever needs to before the retry starts."""
    en = budget_for("author_grounded_rehabilitation_plan", _signal(), language="en").deadline_s
    cyrl = budget_for("author_grounded_rehabilitation_plan", _signal(), language="uz-cyrl").deadline_s
    assert en < cyrl, f"English {en}s is not shorter than Uzbek Cyrillic {cyrl}s"


@pytest.mark.parametrize(("stage", "language"), sorted(OBSERVED_MAX_SECONDS))
def test_a_first_attempt_still_leaves_the_bounded_retry_somewhere_to_go(stage, language):
    """`candidate_recovery` refuses a retry whose deadline cannot exceed the
    attempt that just timed out. Staging job 6fdb9151 is what that costs: layer
    1 was given the whole 300 s cap, hung, and the run failed with ONE attempt."""
    deadline = budget_for(stage, _signal(), language=language).deadline_s
    assert deadline * RECOVERY_DEADLINE_MULTIPLIER <= MAX_CALL_DEADLINE_S, (
        f"{stage}/{language}: {deadline}s x {RECOVERY_DEADLINE_MULTIPLIER} exceeds the "
        f"{MAX_CALL_DEADLINE_S}s absolute cap, so the retry is refused"
    )
